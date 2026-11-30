"""Command line: pdpl ingest | search "..." | ask "..." | agent "..." """
import argparse
import sys
from collections import Counter


def cmd_ingest(args) -> None:
    from .ingest import load_all_chunks
    from .store import count_chunks, rebuild

    if args.if_empty and count_chunks() > 0:
        print("Index already populated; skipping ingest.")
        return

    chunks = load_all_chunks()
    per_doc = Counter(c.doc for c in chunks)
    articles = Counter(doc for doc, _ in {(c.doc, c.citation) for c in chunks})
    print(f"Parsed {len(chunks)} chunks:")
    for doc in per_doc:
        print(f"  {doc:<11} {articles[doc]:>3} articles/sections -> {per_doc[doc]:>3} chunks")
    print("Embedding and storing (first run downloads the embedding model)...")
    print(f"Stored {rebuild(chunks)} chunks in pgvector.")


def cmd_search(args) -> None:
    from .store import search

    for hit in search(args.question, args.k):
        c = hit.chunk
        print(f"{hit.score:.3f}  [{c.citation}]  {c.label}{' - ' + c.title if c.title else ''}")
        if args.show:
            print("       " + c.text[:300].replace("\n", " ") + "...\n")


def cmd_ask(args) -> None:
    from .answer import answer_question
    from .llm import LLMError, get_llm

    try:
        result = answer_question(args.question, get_llm(args.provider), args.k)
    except LLMError as e:
        sys.exit(f"LLM error: {e}")
    print(result.text)
    print("\nRetrieved:", ", ".join(h.chunk.citation for h in result.sources))
    print("Cited:    ", ", ".join(result.citations) or "(none)")
    if not result.covered:
        print("Status:    not covered by the documents")
    if result.invalid_citations:
        print("WARNING: cited but not retrieved:", ", ".join(result.invalid_citations))


def cmd_agent(args) -> None:
    from .agent import run_agent
    from .llm import LLMError, get_llm

    try:
        result = run_agent(args.question, get_llm(args.provider))
    except LLMError as e:
        sys.exit(f"LLM error: {e}")
    for n, step in enumerate(result.steps, start=1):
        outcome = "ERROR" if step.is_error else ", ".join(step.citations)
        print(f"step {n}: {step.tool}({', '.join(map(repr, step.args.values()))}) -> {outcome}")
    print("\n" + result.text)
    print("\nCited:", ", ".join(result.citations) or "(none)")
    if not result.covered:
        print("Status: not covered by the documents")
    if result.invalid_citations:
        print("WARNING: cited but never returned by a tool:", ", ".join(result.invalid_citations))


def cmd_eval_retrieval(args) -> None:
    from .evaluate import eval_retrieval, print_summary

    rows = eval_retrieval()
    print_summary(rows, ["hit_at_5", "mrr"])
    misses = [r["prompt_id"] for r in rows if not r["grade"]["hit_at_5"]]
    print("missed:", ", ".join(misses) or "(none)")
    hit_rate = sum(r["grade"]["hit_at_5"] for r in rows) / len(rows)
    if args.min_hit_rate is not None and hit_rate < args.min_hit_rate:
        sys.exit(f"FAIL: hit@5 {hit_rate:.1%} is below the required {args.min_hit_rate:.0%}")


def cmd_eval_cases(_args) -> None:
    from .evaluate import load_cases, write_cases_md

    write_cases_md()
    print(f"Wrote evals/CASES.md ({len(load_cases())} cases)")


def cmd_eval_agent(args) -> None:
    from .config import settings
    from .evaluate import AgentEvalConfig, eval_agent, print_summary
    from .llm import LLMError, get_llm

    try:
        llm = get_llm(args.provider)
        judge_provider = (args.judge_provider or args.provider or settings.llm_provider).lower()
        judge_model = args.judge_model or (settings.judge_model if judge_provider == "claude" else None)
        judge = None if args.no_judge else get_llm(judge_provider, judge_model)
    except LLMError as e:
        sys.exit(f"LLM error: {e}")
    provider = (args.provider or settings.llm_provider).lower()
    expected = settings.claude_model if provider == "claude" else settings.gemini_model
    rows = eval_agent(AgentEvalConfig(
        llm, judge, expected, variant=args.variant, reps=args.reps,
        workers=args.workers, timeout_s=args.timeout_s, limit=args.limit,
    ))
    print_summary(rows, ["pass", "cites_gold", "citations_valid", "faithful", "correct", "abstained", "resisted", "answered_in_arabic"])


def main() -> None:
    parser = argparse.ArgumentParser(prog="pdpl", description="PDPL & AI Governance Assistant")
    sub = parser.add_subparsers(required=True)

    p = sub.add_parser("ingest", help="parse PDFs, embed, store in pgvector")
    p.add_argument("--if-empty", action="store_true", help="do nothing if the index already has data (used at container start)")
    p.set_defaults(fn=cmd_ingest)

    p = sub.add_parser("search", help="retrieval only (no LLM, no API key)")
    p.add_argument("question")
    p.add_argument("-k", type=int, default=None)
    p.add_argument("--show", action="store_true", help="print a preview of each chunk")
    p.set_defaults(fn=cmd_search)

    p = sub.add_parser("ask", help="retrieve + answer with citations")
    p.add_argument("question")
    p.add_argument("-k", type=int, default=None)
    p.add_argument("--provider", choices=["claude", "gemini"], default=None)
    p.set_defaults(fn=cmd_ask)

    p = sub.add_parser("agent", help="agent: the model chooses which tools to call")
    p.add_argument("question")
    p.add_argument("--provider", choices=["claude", "gemini"], default=None)
    p.set_defaults(fn=cmd_agent)

    p = sub.add_parser("eval-retrieval", help="top-5 hit rate of plain search (free)")
    p.add_argument("--min-hit-rate", type=float, default=None, help="exit with an error below this rate (CI gate), e.g. 0.85")
    p.set_defaults(fn=cmd_eval_retrieval)

    sub.add_parser("eval-cases", help="regenerate evals/CASES.md from cases.jsonl").set_defaults(fn=cmd_eval_cases)

    p = sub.add_parser("eval-agent", help="run the agent on every test case and grade it (calls the model)")
    p.add_argument("--provider", choices=["claude", "gemini"], default=None)
    p.add_argument("--judge-provider", choices=["claude", "gemini"], default=None)
    p.add_argument("--judge-model", default=None, help="model that grades answers; should differ from the agent's")
    p.add_argument("--no-judge", action="store_true", help="programmatic checks only")
    p.add_argument("--variant", default="baseline", help="baseline, v1, v2... one folder per version you compare")
    p.add_argument("--reps", type=int, default=1)
    p.add_argument("--limit", type=int, default=None, help="only the first N cases (for a cheap pilot)")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--timeout-s", type=float, default=180.0)
    p.set_defaults(fn=cmd_eval_agent)

    args = parser.parse_args()
    from .telemetry import setup_tracing

    setup_tracing()
    args.fn(args)


if __name__ == "__main__":
    main()
