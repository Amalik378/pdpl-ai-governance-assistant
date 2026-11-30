"""The three tools, defined once and used twice: by our own agent loop
(agent.py) and by the MCP server (mcp_server.py).

Each tool is a plain Python function that returns text. Sources are wrapped in
<source id="..."> tags so the caller can tell which articles the model has
actually seen - that is what the citation check compares against.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

from . import store
from .ingest import Chunk


class ToolError(ValueError):
    """A problem the model can fix itself (e.g. an unknown article id)."""


def _source(citation: str, label: str, title: str, text: str) -> str:
    head = f"{label} - {title}" if title else label
    return f'<source id="{citation}" label="{head}">\n{text}\n</source>'


def _full_article(citation: str) -> str:
    citation = citation.strip().upper()
    parts: list[Chunk] = store.get_article(citation)
    if not parts:
        raise ToolError(
            f"No article with id {citation!r}. Ids look like PDPL-29 (Law, Articles 1-43), "
            "REG-24 (Implementing Regulation, Articles 1-38), TRANSFER-4 (Transfer Regulation, Articles 1-9), "
            "ETHICS-P1 (AI Ethics, Principles 1-7), ECC-2-2 (NCA controls, subdomain 2-2) or SAMA-3-3-5 "
            "(SAMA framework, sub-domain 3.3.5). "
            "Use search_documents to find the right id."
        )
    first = parts[0]
    return _source(citation, first.label, first.title, "\n".join(p.text for p in parts))


# ---------- the tools ----------

def search_documents(query: str) -> str:
    """Semantic search over the Saudi PDPL, its Implementing Regulation, the Regulation on
    Personal Data Transfer Outside the Kingdom, SDAIA's AI Ethics Principles, and the NCA
    Essential Cybersecurity Controls (ECC-2:2024), and the SAMA Cyber Security Framework.
    The documents are in English: search in English. Returns the 5 most relevant passages, each tagged with its citation id.
    Works best when the query uses the documents' own vocabulary, e.g. "transfer of personal
    data outside the Kingdom" rather than "sending data overseas"."""
    hits = store.search(query)
    return "\n\n".join(_source(h.chunk.citation, h.chunk.label, h.chunk.title, h.chunk.text) for h in hits)


def get_article(citation: str) -> str:
    """Return the complete text of one article or section by citation id, e.g. PDPL-29, REG-24,
    TRANSFER-4, ETHICS-P1, ECC-2-2 or SAMA-3-3-5. Use after search_documents when a passage is only part of a longer article."""
    return _full_article(citation)


def compare_articles(citation_a: str, citation_b: str) -> str:
    """Return the complete text of two articles side by side, e.g. a Law article and the
    Regulation article that implements it, so their requirements can be compared."""
    return f"{_full_article(citation_a)}\n\n{_full_article(citation_b)}"


# ---------- registry used by the agent loop ----------

@dataclass(frozen=True)
class Tool:
    fn: Callable[..., str]
    parameters: dict  # JSON Schema for the arguments

    @property
    def name(self) -> str:
        return self.fn.__name__

    @property
    def description(self) -> str:
        return " ".join((self.fn.__doc__ or "").split())


def _schema(**props: str) -> dict:
    return {
        "type": "object",
        "properties": {name: {"type": "string", "description": desc} for name, desc in props.items()},
        "required": list(props),
        "additionalProperties": False,
    }


TOOLS = [
    Tool(search_documents, _schema(query="What to search for, in the documents' own terms")),
    Tool(get_article, _schema(citation="Citation id, e.g. PDPL-29")),
    Tool(compare_articles, _schema(citation_a="First citation id", citation_b="Second citation id")),
]
_BY_NAME = {t.name: t for t in TOOLS}

SOURCE_ID = re.compile(r'<source id="([^"]+)"')


@dataclass(frozen=True)
class ToolResult:
    text: str
    is_error: bool = False

    @property
    def citations(self) -> list[str]:
        """Ids of the sources this result showed to the model."""
        return list(dict.fromkeys(SOURCE_ID.findall(self.text)))


def run_tool(name: str, args: dict) -> ToolResult:
    """Execute a tool call from the model. Never raises: errors go back to the
    model as text so it can correct itself (wrong id, missing argument...)."""
    tool = _BY_NAME.get(name)
    if tool is None:
        return ToolResult(f"Unknown tool {name!r}. Available: {', '.join(_BY_NAME)}", is_error=True)
    try:
        return ToolResult(tool.fn(**args))
    except ToolError as e:
        return ToolResult(str(e), is_error=True)
    except TypeError as e:  # wrong or missing argument names
        return ToolResult(f"Bad arguments for {name}: {e}", is_error=True)
