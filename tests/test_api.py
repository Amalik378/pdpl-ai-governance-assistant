"""API tests with a fake model and a fake store: no database, network or key."""
import pytest
from fastapi.testclient import TestClient

from pdpl_rag import store
from pdpl_rag.api import app, llm_dependency
from pdpl_rag.ingest import Chunk
from pdpl_rag.llm import LLMError, ToolCall, Turn
from pdpl_rag.ratelimit import RateLimiter
from pdpl_rag.store import Hit

CHUNK = Chunk("REG-24#1", "REG-24", "regulation", "PDPL Implementing Regulation, Article 24", "Notification of Personal Data Breach", "Notify within 72 hours.")


class FakeLLM:
    name = "fake"

    def __init__(self, final="Within 72 hours [REG-24].", error=False):
        self.final, self.error = final, error

    def start_chat(self, system, tools):
        return self

    def send_user(self, text):
        if self.error:
            raise LLMError("Claude rate limit hit; wait a moment and retry")
        return Turn("", [ToolCall("1", "search_documents", {"query": text})], model="fake-1")

    def send_tool_results(self, results):
        return Turn(self.final, model="fake-1", usage={"input_tokens": 10, "output_tokens": 5})


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(store, "search", lambda q, k=None: [Hit(CHUNK, 0.9)])
    monkeypatch.setattr(store, "get_article", lambda c: [CHUNK] if c == "REG-24" else [])
    app.dependency_overrides[llm_dependency] = lambda: FakeLLM()
    monkeypatch.setattr("pdpl_rag.api.limiter", RateLimiter(per_minute=0, per_day=0))  # off for these tests
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_chat_returns_answer_with_verified_citation_and_steps(client):
    body = client.post("/api/chat", json={"question": "Breach deadline?"}).json()
    assert body["answer"] == "Within 72 hours [REG-24]." and body["covered"]
    assert body["citations"] == [{"id": "REG-24", "label": CHUNK.label, "title": CHUNK.title}]
    assert body["steps"][0]["tool"] == "search_documents" and body["invalid_citations"] == []
    assert body["model"] == "fake-1"


def test_invented_citation_is_reported_not_hidden(client):
    app.dependency_overrides[llm_dependency] = lambda: FakeLLM(final="See [PDPL-99].")
    body = client.post("/api/chat", json={"question": "Breach deadline?"}).json()
    assert body["citations"] == [] and body["invalid_citations"] == ["PDPL-99"]


@pytest.mark.parametrize("question", ["", "hi", "x" * 1001])
def test_bad_questions_are_rejected_before_reaching_the_model(client, question):
    assert client.post("/api/chat", json={"question": question}).status_code == 422


def test_model_failure_becomes_503_with_a_readable_message(client):
    app.dependency_overrides[llm_dependency] = lambda: FakeLLM(error=True)
    response = client.post("/api/chat", json={"question": "Breach deadline?"})
    assert response.status_code == 503 and "rate limit" in response.json()["detail"]


def test_article_lookup_and_404(client):
    assert client.get("/api/articles/reg-24").json()["text"] == "Notify within 72 hours."
    assert client.get("/api/articles/PDPL-99").status_code == 404


def test_article_text_is_reflowed_into_paragraphs():
    from pdpl_rag.api import _reflow

    raw = "1- The Controller shall notify\nthe Competent Authority.\na) A description\nof the incident.\n2- Second paragraph."
    assert _reflow(raw).split("\n\n") == [
        "1- The Controller shall notify the Competent Authority.", "a) A description of the incident.", "2- Second paragraph.",
    ]


def test_chat_is_rate_limited_per_visitor(client, monkeypatch):
    monkeypatch.setattr("pdpl_rag.api.limiter", RateLimiter(per_minute=2, per_day=100))
    codes = [client.post("/api/chat", json={"question": "Breach deadline?"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    blocked = client.post("/api/chat", json={"question": "Breach deadline?"})
    assert int(blocked.headers["Retry-After"]) > 0 and "try again" in blocked.json()["detail"]
    assert client.get("/api/articles/REG-24").status_code == 200  # reading sources is not limited


def test_rate_limiter_windows():
    now = [0.0]
    limiter = RateLimiter(per_minute=2, per_day=3, clock=lambda: now[0])
    assert [limiter.check("a") for _ in range(2)] == [0.0, 0.0]
    assert limiter.check("a") == 60.0          # third in the same minute: wait a minute
    assert limiter.check("b") == 0.0           # other visitors are unaffected
    now[0] = 61
    assert limiter.check("a") == 0.0           # new minute
    now[0] = 130
    assert 0 < limiter.check("a") <= 86_400    # minute is fine, but the daily 3 are used
    now[0] = 86_401
    assert limiter.check("a") == 0.0           # next day
