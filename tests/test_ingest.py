"""Chunking tests: run against the real PDFs, no database or API key needed."""
import pytest

from pdpl_rag.ingest import MAX_CHARS, load_all_chunks


@pytest.fixture(scope="module")
def chunks():
    return load_all_chunks()


def citations(chunks, doc):
    return {c.citation for c in chunks if c.doc == doc}


def test_every_law_article_found(chunks):
    assert citations(chunks, "pdpl") == {f"PDPL-{n}" for n in range(1, 44)}


def test_every_regulation_article_found(chunks):
    assert citations(chunks, "regulation") == {f"REG-{n}" for n in range(1, 39)}


def test_every_transfer_regulation_article_found(chunks):
    assert citations(chunks, "transfer") == {f"TRANSFER-{n}" for n in range(1, 10)}


def test_all_nca_subdomains_and_controls_found(chunks):
    import re

    ecc = [c for c in chunks if c.doc == "ecc"]
    assert len({c.citation for c in ecc}) == 28 and "ECC-2-2" in {c.citation for c in ecc}
    assert sum(len(re.findall(r"^Control \d-\d{1,2}-\d{1,2}: ", c.text, flags=re.M)) for c in ecc) == 108
    assert not any("Definition" in c.text[:40] for c in ecc)  # the appendix glossary is not swallowed


def test_all_sama_subdomains_found(chunks):
    sama = {c.citation for c in chunks if c.doc == "sama"}
    assert len(sama) == 32 and {"SAMA-3-1-1", "SAMA-3-3-5", "SAMA-3-4-3"} <= sama


def test_all_seven_ethics_principles_found(chunks):
    assert {f"ETHICS-P{n}" for n in range(1, 8)} <= citations(chunks, "ethics")


def test_chunk_ids_unique_and_sized(chunks):
    ids = [c.id for c in chunks]
    assert len(ids) == len(set(ids))
    assert all(0 < len(c.text) <= MAX_CHARS for c in chunks)


def test_article_content_lands_in_the_right_chunk(chunks):
    art29 = " ".join(c.text for c in chunks if c.citation == "PDPL-29")
    assert "outside the Kingdom" in art29  # Article 29 governs cross-border transfers
