"""Step 2 of RAG: turn text into vectors.

An embedding model maps text to a list of numbers (here 384 of them) such that
texts with similar meaning land close together. We embed every chunk once at
ingest time, and each question at query time, then compare.

The model runs locally (fastembed + ONNX), so this step needs no API key.
"""
from functools import lru_cache

import numpy as np
from fastembed import TextEmbedding

from .config import settings


@lru_cache(maxsize=1)
def _model() -> TextEmbedding:
    return TextEmbedding(settings.embed_model)  # downloaded on first use, then cached


def embed_passages(texts: list[str]) -> list[np.ndarray]:
    return list(_model().passage_embed(texts))


def embed_query(question: str) -> np.ndarray:
    # bge models are trained with a special prefix on queries; query_embed adds it.
    return next(iter(_model().query_embed(question)))
