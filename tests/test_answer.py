"""Answer-layer tests using a fake LLM: no database, network or API key needed."""
from pdpl_rag.answer import answer_from_hits, build_prompt
from pdpl_rag.ingest import Chunk
from pdpl_rag.store import Hit


class FakeLLM:
    name = "fake"

    def __init__(self, reply: str):
        self.reply = reply
        self.seen_user = ""

    def complete(self, system: str, user: str) -> str:
        self.seen_user = user
        return self.reply


def hit(citation: str, text: str = "some article text") -> Hit:
    return Hit(Chunk(f"{citation}#1", citation, "pdpl", f"PDPL Law, {citation}", "", text), 0.9)


HITS = [hit("PDPL-29"), hit("REG-11")]


def test_valid_citations_are_extracted_in_order():
    llm = FakeLLM("Transfers need safeguards [PDPL-29]. Consent must be explicit [REG-11] [PDPL-29].")
    result = answer_from_hits("q", HITS, llm)
    assert result.covered
    assert result.citations == ["PDPL-29", "REG-11"]
    assert result.invalid_citations == []


def test_citation_to_unretrieved_article_is_flagged():
    result = answer_from_hits("q", HITS, FakeLLM("Fines apply [PDPL-36]."))
    assert result.citations == []
    assert result.invalid_citations == ["PDPL-36"]


def test_every_citation_format_is_recognised():
    from pdpl_rag.answer import CITATION

    text = "[PDPL-29(2)(B), TRANSFER-3] [REG-24] [ETHICS-P1] [ECC-2-2] [ECC-2-13-3] [SAMA-3-3-5] [SAMA-3-4-3]"
    assert CITATION.findall(text) == ["PDPL-29", "TRANSFER-3", "REG-24", "ETHICS-P1", "ECC-2-2", "ECC-2-13", "SAMA-3-3-5", "SAMA-3-4-3"]


def test_not_covered_is_detected():
    result = answer_from_hits("q", HITS, FakeLLM("NOT_COVERED\nThe sources do not discuss football."))
    assert not result.covered
    assert result.text == "The sources do not discuss football."


def test_prompt_contains_sources_and_question():
    llm = FakeLLM("ok")
    answer_from_hits("Can we transfer data abroad?", HITS, llm)
    assert '<source id="PDPL-29"' in llm.seen_user
    assert "Can we transfer data abroad?" in llm.seen_user
    assert build_prompt("x", HITS).index("<sources>") < build_prompt("x", HITS).index("Question:")
