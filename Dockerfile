# API image: FastAPI + the agent + the local embedding model.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    FASTEMBED_CACHE_PATH=/app/.cache/fastembed
WORKDIR /app

# Dependencies first, so this layer is reused when only the source changes.
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir -e .

# Bake the embedding model into the image so start-up needs no download.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')"

COPY data ./data
COPY evals/cases.jsonl ./evals/cases.jsonl

RUN useradd --create-home app && chown -R app /app
USER app

EXPOSE 8000
# Fill the vector index on first start, then serve.
# --proxy-headers: behind a reverse proxy, read the visitor's real IP (for rate limiting) from the
# X-Forwarded-For header. Only proxies listed in FORWARDED_ALLOW_IPS are trusted (default: none).
CMD ["sh", "-c", "pdpl ingest --if-empty && uvicorn pdpl_rag.api:app --host 0.0.0.0 --port 8000 --proxy-headers"]
