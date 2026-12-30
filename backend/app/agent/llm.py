"""The model behind one small interface. The loop does not know which one answers."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

import openai

from app import config

Message = dict[str, Any]

_TIMEOUT_SECONDS = 11.0  # twice this, for the one retry, still fits the time limit of a request
_MAX_OUTPUT_TOKENS = 1500


class LLMUnavailable(Exception):
    """No usable answer came. The text is for the log, never for the teacher."""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON, as the model wrote it


@dataclass(frozen=True)
class Usage:
    cached_input: int = 0
    new_input: int = 0
    output: int = 0

    @property
    def total(self) -> int:
        return self.cached_input + self.new_input + self.output


@dataclass(frozen=True)
class Reply:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage = Usage()
    finish_reason: str = "stop"
    host: str = ""  # who answered; for the log


class Client(Protocol):
    @property
    def label(self) -> str:
        """`<mode>` or `<mode>:<model>`, stored with every run."""

    async def complete(self, messages: list[Message], tools: list[dict[str, Any]]) -> Reply: ...


def cost(usage: Usage, at: datetime) -> float:
    """US dollars for a live answer given at `at` (UTC)."""
    dollars = (
        usage.cached_input * config.PRICE_CACHED_INPUT
        + usage.new_input * config.PRICE_INPUT
        + usage.output * config.PRICE_OUTPUT
    ) / 1_000_000
    peak = at.weekday() < 5 and at.hour in config.PEAK_HOURS_UTC
    return dollars * config.PRICE_PEAK_FACTOR if peak else dollars


def _usage(raw: Any) -> Usage:
    if raw is None:
        return Usage()
    # DeepSeek's own field. Another provider may not send it: then everything counts as new.
    cached = getattr(raw, "prompt_cache_hit_tokens", None) or 0
    return Usage(cached, raw.prompt_tokens - cached, raw.completion_tokens)


class Broken:
    """Stands in for a model that could not be set up: every call says why."""

    def __init__(self, label: str, reason: str) -> None:
        self.label, self._reason = label, reason

    async def complete(self, messages: list[Message], tools: list[dict[str, Any]]) -> Reply:
        raise LLMUnavailable(self._reason)


class DeepSeek:
    """Any OpenAI-compatible host; the settings are DeepSeek's."""

    def __init__(self, base_url: str, model: str, key: str, http_client: Any = None) -> None:
        self.label = f"live:{model}"
        self._host = base_url.split("//")[-1].split("/")[0]
        self._model = model
        self._client = (
            openai.AsyncOpenAI(
                base_url=base_url,
                api_key=key,
                timeout=_TIMEOUT_SECONDS,
                max_retries=1,  # network errors, HTTP 408, 409, 429 and 5xx
                http_client=http_client,
            )
            if key
            else None
        )

    async def complete(self, messages: list[Message], tools: list[dict[str, Any]]) -> Reply:
        if self._client is None:
            raise LLMUnavailable("no API key")
        try:
            answer: Any = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,  # type: ignore[arg-type]
                tools=tools,  # type: ignore[arg-type]
                temperature=0,
                max_tokens=_MAX_OUTPUT_TOKENS,
                extra_body={"thinking": {"type": "disabled"}},
            )
        except openai.APIStatusError as error:
            raise LLMUnavailable(f"{self._host}: HTTP {error.status_code}") from None
        except (openai.OpenAIError, ValueError) as error:
            raise LLMUnavailable(f"{self._host}: {type(error).__name__}") from None
        if not getattr(answer, "choices", None):
            raise LLMUnavailable(f"{self._host}: no choices")
        choice = answer.choices[0]
        return Reply(
            text=(choice.message.content or "").strip(),
            tool_calls=[
                ToolCall(call.id, call.function.name, call.function.arguments)
                for call in choice.message.tool_calls or []
            ],
            usage=_usage(answer.usage),
            finish_reason=choice.finish_reason or "stop",
            host=self._host,
        )


class WithBackup:
    """Asks the second model when the first gives nothing usable."""

    def __init__(self, first: Client, second: Client, is_valid: Callable[[ToolCall], bool]) -> None:
        self.label = first.label
        self._first, self._second, self._is_valid = first, second, is_valid

    async def complete(self, messages: list[Message], tools: list[dict[str, Any]]) -> Reply:
        reply = None
        try:
            reply = await self._first.complete(messages, tools)
        except LLMUnavailable:
            pass
        if reply is not None and self._usable(reply, messages):
            return reply
        try:
            return await self._second.complete(messages, tools)
        except LLMUnavailable:
            if reply is None:
                raise
            return reply  # the loop can still let the model correct it

    def _usable(self, reply: Reply, messages: list[Message]) -> bool:
        if reply.tool_calls:
            return all(map(self._is_valid, reply.tool_calls))
        # After a tool result the model may have nothing to add.
        return bool(reply.text) or messages[-1]["role"] == "tool"


class Fake:
    """Prepared replies, for tests. An exception in the list is raised."""

    label = "fake"

    def __init__(self, replies: list[Reply | Exception]) -> None:
        self._replies = list(replies)
        self.asked: list[list[Message]] = []

    async def complete(self, messages: list[Message], tools: list[dict[str, Any]]) -> Reply:
        self.asked.append(list(messages))
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply
