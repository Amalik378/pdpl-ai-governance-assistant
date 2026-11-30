"""One small interface over two model providers, so the rest of the code
never imports a vendor SDK directly. Switch with LLM_PROVIDER=claude|gemini.

Two ways to use a model:
  * complete(system, user)      - one question in, one answer out (Layer 1)
  * start_chat(system, tools)   - a conversation in which the model may ask
                                  for tool calls (Layer 2, see agent.py)
"""
from __future__ import annotations

import os
import random
import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from .config import settings

if TYPE_CHECKING:
    from .tools import Tool, ToolResult


class LLMError(RuntimeError):
    """The provider could not produce an answer (bad key, refusal, outage)."""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass(frozen=True)
class Turn:
    """One reply from the model: some text, and/or tools it wants us to run."""
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    # Tracing data, read from the provider's response (not from our config):
    model: str = ""                              # the model that actually served the call
    usage: dict = field(default_factory=dict)    # input_tokens / output_tokens
    stop_reason: str = ""
    latency_s: float = 0.0


class ChatSession(Protocol):
    def send_user(self, text: str) -> Turn: ...
    def send_tool_results(self, results: list[tuple[ToolCall, ToolResult]]) -> Turn: ...


class LLM(Protocol):
    name: str

    def complete(self, system: str, user: str) -> str: ...
    def start_chat(self, system: str, tools: list[Tool]) -> ChatSession: ...


# ---------------- Claude ----------------

class ClaudeLLM:
    def __init__(self, model: str = settings.claude_model):
        import anthropic

        if not os.getenv("ANTHROPIC_API_KEY"):
            raise LLMError("ANTHROPIC_API_KEY is not set. Copy .env.example to .env and add your key")
        self._anthropic = anthropic
        # The SDK retries rate limits and server errors with jittered backoff.
        self.client = anthropic.Anthropic(max_retries=4)  # reads ANTHROPIC_API_KEY
        self.model = model
        self.name = f"claude:{model}"

    def _create(self, **kwargs):
        """One API request, with provider errors translated to LLMError."""
        a = self._anthropic
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                # If a safety classifier declines, the API retries on a fallback model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                **kwargs,
            )
        except a.AuthenticationError as e:
            raise LLMError("Claude rejected the API key. Check ANTHROPIC_API_KEY in .env") from e
        except a.RateLimitError as e:
            raise LLMError("Claude rate limit hit; wait a moment and retry") from e
        except a.APIStatusError as e:
            raise LLMError(f"Claude API error {e.status_code}: {e.message}") from e
        except a.APIConnectionError as e:
            raise LLMError("Could not reach the Claude API (network)") from e
        if response.stop_reason == "refusal":
            raise LLMError("Claude declined to answer this request")
        return response

    def complete(self, system: str, user: str) -> str:
        response = self._create(system=system, messages=[{"role": "user", "content": user}])
        return "".join(block.text for block in response.content if block.type == "text")

    def start_chat(self, system: str, tools: list[Tool]) -> ChatSession:
        return _ClaudeSession(self, system, tools)


class _ClaudeSession:
    """Claude's API is stateless: we keep the message list and resend it each turn."""

    def __init__(self, llm: ClaudeLLM, system: str, tools: list[Tool]):
        self.llm, self.system = llm, system
        self.tools = [
            # strict=True guarantees the arguments match the schema exactly
            {"name": t.name, "description": t.description, "input_schema": t.parameters, "strict": True}
            for t in tools
        ]
        self.messages: list[dict] = []

    def _send(self, content) -> Turn:
        self.messages.append({"role": "user", "content": content})
        started = time.perf_counter()
        response = self.llm._create(system=self.system, tools=self.tools, messages=self.messages)
        latency = time.perf_counter() - started
        # Keep the whole reply (text, thinking and tool_use blocks) in the history.
        self.messages.append({"role": "assistant", "content": response.content})
        return Turn(
            text="".join(b.text for b in response.content if b.type == "text"),
            tool_calls=[ToolCall(b.id, b.name, dict(b.input)) for b in response.content if b.type == "tool_use"],
            model=response.model,
            usage={"input_tokens": response.usage.input_tokens, "output_tokens": response.usage.output_tokens},
            stop_reason=response.stop_reason or "",
            latency_s=latency,
        )

    def send_user(self, text: str) -> Turn:
        return self._send(text)

    def send_tool_results(self, results: list[tuple[ToolCall, ToolResult]]) -> Turn:
        # All results of one turn go back together in a single user message.
        return self._send([
            {"type": "tool_result", "tool_use_id": call.id, "content": result.text, "is_error": result.is_error}
            for call, result in results
        ])


