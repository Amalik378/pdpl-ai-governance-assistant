"""Tracing with OpenTelemetry (OTel), the vendor-neutral standard.

The agent emits one span per run, one per model call and one per tool call.
Where those spans go is decided by environment variables, not code:

  OTEL_EXPORTER_OTLP_ENDPOINT=...   send to any OTLP backend (Langfuse, Jaeger,
                                    Grafana Tempo, Honeycomb, AWS X-Ray via ADOT...)
  PDPL_TRACE_CONSOLE=1              print spans to the terminal (for learning/debugging)
  neither                           spans are created but discarded (no overhead to speak of)

Attribute names follow OTel's GenAI conventions (gen_ai.*) so backends that
understand LLM traces show model, tokens and tool calls properly.
"""
import os

from opentelemetry import trace

tracer = trace.get_tracer("pdpl_rag")
_configured = False


def setup_tracing() -> None:
    """Call once at start-up (the API and CLI do). Safe to call again."""
    global _configured
    if _configured:
        return
    _configured = True
    endpoint, console = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"), os.getenv("PDPL_TRACE_CONSOLE")
    if not (endpoint or console):
        return

    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter, SimpleSpanProcessor

    provider = TracerProvider(resource=Resource.create({"service.name": "pdpl-assistant"}))
    if endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))  # reads the OTEL_* env vars
    if console:
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    trace.set_tracer_provider(provider)
