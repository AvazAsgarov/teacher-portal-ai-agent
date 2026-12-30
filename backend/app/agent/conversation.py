"""What the server remembers of one conversation. The browser holds only its id."""

import json
import sqlite3
import uuid
from dataclasses import dataclass, field
from typing import Any

from app import names, proposals
from app.agent.llm import Message
from app.contracts import AttendanceCard, ScoresCard, SubstitutionCard
from app.db import Student
from app.portal import NotAllowed

KEPT_TURNS = 6
CHOICE_PREFIX = "Seçim: "  # a choice made with the buttons, kept as part of the turn before it
_CARDS: dict[str, type[proposals.Card]] = {
    "attendance": AttendanceCard,
    "substitution": SubstitutionCard,
    "scores": ScoresCard,
}


@dataclass(frozen=True)
class LastCard:
    """The newest card of its kind. "open", "saved", or "closed" for every other end."""

    state: str
    card: proposals.Card


@dataclass
class Conversation:
    id: str
    teacher_id: int
    messages: list[Message] = field(default_factory=list)
    card_ids: dict[str, int] = field(default_factory=dict)  # newest proposal of each kind
    pending: dict[str, Any] | None = None  # the question waiting for a choice
    file_id: str | None = None


def create(conn: sqlite3.Connection, teacher_id: int) -> str:
    conversation_id = uuid.uuid4().hex
    with proposals.transaction(conn):
        conn.execute(
            "insert into conversations (id, teacher_id) values (?, ?)",
            (conversation_id, teacher_id),
        )
    return conversation_id


def load(conn: sqlite3.Connection, teacher_id: int, conversation_id: str) -> Conversation:
    row = conn.execute(
        "select * from conversations where id = ? and teacher_id = ?",
        (conversation_id, teacher_id),
    ).fetchone()
    if row is None:
        raise NotAllowed("Söhbət tapılmadı. Yeni söhbət başlayın.")
    found = Conversation(
        id=row["id"],
        teacher_id=teacher_id,
        messages=json.loads(row["messages"]),
        card_ids=json.loads(row["open_proposals"]),
        pending=json.loads(row["pending_choice"]) if row["pending_choice"] else None,
        file_id=row["file_id"],
    )
    scores = cards(conn, found).get("scores")
    if scores and scores.state == "saved":  # the file has done its work
        found.file_id = None
    return found


def save(conn: sqlite3.Connection, conversation: Conversation) -> None:
    conversation.messages = trim(conversation.messages)
    with proposals.transaction(conn):
        conn.execute(
            "update conversations set messages = ?, open_proposals = ?, pending_choice = ?,"
            " file_id = ? where id = ?",
            (
                json.dumps(conversation.messages, ensure_ascii=False),
                json.dumps(conversation.card_ids),
                json.dumps(conversation.pending, ensure_ascii=False)
                if conversation.pending
                else None,
                conversation.file_id,
                conversation.id,
            ),
        )


def attach(conversation: Conversation, file_id: str) -> None:
    """A new file replaces the old one, and a card made from the old one no longer matters."""
    conversation.file_id = file_id
    conversation.card_ids.pop("scores", None)


def _turn_starts(messages: list[Message]) -> list[int]:
    return [
        i
        for i, message in enumerate(messages)
        if message["role"] == "user" and not message["content"].startswith(CHOICE_PREFIX)
    ]


def trim(messages: list[Message]) -> list[Message]:
    """The last turns, whole: a tool call is never parted from its answer."""
    starts = _turn_starts(messages)
    return messages[starts[-KEPT_TURNS] :] if len(starts) > KEPT_TURNS else messages


def cards(conn: sqlite3.Connection, conversation: Conversation) -> dict[str, LastCard]:
    found = {}
    for kind, proposal_id in conversation.card_ids.items():
        row = conn.execute(
            "select status, card, created_at from proposals where id = ? and teacher_id = ?",
            (proposal_id, conversation.teacher_id),
        ).fetchone()
        if row is None:
            continue
        state = {"open": "open", "confirmed": "saved"}.get(row["status"], "closed")
        if state == "open" and proposals.is_old(row):
            state = "closed"
        found[kind] = LastCard(state, _CARDS[kind].model_validate_json(row["card"]))
    return found


def last_pupils(messages: list[Message], students: list[Student]) -> list[Student]:
    """Pupils of the latest turn that names any. A name shared by two gives both, unless the
    turn also has the full name of one, for example from the teacher's choice."""
    starts = _turn_starts(messages)
    turns = zip(starts, [*starts, len(messages)][1:], strict=True)
    for start, end in reversed(list(turns)):
        said = "\n".join(m["content"] for m in messages[start:end] if m["role"] == "user")
        named = names.mentions(said, students)
        if named:
            text = names.normalize(said)
            full = [s for s in named if names.normalize(f"{s.first_name} {s.last_name}") in text]
            sure = {names.normalize(s.first_name) for s in full}
            return [s for s in named if s in full or names.normalize(s.first_name) not in sure]
    return []
