"""Step 1 of RAG: turn the source PDFs into chunks, one per article/section.

Why chunk by article instead of by fixed size? A legal answer must cite an
article, so the article is the natural unit: each chunk maps to exactly one
citation. Articles that are too long for one embedding are split into parts
that all share the same citation id.
"""
from __future__ import annotations

import re
import textwrap
from dataclasses import dataclass
from pathlib import Path

import pdfplumber

from .config import RAW_DIR

MAX_CHARS = 1800  # a part longer than this is split (~450 tokens; bge-small reads 512)


@dataclass(frozen=True)
class Chunk:
    id: str        # unique per part, e.g. "PDPL-29#1"
    citation: str  # what the model cites, e.g. "PDPL-29"
    doc: str       # "pdpl" | "regulation" | "transfer" | "ethics" | "ecc" | "sama"
    label: str     # human-readable source, e.g. "PDPL Law, Article 29"
    title: str     # article/section title ("" if the source has none)
    text: str

    @property
    def embed_text(self) -> str:
        """Text sent to the embedding model: the label gives short parts context."""
        head = f"{self.label}: {self.title}" if self.title else self.label
        return f"{head}\n{self.text}"


# ---------- PDF -> clean lines ----------

def pdf_lines(path: Path) -> list[str]:
    """Extract text lines, dropping blank lines and bare page numbers."""
    with pdfplumber.open(path) as pdf:
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    lines = (line.strip() for line in text.splitlines())
    return [ln for ln in lines if ln and not ln.isdigit() and not PAGE_FOOTER.match(ln)]


PAGE_FOOTER = re.compile(r"^Document Classification: Public( \d+)?$")


def _join(lines: list[str]) -> str:
    """Join lines into text, repairing words hyphenated across line breaks."""
    return re.sub(r"(?<=[a-z])-\n(?=[a-z])", "", "\n".join(lines))


def _split_long(text: str) -> list[str]:
    """Split text into parts of at most MAX_CHARS, breaking only between lines."""
    parts, current = [], ""
    lines = [piece for line in text.splitlines()
             for piece in (textwrap.wrap(line, MAX_CHARS) if len(line) > MAX_CHARS else [line])]
    for line in lines:
        if current and len(current) + len(line) + 1 > MAX_CHARS:
            parts.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        parts.append(current)
    return parts


def _make_chunks(citation: str, doc: str, label: str, title: str, lines: list[str]) -> list[Chunk]:
    parts = _split_long(_join(lines))
    return [
        Chunk(f"{citation}#{i}", citation, doc, label, title, part)
        for i, part in enumerate(parts, start=1)
    ]


# ---------- one parser per document ----------

def parse_articles(
    lines: list[str], heading: re.Pattern, prefix: str, doc: str, doc_name: str
) -> list[Chunk]:
    """Split a law-style document on its 'Article N' heading lines."""
    chunks: list[Chunk] = []
    number, title, body = None, "", []

    def flush():
        if number is not None:
            chunks.extend(
                _make_chunks(f"{prefix}-{number}", doc, f"{doc_name}, Article {number}", title, body)
            )

    for line in lines:
        m = heading.match(line)
        # Headings appear in order, which rules out in-text references
        # such as "Article (9) of this Law." being mistaken for a heading.
        if m and int(m.group(1)) == (number or 0) + 1:
            flush()
            number, title, body = int(m.group(1)), (m.group(2) or "").strip(), []
        elif number is not None:
            body.append(line)
    flush()
    return chunks


LAW_HEADING = re.compile(r"^Article (\d+)()$")           # "Article 29"
REG_HEADING = re.compile(r"^Article (\d+):\s*(.*)$")     # "Article 11: Consent"

# AI Ethics Principles has named sections instead of articles.
ETHICS_SECTIONS = [  # (heading line, citation suffix) in document order
    ("Introduction", "INTRO"),
    ("Definitions", "DEFINITIONS"),
    ("Scope", "SCOPE"),
    ("AI Risks", "RISKS"),
    ("AI System Lifecycle", "LIFECYCLE"),
    ("Principle 1", "P1"), ("Principle 2", "P2"), ("Principle 3", "P3"),
    ("Principle 4", "P4"), ("Principle 5", "P5"), ("Principle 6", "P6"),
    ("Principle 7", "P7"),
    ("Roles and Responsibilities", "ROLES"),
    ("Optional Registration", "REGISTRATION"),
    ("Compliance", "COMPLIANCE"),
    ("Annexure", "ANNEX"),
]
ETHICS_NOISE = {"AI Ethics Principles", "AI Ethics Principles and Controls"}  # running headers


def parse_ethics(lines: list[str]) -> list[Chunk]:
    chunks: list[Chunk] = []
    nxt, current, title, body = 0, None, "", []

    def flush():
        if current:
            chunks.extend(
                _make_chunks(f"ETHICS-{current}", "ethics", f"SDAIA AI Ethics Principles, {title}", "", body)
            )

    for line in lines:
        if line in ETHICS_NOISE:
            continue
        if nxt < len(ETHICS_SECTIONS):
            heading, suffix = ETHICS_SECTIONS[nxt]
            is_heading = line == heading or (
                heading.startswith("Principle") and line.startswith(heading + " ")
            )
            if is_heading:
                flush()
                current, title, body, nxt = suffix, line, [], nxt + 1
                continue
        if current:
            body.append(line)
    flush()
    return chunks


