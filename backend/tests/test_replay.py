"""Recorded model answers."""

import asyncio

from app.agent import llm, replay
from app.agent.llm import Reply, ToolCall, Usage


def ask(client, *messages):
    return asyncio.run(client.complete(list(messages), []))


def user(text):
    return {"role": "user", "content": text}


CALLED = {"role": "assistant", "content": None, "tool_calls": []}
RESULT = {"role": "tool", "tool_call_id": "a", "content": "ok"}


def test_what_was_recorded_is_found_by_sentence_and_step(tmp_path):
    path = str(tmp_path / "recorded.jsonl")
    first = Reply(tool_calls=[ToolCall("a", "get_help", "{}")], usage=Usage(1, 2, 3), host="h")
    live = replay.Recorder(llm.Fake([first, Reply(text="Buyurun.")]), path)
    ask(live, user("Davamiyyəti necə qeyd edim?"))
    ask(live, user("Davamiyyəti necə qeyd edim?"), CALLED, RESULT)

    recorded = replay.Client(path)
    said = user("  davamiyyəti   necə qeyd edim ")  # other spacing, case and punctuation
    found = ask(recorded, user("əvvəlki"), said)
    assert found.tool_calls == first.tool_calls
    assert (found.usage, found.host) == (Usage(), "replay")  # nothing was spent now
    assert ask(recorded, said, CALLED, RESULT).text == "Buyurun."


def test_an_unrecorded_sentence_says_so(tmp_path):
    client = replay.Client(str(tmp_path / "none.jsonl"))
    assert "yazılmış cavab yoxdur" in ask(client, user("salam")).text
    assert client.label == "replay"
