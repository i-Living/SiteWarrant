"""Wrappers that put an agent's work on the trace and count what it spends.

The runner does not know about tracing or token budgets: it asks a client for a reply and a tool
provider for facts. Wrapping both keeps the loop readable and makes the nesting honest — a model
span is a child of the agent span because the context variable says so, not because someone
passed a parent around by hand.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.agents.llm import LlmClient, LlmReply
from app.agents.models import LlmCallStat, ToolResult
from app.agents.runner import ToolProvider
from app.telemetry import Tracer


class TokenLimitExceeded(RuntimeError):
    """The audit's token ceiling was reached; the agent stops rather than finishing the page."""

    def __init__(
        self,
        spent_tokens: int,
        limit_tokens: int,
        *,
        tokens_in: int,
        tokens_out: int,
        calls: list[LlmCallStat],
    ) -> None:
        super().__init__(f"audit token limit reached: {spent_tokens} of {limit_tokens} tokens")
        self.spent_tokens = spent_tokens
        self.limit_tokens = limit_tokens
        self.tokens_in = tokens_in
        self.tokens_out = tokens_out
        self.calls = calls


class TracedLlm:
    """A model client that records a span and the measured tokens of every call."""

    def __init__(
        self,
        inner: LlmClient,
        *,
        tracer: Tracer,
        agent: str,
        token_limit: int | None = None,
    ) -> None:
        self._inner = inner
        self._tracer = tracer
        self._agent = agent
        self._limit = token_limit
        # A plain attribute, not a property: the client protocol promises a settable name.
        self.model = inner.model
        self.calls = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self._call_stats: list[LlmCallStat] = []

    async def complete(
        self, *, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LlmReply:
        spent = self.tokens_in + self.tokens_out
        if self._limit is not None and spent >= self._limit:
            raise TokenLimitExceeded(
                spent,
                self._limit,
                tokens_in=self.tokens_in,
                tokens_out=self.tokens_out,
                calls=list(self._call_stats),
            )
        with self._tracer.span("llm.call", agent=self._agent, model=self.model) as span:
            reply = await self._inner.complete(messages=messages, tools=tools)
            span.attributes.update(
                {
                    "tokens_in": reply.tokens_in,
                    "tokens_out": reply.tokens_out,
                    "latency_ms": reply.latency_ms,
                    "tool_calls": len(reply.tool_calls),
                }
            )
        self.calls += 1
        self.tokens_in += reply.tokens_in
        self.tokens_out += reply.tokens_out
        self._call_stats.append(
            LlmCallStat(
                tokens_in=reply.tokens_in,
                tokens_out=reply.tokens_out,
                latency_ms=reply.latency_ms,
            )
        )
        return reply


class TracedTools:
    """A tool provider that records one span per call, with the size of what came back."""

    def __init__(self, inner: ToolProvider, *, tracer: Tracer, agent: str) -> None:
        self._inner = inner
        self._tracer = tracer
        self._agent = agent

    async def schemas(self, names: Sequence[str]) -> list[dict[str, Any]]:
        return await self._inner.schemas(names)

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        with self._tracer.span("tool.call", agent=self._agent, tool=name) as span:
            result = await self._inner.call(name, arguments)
            span.attributes["result_chars"] = len(result.text)
            span.attributes["result_images"] = len(result.images)
        return result
