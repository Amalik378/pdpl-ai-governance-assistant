"""Step 3 of RAG: store chunks + vectors in Postgres (pgvector) and search them."""
from __future__ import annotations

from dataclasses import dataclass

import psycopg
from pgvector.psycopg import register_vector

from .config import settings
from .embed import embed_passages, embed_query
from .ingest import Chunk

SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS chunks (
    id        text PRIMARY KEY,
    citation  text NOT NULL,
    doc       text NOT NULL,
    label     text NOT NULL,
    title     text NOT NULL,
    text      text NOT NULL,
    embedding vector({settings.embed_dim}) NOT NULL
);
-- HNSW = approximate nearest-neighbour index. Unnecessary at ~150 rows,
-- but it is what keeps search fast when the table has millions.
CREATE INDEX IF NOT EXISTS chunks_embedding_idx
    ON chunks USING hnsw (embedding vector_cosine_ops);
"""


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float  # cosine similarity, 1.0 = identical meaning


def connect() -> psycopg.Connection:
    conn = psycopg.connect(settings.database_url, autocommit=True)
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    register_vector(conn)  # lets psycopg send/receive numpy arrays as vectors
    return conn


def count_chunks() -> int:
    with connect() as conn:
        conn.execute(SCHEMA)
        return conn.execute("SELECT count(*) FROM chunks").fetchone()[0]


def rebuild(chunks: list[Chunk]) -> int:
    """Embed every chunk and replace the table contents."""
    vectors = embed_passages([c.embed_text for c in chunks])
    with connect() as conn:
        conn.execute(SCHEMA)
        with conn.transaction():
            conn.execute("TRUNCATE chunks")
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO chunks VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    [(c.id, c.citation, c.doc, c.label, c.title, c.text, v)
                     for c, v in zip(chunks, vectors)],
                )
    return len(chunks)


def search(question: str, k: int | None = None) -> list[Hit]:
    """Return the k chunks whose meaning is closest to the question."""
    vector = embed_query(question)
    with connect() as conn:
        rows = conn.execute(
            # <=> is pgvector's cosine *distance*; similarity = 1 - distance
            """SELECT id, citation, doc, label, title, text, 1 - (embedding <=> %s) AS score
               FROM chunks ORDER BY embedding <=> %s LIMIT %s""",
            (vector, vector, k or settings.top_k),
        ).fetchall()
    return [Hit(Chunk(*row[:6]), float(row[6])) for row in rows]


def get_article(citation: str) -> list[Chunk]:
    """Fetch every part of one article by its citation id, e.g. 'PDPL-29'."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, citation, doc, label, title, text FROM chunks WHERE citation = %s ORDER BY id",
            (citation,),
        ).fetchall()
    return [Chunk(*row) for row in rows]