# NCA Essential Cybersecurity Controls: laid out as tables, one per subdomain.
#   ["2-2", "Identity and Access Management"]      <- subdomain heading
#   ["Objective", "", "To ensure ..."]             <- may continue on following rows
#   ["2-2-1", "Cybersecurity requirements ..."]    <- one row per control
ECC_SUBDOMAIN = re.compile(r"^(\d)[-.](\d{1,2})$")
ECC_CONTROL = re.compile(r"^\d-\d{1,2}-\d{1,2}$")
ECC_SUBCONTROL = re.compile(r"\n(?=\d[.-]\d{1,2}[.-]\d{1,2}[.-]\d{1,2}\b)")  # e.g. 2.2.3.1


def parse_ecc(path: Path) -> list[Chunk]:
    """One chunk per subdomain (e.g. ECC-2-2), holding its objective and all its controls."""
    chunks: list[Chunk] = []
    current, title, lines, in_objective = None, "", [], False

    def flush():
        if current:
            chunks.extend(_make_chunks(
                f"ECC-{current}", "ecc", f"NCA Essential Cybersecurity Controls (ECC-2:2024), Subdomain {current}",
                title, lines,
            ))

    def cell_text(cells: list[str]) -> str:
        # keep each sub-control on its own line, join ordinary wrapped lines
        text = " ".join(c for c in cells if c)
        return "\n".join(" ".join(part.split()) for part in ECC_SUBCONTROL.split(text))

    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            for table in page.extract_tables():
                for row in table:
                    cells = [(c or "").strip() for c in row]
                    first, rest = cells[0], cells[1:]
                    if m := ECC_SUBDOMAIN.match(first):
                        flush()
                        current, title = f"{m.group(1)}-{m.group(2)}", " ".join(" ".join(rest).split())
                        lines, in_objective = [], False
                    elif current is None:
                        continue
                    elif first == "Objective":
                        lines.append("Objective: " + cell_text(rest))
                        in_objective = True
                    elif first == "Controls":
                        in_objective = False
                    elif ECC_CONTROL.match(first):
                        lines.extend(f"Control {first}: {cell_text(rest)}".splitlines())
                        in_objective = False
                    elif not first and any(rest) and lines:
                        # continuation of the objective, or of a control that ran onto the next page
                        continued = cell_text(rest).splitlines()
                        lines[-1] += " " + continued[0]
                        lines.extend(continued[1:])
                    elif first:
                        # anything else (e.g. the glossary tables in the appendices) ends the subdomain
                        flush()
                        current = None
    flush()
    return chunks


# SAMA Cyber Security Framework: Chapter 3 saved from the official SAMA Rulebook web page
# (rulebook.sama.gov.sa/en/entiresection/3875). One chunk per sub-domain, e.g. 3.3.5 -> SAMA-3-3-5.
SAMA_SUBDOMAIN = re.compile(r"^3\.(\d)\.(\d{1,2})\s+(\S.*)$")
SAMA_DOMAIN = re.compile(r"^3\.(\d)\s+\S")
SAMA_ITEM = re.compile(r"^(\d{1,2}|[a-z])\.$")  # list markers that sit on their own line


def html_lines(path: Path) -> list[str]:
    import html as html_lib

    raw = path.read_text(encoding="utf-8", errors="replace")
    raw = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    text = html_lib.unescape(re.sub(r"(?s)<[^>]+>", "\n", raw))
    return [" ".join(line.split()) for line in text.splitlines() if line.strip()]


def parse_sama(path: Path) -> list[Chunk]:
    chunks: list[Chunk] = []
    current, title, body, seen = None, "", [], set()

    def flush():
        if current:
            chunks.extend(_make_chunks(
                f"SAMA-{current}", "sama", f"SAMA Cyber Security Framework, Sub-domain {current.replace('-', '.')}",
                title, body,
            ))

    for line in html_lines(path):
        if m := SAMA_SUBDOMAIN.match(line):
            key = f"3-{m.group(1)}-{m.group(2)}"
            if key in seen:  # the page repeats its table of contents at the end
                break
            flush()
            current, title, body = key, m.group(3), []
            seen.add(key)
        elif current is None:
            continue
        elif SAMA_DOMAIN.match(line):
            flush()
            current = None
        elif body and SAMA_ITEM.match(body[-1]):
            body[-1] = f"{body[-1]} {line}"  # "1." on one line, its text on the next
        else:
            body.append(line)
    flush()
    return chunks


def load_all_chunks(raw_dir: Path = RAW_DIR) -> list[Chunk]:
    return (
        parse_articles(pdf_lines(raw_dir / "pdpl_law.pdf"), LAW_HEADING, "PDPL", "pdpl", "PDPL Law")
        + parse_articles(
            pdf_lines(raw_dir / "pdpl_implementing_regulation.pdf"),
            REG_HEADING, "REG", "regulation", "PDPL Implementing Regulation",
        )
        + parse_articles(
            pdf_lines(raw_dir / "pdpl_transfer_regulation.pdf"),
            REG_HEADING, "TRANSFER", "transfer", "Regulation on Personal Data Transfer Outside the Kingdom",
        )
        + parse_ethics(pdf_lines(raw_dir / "ai_ethics_principles.pdf"))
        + parse_ecc(raw_dir / "nca_ecc.pdf")
        + parse_sama(raw_dir / "sama_csf_chapter3.html")
    )
