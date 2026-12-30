"""Recorded model answers, found by the teacher's sentence and the step within it."""

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from app import names
from app.agent.llm import Client as Model
from app.agent.llm import Message, Reply, ToolCall, Usage

_NOT_RECORDED = (
    "Bu cümlə üçün yazılmış cavab yoxdur. Yazılmış cavab rejimində yalnız əvvəlcədən"
    " yazılmış cümlələr işləyir."
)


def _key(messages: list[Message]) -> tuple[str, int]:
    """The last sentence, without case, punctuation and spacing, and how many answers it had."""
    last = max(i for i, message in enumerate(messages) if message["role"] == "user")
    said = names.normalize(messages[last]["content"])
    text = "".join(c if c.isalnum() else " " for c in said)
    step = sum(message["role"] == "assistant" for message in messages[last:])
    return " ".join(text.split()), step


class Client:
    label = "replay"

    def __init__(self, path: str) -> None:
        self._replies: dict[tuple[str, int], dict[str, Any]] = {}
        if (file := Path(path)).exists():
            for line in file.read_text(encoding="utf-8").splitlines():
                record = json.loads(line)
                self._replies[record["text"], record["step"]] = record["reply"]

    async def complete(self, messages: list[Message], tools: list[dict[str, Any]]) -> Reply:
        found = self._replies.get(_key(messages))
        if found is None:
            return Reply(text=_NOT_RECORDED, host="replay")
        return Reply(
            text=found["text"],
            tool_calls=[ToolCall(**call) for call in found["tool_calls"]],
            finish_reason=found["finish_reason"],
            host="replay",
            usage=Usage(),  # nothing was spent now
        )


class Recorder:
    """Passes everything on to a live model and keeps its answers for `Client`."""

    def __init__(self, model: Model, path: str) -> None:
        self.label = model.label
        self._model, self._path = model, Path(path)

    async def complete(self, messages: list[Message], tools: list[dict[str, Any]]) -> Reply:
        reply = await self._model.complete(messages, tools)
        text, step = _key(messages)
        kept = {"text": text, "step": step, "reply": asdict(reply)}
        with self._path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(kept, ensure_ascii=False) + "\n")
        return reply
