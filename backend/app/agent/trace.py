"""The request log: every sentence, what the agent did with it, and what it cost."""

import json
import sqlite3
import time
from typing import Any, Literal

from pydantic import BaseModel

from app import clock, portal
from app.agent import prompt
from app.proposals import transaction

_ENDS = {
    "confirmed": "təsdiqləndi",
    "cancelled": "ləğv edildi",
    "undone": "geri qaytarıldı",
    "superseded": "yeni kartla əvəz olundu",
    "expired": "vaxtı bitdi",
}
_LISTED = 300


class RunStep(BaseModel):
    tool: str  # "model" for an answer of the model
    label: str | None
    arguments: str | None
    outcome: str
    seconds: float
    tokens: int


class Run(BaseModel):
    id: int
    created_at: str
    utterance: str
    heard: str | None
    steps: list[str]
    result: str
    seconds: float
    cost: float
    mode: str
    rating: Literal["good", "bad"] | None
    comment: str | None


class RunDetails(Run):
    model: str
    prompt_version: str
    stop_reason: str | None
    error: str | None
    tokens: int
    details: list[RunStep]


class Log:
    """Writes one run while it happens."""

    def __init__(
        self, conn: sqlite3.Connection, conversation_id: str, utterance: str, model: str
    ) -> None:
        self._conn = conn
        self._started = time.perf_counter()
        self._steps = 0
        self.tokens = 0
        self.cost = 0.0
        self.result = ""
        self.stop_reason = "stopped"  # stays when the browser goes away
        self.error: str | None = None
        with transaction(conn):
            cursor = conn.execute(
                "insert into runs (conversation_id, utterance, prompt_version, model, created_at)"
                " values (?, ?, ?, ?, ?)",
                (
                    conversation_id,
                    utterance,
                    prompt.PROMPT_VERSION,
                    model,
                    clock.now().isoformat(),
                ),
            )
        assert cursor.lastrowid is not None
        self.run_id: int = cursor.lastrowid

    def step(
        self,
        tool: str,
        started: float,
        outcome: str,
        label: str | None = None,
        arguments: str | None = None,
        tokens: int = 0,
    ) -> None:
        self._steps += 1
        kept = {"label": label, "text": outcome, "tokens": tokens}
        with transaction(self._conn):
            self._conn.execute(
                "insert into steps (run_id, n, tool, arguments, outcome, ms)"
                " values (?, ?, ?, ?, ?, ?)",
                (
                    self.run_id,
                    self._steps,
                    tool,
                    arguments,
                    json.dumps(kept, ensure_ascii=False),
                    round((time.perf_counter() - started) * 1000),
                ),
            )

    def finish(self) -> None:
        with transaction(self._conn):
            self._conn.execute(
                "update runs set answer = ?, stop_reason = ?, error = ?, ms = ?, tokens = ?,"
                " cost = ? where id = ?",
                (
                    self.result,
                    self.stop_reason,
                    self.error,
                    round((time.perf_counter() - self._started) * 1000),
                    self.tokens,
                    self.cost,
                    self.run_id,
                ),
            )


def _details(conn: sqlite3.Connection, row: sqlite3.Row) -> RunDetails:
    steps = []
    for step in conn.execute("select * from steps where run_id = ? order by n", (row["id"],)):
        kept: dict[str, Any] = json.loads(step["outcome"])
        steps.append(
            RunStep(
                tool=step["tool"],
                label=kept["label"],
                arguments=step["arguments"],
                outcome=kept["text"],
                seconds=step["ms"] / 1000,
                tokens=kept["tokens"],
            )
        )
    result = row["answer"] or ""
    # What became of the run's cards: the teacher acts after the run has ended.
    ends = conn.execute(
        "select status from proposals where json_extract(payload, '$.run_id') = ? order by id",
        (row["id"],),
    )
    for end in ends:
        if end["status"] in _ENDS:
            result += f" ({_ENDS[end['status']]})"
    return RunDetails(
        id=row["id"],
        created_at=row["created_at"],
        utterance=row["utterance"] or "",
        heard=row["heard"],
        steps=[step.label for step in steps if step.label],
        result=result,
        seconds=(row["ms"] or 0) / 1000,
        cost=row["cost"] or 0.0,
        mode=row["model"].split(":")[0],
        rating=row["rating"],
        comment=row["comment"],
        model=row["model"],
        prompt_version=row["prompt_version"],
        stop_reason=row["stop_reason"],
        error=row["error"],
        tokens=row["tokens"] or 0,
        details=steps,
    )


def runs(conn: sqlite3.Connection, limit: int = _LISTED) -> list[RunDetails]:
    """Newest first."""
    found = conn.execute("select * from runs order by id desc limit ?", (limit,)).fetchall()
    return [_details(conn, row) for row in found]


def run(conn: sqlite3.Connection, run_id: int) -> RunDetails:
    row = conn.execute("select * from runs where id = ?", (run_id,)).fetchone()
    if row is None:
        raise portal.NotFound("Belə bir qeyd tapılmadı.")
    return _details(conn, row)


def rate(
    conn: sqlite3.Connection, run_id: int, rating: str | None, comment: str | None
) -> RunDetails:
    with transaction(conn):
        conn.execute(
            "update runs set rating = ?, comment = ? where id = ?",
            (rating, (comment or "").strip() or None, run_id),
        )
    return run(conn, run_id)


def export(conn: sqlite3.Connection) -> str:
    """Every run with its steps, one JSON object a line, oldest first."""
    return "".join(r.model_dump_json() + "\n" for r in reversed(runs(conn, limit=-1)))