# ---------------- Gemini ----------------

class GeminiLLM:
    def __init__(self, model: str = settings.gemini_model):
        from google import genai
        from google.genai import errors, types

        if not (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")):
            raise LLMError("GEMINI_API_KEY is not set. Copy .env.example to .env and add your key")
        self._types, self._errors = types, errors
        self.client = genai.Client()  # reads GEMINI_API_KEY
        self.model = model
        self.name = f"gemini:{model}"

    def complete(self, system: str, user: str) -> str:
        response = self._call(lambda: self.client.models.generate_content(
            model=self.model,
            contents=user,
            config=self._types.GenerateContentConfig(system_instruction=system),
        ))
        if not response.text:
            raise LLMError("Gemini returned no text (blocked or empty response)")
        return response.text

    def start_chat(self, system: str, tools: list[Tool]) -> ChatSession:
        return _GeminiSession(self, system, tools)


    def _call(self, fn):
        """Run one Gemini request. Rate limits (429) and overload (503) are retried,
        waiting as long as the API asks - the free tier allows only a few calls a minute."""
        for attempt in range(8):
            try:
                return fn()
            except self._errors.APIError as e:
                if e.code not in (429, 503) or attempt == 7 or "per day" in str(e).lower():
                    raise LLMError(f"Gemini API error {e.code}: {e.message}") from e
                asked = re.search(r"retry in ([\d.]+)s", str(e))
                delay = float(asked.group(1)) + 1 if asked else min(60, 4 * 2 ** attempt)
                time.sleep(delay + random.uniform(0, 2))  # jitter so parallel workers don't retry together


class _GeminiSession:
    """The Gemini SDK's chat object keeps the history for us."""

    def __init__(self, llm: GeminiLLM, system: str, tools: list[Tool]):
        types = llm._types
        self.llm = llm
        declarations = [
            types.FunctionDeclaration(name=t.name, description=t.description, parameters_json_schema=t.parameters)
            for t in tools
        ]
        self.chat = llm.client.chats.create(
            model=llm.model,
            config=types.GenerateContentConfig(
                system_instruction=system,
                tools=[types.Tool(function_declarations=declarations)],
                # We run the tools ourselves in agent.py, so turn the SDK's own loop off.
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            ),
        )

    def _send(self, message) -> Turn:
        started = time.perf_counter()
        response = self.llm._call(lambda: self.chat.send_message(message))
        latency = time.perf_counter() - started  # includes any time spent waiting on rate limits
        candidate = response.candidates[0] if response.candidates else None
        parts = candidate.content.parts if candidate and candidate.content else None
        meta = response.usage_metadata
        return Turn(
            text="".join(p.text for p in parts or [] if p.text and not p.thought),
            tool_calls=[
                ToolCall(fc.id or fc.name, fc.name, dict(fc.args or {}))
                for fc in response.function_calls or []
            ],
            model=response.model_version or "",
            usage={
                "input_tokens": (meta.prompt_token_count or 0) if meta else 0,
                "output_tokens": (meta.candidates_token_count or 0) if meta else 0,
            },
            stop_reason=str(candidate.finish_reason.name).lower() if candidate and candidate.finish_reason else "",
            latency_s=latency,
        )

    def send_user(self, text: str) -> Turn:
        return self._send(text)

    def send_tool_results(self, results: list[tuple[ToolCall, ToolResult]]) -> Turn:
        types = self.llm._types
        return self._send([
            types.Part(function_response=types.FunctionResponse(
                id=call.id if call.id != call.name else None,
                name=call.name,
                response={"error" if result.is_error else "result": result.text},
            ))
            for call, result in results
        ])


def get_llm(provider: str | None = None, model: str | None = None) -> LLM:
    provider = (provider or settings.llm_provider).lower()
    if provider == "claude":
        return ClaudeLLM(model) if model else ClaudeLLM()
    if provider == "gemini":
        return GeminiLLM(model) if model else GeminiLLM()
    raise ValueError(f"Unknown LLM_PROVIDER {provider!r}; use 'claude' or 'gemini'")
