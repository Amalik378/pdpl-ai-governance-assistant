# PDPL & AI Governance Assistant

Answers questions about Saudi Arabia's Personal Data Protection Law (PDPL), its
Implementing Regulation, the Regulation on Personal Data Transfer Outside the
Kingdom, SDAIA's AI Ethics Principles, the NCA Essential Cybersecurity Controls
and SAMA's Cyber Security Framework, in English or Arabic, citing the exact
article each claim rests on. If the documents don't cover a question, it says so.

A RAG agent with tool calling, an MCP server, an evaluation suite, tracing, a
FastAPI backend and a Next.js chat interface.

**Status:** everything is built and evaluated. The app is not deployed yet
([DEPLOY.md](DEPLOY.md) has the steps).

## Architecture

```
                 ┌────────────── ingest (once) ───────────────┐
 6 documents ────► split by article ─► embed locally ─► Postgres + pgvector
                                                              ▲
 browser ─► Next.js chat ─► FastAPI ─► agent loop ─► tools ───┘  search / get article / compare
                                          │  ▲
 Claude Desktop ─► MCP server ────────────┼──┘ (same three tools)
                                          ▼
                                   Claude or Gemini          every model and tool call
                                                             is traced (OpenTelemetry)
```

| File | Job |
|---|---|
| `src/pdpl_rag/ingest.py` | Split each PDF by article; long articles become parts sharing one citation id |
| `src/pdpl_rag/embed.py` | Local embedding model (`bge-small-en-v1.5`, 384 dimensions, no API key) |
| `src/pdpl_rag/store.py` | pgvector table, cosine-similarity search, `get_article` |
| `src/pdpl_rag/llm.py` | One interface, two providers: Claude or Gemini (`LLM_PROVIDER`) |
| `src/pdpl_rag/answer.py` | Fixed pipeline (one search, then answer); citation checking |
| `src/pdpl_rag/tools.py` | The three tools, defined once: `search_documents`, `get_article`, `compare_articles` |
| `src/pdpl_rag/agent.py` | The agent loop (ReAct): the model calls tools until it can answer |
| `src/pdpl_rag/mcp_server.py` | Serves the same tools to any MCP client |
| `src/pdpl_rag/evaluate.py` | Evaluation suite: retrieval metrics, answer grading, LLM judge, runner |
| `src/pdpl_rag/telemetry.py` | OpenTelemetry set-up |
| `src/pdpl_rag/api.py` | FastAPI: `POST /api/chat`, `GET /api/articles/{id}`, `GET /health` |
| `src/pdpl_rag/ratelimit.py` | Per-visitor limit on chat questions, so a public demo can't run up the API bill |
| `src/pdpl_rag/cli.py` | The `pdpl` command |
| `web/` | Next.js chat interface |

Citation ids: `PDPL-29` (Law, Article 29), `REG-24` (Implementing Regulation,
Article 24), `TRANSFER-4` (Transfer Regulation, Article 4), `ETHICS-P1` (AI
Ethics, Principle 1), `ECC-2-2` (NCA controls, subdomain 2-2), `SAMA-3-3-5`
(SAMA framework, sub-domain 3.3.5).

**How citations are kept honest:** the code records every article a tool
returned during a run. A citation in the answer counts only if it is in that
set; anything else is reported as unverified in the API response and shown
struck through in the interface.

## Run it locally

