"""Agent-loop and MCP tests. A scripted fake model and a fake store stand in
for the real ones, so no database, network or API key is needed."""
import anyio
import pytest

from pdpl_rag import store
from pdpl_rag.agent import run_agent
from pdpl_rag.ingest import Chunk
from pdpl_rag.llm import ToolCall, Turn
from pdpl_rag.store import Hit
from pdpl_rag.tools import run_tool

ARTICLES = {
    "PDPL-29": Chunk("PDPL-29#1", "PDPL-29", "pdpl", "PDPL Law, Article 29", "", "Transfer outside the Kingdom..."),
    "REG-24": Chunk("REG-24#1", "REG-24", "regulation", "PDPL Implementing Regulation, Article 24", "Breach", "Notify within 72 hours..."),
}


@pytest.fixture(autouse=True)
def fake_store(monkeypatch):
    monkeypatch.setattr(store, "search", lambda query, k=None: [Hit(ARTICLES["PDPL-29"], 0.8)])
    monkeypatch.setattr(store, "get_article", lambda citation: [ARTICLES[citation]] if citation in ARTICLES else [])


class ScriptedLLM:
    """Replays a fixed list of model turns and records what it was sent."""
    name = "scripted"

    def __init__(self, *turns: Turn):
        self.turns = list(turns)
        self.tool_results = []

    def start_chat(self, system, tools):
        return self

    def send_user(self, text):
        return self.turns.pop(0)

    def send_tool_results(self, results):
        self.tool_results.append(results)
        return self.turns.pop(0)


def call(name, **args):
    return ToolCall(f"id-{name}", name, args)


def test_agent_searches_then_answers_with_verified_citation():
    llm = ScriptedLLM(
        Turn("", [call("search_documents", query="transfer outside the Kingdom")]),
        Turn("Transfers abroad need safeguards [PDPL-29]."),
    )
    result = run_agent("Can we send data overseas?", llm)
    assert [s.tool for s in result.steps] == ["search_documents"]
    assert result.citations == ["PDPL-29"] and result.invalid_citations == []
    assert result.covered and not result.hit_limit


def test_citation_never_returned_by_a_tool_is_flagged():
    llm = ScriptedLLM(
        Turn("", [call("search_documents", query="breach")]),
        Turn("Notify within 72 hours [REG-24]."),  # REG-24 was never shown to the model
    )
    result = run_agent("q", llm)
    assert result.invalid_citations == ["REG-24"]


def test_tool_error_goes_back_to_the_model_instead_of_crashing():
    llm = ScriptedLLM(
        Turn("", [call("get_article", citation="PDPL-99")]),
        Turn("", [call("get_article", citation="pdpl-29")]),  # lower case is normalised
        Turn("Done [PDPL-29]."),
    )
    result = run_agent("q", llm)
    assert [s.is_error for s in result.steps] == [True, False]
    assert "No article with id" in llm.tool_results[0][0][1].text
    assert result.citations == ["PDPL-29"]


def test_parallel_tool_calls_are_all_answered_in_one_message():
    llm = ScriptedLLM(
        Turn("", [call("get_article", citation="PDPL-29"), call("get_article", citation="REG-24")]),
        Turn("Both apply [PDPL-29] [REG-24]."),
    )
    result = run_agent("q", llm)
    assert len(llm.tool_results) == 1 and len(llm.tool_results[0]) == 2
    assert result.citations == ["PDPL-29", "REG-24"]


def test_loop_stops_at_the_round_limit():
    looping = [Turn("", [call("search_documents", query="again")]) for _ in range(10)]
    result = run_agent("q", ScriptedLLM(*looping), max_rounds=3)
    assert result.hit_limit and len(result.steps) == 3 and not result.covered


def test_off_topic_question_is_not_covered_without_tool_calls():
    result = run_agent("Who won the World Cup?", ScriptedLLM(Turn("NOT_COVERED\nNot about these documents.")))
    assert not result.covered and result.steps == []


def test_unknown_tool_and_bad_arguments_are_errors_not_exceptions():
    assert run_tool("delete_everything", {}).is_error
    assert run_tool("get_article", {"number": 29}).is_error


def test_compare_articles_returns_both_sources():
    result = run_tool("compare_articles", {"citation_a": "PDPL-29", "citation_b": "REG-24"})
    assert result.citations == ["PDPL-29", "REG-24"]


def test_mcp_server_lists_and_runs_the_same_tools():
    from mcp import Client

    from pdpl_rag.mcp_server import server

    async def scenario():
        async with Client(server) as client:  # in-memory connection, same protocol as stdio
            listed = await client.list_tools()
            result = await client.call_tool("get_article", {"citation": "PDPL-29"})
            bad = await client.call_tool("get_article", {"citation": "PDPL-99"})
            return listed.tools, result, bad

    listed, result, bad = anyio.run(scenario)
    assert [t.name for t in listed] == ["search_documents", "get_article", "compare_articles"]
    assert list(listed[2].input_schema["properties"]) == ["citation_a", "citation_b"]
    assert '<source id="PDPL-29"' in result.content[0].text
    assert bad.is_error and "No article with id" in bad.content[0].text


def test_agent_emits_opentelemetry_spans():
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)

    llm = ScriptedLLM(
        Turn("", [call("search_documents", query="breach")], model="m-1", usage={"input_tokens": 100, "output_tokens": 20}),
        Turn("Done [PDPL-29].", model="m-1", usage={"input_tokens": 300, "output_tokens": 40}),
    )
    run_agent("q", llm)

    spans = {s.name: s for s in exporter.get_finished_spans()}
    assert set(spans) == {"agent.run", "llm.call", "tool.search_documents"}
    root = spans["agent.run"]
    assert root.attributes["gen_ai.usage.input_tokens"] == 400 and root.attributes["pdpl.citations"] == ("PDPL-29",)
    assert spans["tool.search_documents"].parent.span_id == root.context.span_id  # nested under the run
    assert len([s for s in exporter.get_finished_spans() if s.name == "llm.call"]) == 2