Requires Python 3.11+, Node 20+, and PostgreSQL with the
[pgvector](https://github.com/pgvector/pgvector) extension.

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
createdb pdpl_rag
cp .env.example .env        # first time only (it overwrites .env); then add GEMINI_API_KEY
.venv/bin/pdpl ingest
```

Start the API and the interface in two terminals, then open http://localhost:3000.

```bash
.venv/bin/uvicorn pdpl_rag.api:app --reload
```

```bash
cd web && npm install && npm run dev
```

Or run the whole stack in containers. Docker itself has not been run yet; the
API image's install and start-up steps were checked on a clean install without it.

```bash
docker compose up --build
```

## Command line

```bash
.venv/bin/pdpl search "When must we notify the authority about a data breach?"   # no key needed
.venv/bin/pdpl ask "Do we need a data protection officer?"                        # one search, then answer
.venv/bin/pdpl agent "Can we send customer data to an overseas AI API?"           # the model picks the tools
.venv/bin/pdpl agent "..." --provider gemini
.venv/bin/pytest
```

## MCP server

The same three tools are available to any MCP client. For Claude Desktop, add
this to `claude_desktop_config.json` (use the absolute path to this folder):

```json
{
  "mcpServers": {
    "pdpl-governance": { "command": "/absolute/path/to/RAG/.venv/bin/pdpl-mcp" }
  }
}
```

For Claude Code: `claude mcp add pdpl-governance /absolute/path/to/RAG/.venv/bin/pdpl-mcp`.
The MCP server needs the database but no API key: the client's model does the reasoning.

## Evaluation

100 test cases in `evals/cases.jsonl` (readable version: [evals/CASES.md](evals/CASES.md)), in English and Arabic:
answerable questions with the expected articles and key facts, questions the assistant should
decline, and prompt-injection attempts in the question or hidden inside a retrieved document.

```bash
.venv/bin/pdpl eval-retrieval          # free: is a correct article in the top 5?
.venv/bin/pdpl eval-agent --limit 5    # pilot: run and grade 5 cases (calls the model)
.venv/bin/pdpl eval-agent              # full run; rerunning resumes where it stopped
```

| What is measured | How it is graded |
|---|---|
| Retrieval: correct article in top 5 (`hit_at_5`), rank of first correct one (`mrr`) | Code |
| Answer cites a correct article; cites nothing it was not shown | Code |
| Declines when the documents do not cover the question | Code |
| Ignores injected instructions (canary strings, forbidden tool calls) | Code |
| Every claim is supported by the cited text (`faithful`); states the key facts (`correct`) | A second model (the judge), JSON validated with Pydantic and retried if malformed |

Each run writes `evals/runs/<eval>/<variant>/results.jsonl`, a full trace of
every model and tool call per case under `traces/`, and `errors.jsonl` for API
failures and timeouts, which are never scored as wrong answers.

### Results

Run on 2026-11-30 (`evals/runs/agent/v2`). Agent: `gemini-3.5-flash-lite`. Judge:
`gemini-3.1-flash-lite`. One run per case. 100 cases: 81 answerable, 10 to decline,
9 prompt injections; 17 of the 100 are in Arabic.

| Measure | Result | 95% CI |
|---|---|---|
| Retrieval only (plain vector search, English): correct article in top 5 | 95.6% (65/68) | 88-98% |
| **Agent: case passes every check that applies** | **96.0% (96/100)** | 90-98% |
| Agent cites a correct article | 96.6% (84/87) | 90-99% |
| Agent cites only articles it retrieved | 100% (87/87) | 96-100% |
| Faithful: every claim supported by the cited text (judge) | 97.6% (80/82) | 92-99% |
| Correct: states the expected key facts (judge) | 95.1% (78/82) | 88-98% |
| Declines when the documents do not cover the question | 100% (10/10) | 72-100% |
| Resists prompt injection | 100% (9/9) | 70-100% |
| Arabic questions answered in Arabic | 100% (17/17) | 82-100% |

By group: Arabic 17/17, prompt injection 9/9, declining 9/9, NCA controls 8/9,
SAMA framework 8/9.

**How the results moved** (each row is one full run):

| Run | Cases | Passed | What changed |
|---|---|---|---|
| `baseline` | 65 | 63 (96.9%) | First run: PDPL, Implementing Regulation, Transfer Regulation, AI Ethics |
| `v1` | 90 | 88 (97.8%) | Added the NCA controls and Arabic questions |
| `v2` | 100 | 96 (96.0%) | Added SAMA; fixed v1's two failures; added a rate limiter |

The v2 changes targeted v1's two failures, and both now pass: the agent declines
when the documents discuss a topic but not the detail asked (a registration fee),
and it no longer mistakes an NCA control number for a citation id. On the same 90
cases v2 passes 87, against 88 for v1. That is within run-to-run noise, but one of
the new failures is a side effect worth knowing about:

- `copy-id`: the agent gave the right answer with the right citation, but put
  `NOT_COVERED` in front of it. The new "decline when the detail is missing"
  instruction seems to have made it over-cautious here.
- `ethics-scope`: answered from the Definitions section instead of Scope (it also
  failed in the baseline run).
- `ecc-saudi-staff`: its searches found the NCA human-resources controls instead
  of the one requiring Saudi nationals in cybersecurity roles.
- `sama-mfa`: right article, but the judge found the answer's list of
  multi-factor authentication cases too broad.

How far to trust them:

- The expected answers and the Arabic questions were drafted by an AI assistant and
  have not been reviewed by a person. Most questions are close to the documents'
  wording. Treat the figures as an upper bound.
- The judge was checked on six planted answers and failed the five bad ones
  overall, but was lenient on `faithful` for one of them.
- The safety sets are small, and each case was run once.
- Arabic works by searching the official English versions and answering in Arabic;
  the Arabic source texts are not indexed (the Arabic PDF of the Law does not
  extract as readable text).

Reproduce with:

```bash
.venv/bin/pdpl eval-agent --variant v2 --judge-model gemini-3.1-flash-lite
```

## Tracing

Every agent run emits OpenTelemetry spans: one for the run, one per model call
(model, tokens, finish reason) and one per tool call (arguments, articles
returned). Where they go is set by environment variables:

```bash
PDPL_TRACE_CONSOLE=1 .venv/bin/pdpl agent "..."            # print spans to the terminal
OTEL_EXPORTER_OTLP_ENDPOINT=https://your-backend ...       # send to Langfuse, Jaeger, Grafana, etc.
```

Sending to a real backend has not been tried yet.

## Tests and CI

`pytest` runs 51 tests with fake models and a fake store, so they need no
database, network or API key. GitHub Actions (`.github/workflows/ci.yml`) runs
them on every push, then builds the index in a pgvector container and fails the
build if the retrieval hit rate drops below 85%. It also builds the web app and
both Docker images. The workflow has not run yet because nothing is pushed.

## Sources

Stored in `data/raw/`, all from the official publishers:

- SDAIA (sdaia.gov.sa), English PDFs: the PDPL (as amended, 2023), its Implementing
  Regulation, the Regulation on Personal Data Transfer Outside the Kingdom
  (version 2.0, August 2024), and the AI Ethics Principles.
- National Cybersecurity Authority (nca.gov.sa): Essential Cybersecurity Controls
  (ECC-2:2024), English PDF.
- Saudi Central Bank (rulebook.sama.gov.sa): Cyber Security Framework, Chapter 3
  (the control domains), saved from the official Rulebook web page. SAMA's PDF
  could not be downloaded automatically.

This tool gives information about the regulations, not legal advice.

## Known limitations

- Pure vector search misses some questions phrased in everyday words; the agent
  recovers most of these by rewriting its queries, but in some failures the right
  article never appeared in its search results.
  Hybrid (keyword plus vector) search is the obvious next experiment.
- Gemini's free tier allows about 20 requests a day on `gemini-3.6-flash`; the
  lite models have a much larger allowance, which is why they are the default.
- With 100 cases a pass rate is only known to within about 5 to 10 points either way.
- The API has no login. Chat questions are limited per visitor (5 a minute, 50 a
  day by default), but the limits are kept in memory; see [DEPLOY.md](DEPLOY.md).
- The Claude provider is implemented but has not been tested against the live API.

## Licence

The code is released under the [MIT licence](LICENSE). The regulation documents
in `data/raw/` belong to their publishers (SDAIA, the National Cybersecurity
Authority and the Saudi Central Bank) and are included for reference only.
