"""SQLite connection and schema. Dates are ISO text; JSON columns hold text."""

import sqlite3
from dataclasses import dataclass

from app import config


@dataclass(frozen=True)
class Student:
    id: int
    class_name: str
    first_name: str
    last_name: str


# The request log: `seed.reset` keeps these tables, so they refer to no seeded table.
LOG_TABLES = ("runs", "steps")

# Order matters: a table comes after the tables it refers to.
SCHEMA = {
    "teachers": """
        id integer primary key,
        name text not null,
        address text not null""",  # how the portal addresses the teacher
    "classes": """
        id integer primary key,
        name text not null unique,
        teacher_id integer not null references teachers""",
    "students": """
        id integer primary key,
        class_id integer not null references classes,
        first_name text not null,
        last_name text not null""",
    "lessons": """
        id integer primary key,
        class_id integer not null references classes,
        weekday integer not null check (weekday between 1 and 7),  -- 1 is Monday
        period integer not null,
        unique (class_id, weekday, period)""",
    "attendance": """
        lesson_id integer not null references lessons,
        date text not null,
        student_id integer not null references students,
        status text not null check (status in ('present', 'absent', 'late', 'excused')),
        note text,
        primary key (lesson_id, date, student_id)""",
    "assessments": """
        id integer primary key,
        class_id integer not null references classes,
        title text not null,
        date text not null,
        unique (class_id, title)""",
    "scores": """
        assessment_id integer not null references assessments,
        student_id integer not null references students,
        score real check (score between 0 and 100),  -- null means no score, never 0
        note text,
        primary key (assessment_id, student_id)""",
    "uploaded_files": """
        id text primary key,
        teacher_id integer not null references teachers,
        name text not null,
        data blob not null,
        created_at text not null""",
    "substitutions": """
        id integer primary key,
        lesson_id integer not null references lessons,
        date text not null,
        reason text not null,
        status text not null,
        unique (lesson_id, date)""",
    "proposals": """
        id integer primary key autoincrement,  -- never reused, not even after a reset
        teacher_id integer not null references teachers,
        conversation_id text,
        kind text not null check (kind in ('attendance', 'substitution', 'scores')),
        payload text not null,
        card text not null,
        snapshot text not null,
        status text not null check (status in
            ('open', 'superseded', 'cancelled', 'expired', 'confirmed', 'undone')),
        created_at text not null,
        result text""",
    "journal": """
        id integer primary key,
        teacher_id integer not null references teachers,
        proposal_id integer references proposals,
        run_id integer,
        kind text not null check (kind in ('attendance', 'substitution', 'scores')),
        utterance text,
        before text,
        after text,
        created_at text not null,
        undone_at text""",
    "conversations": """
        id text primary key,
        teacher_id integer not null references teachers,
        messages text not null default '[]',
        open_proposals text not null default '{}',
        pending_choice text,
        file_id text""",
    "runs": """
        id integer primary key,
        conversation_id text,
        heard text,
        utterance text,
        answer text,
        teacher_edits text,
        final_action text,
        error text,
        rating text,
        comment text,
        prompt_version text,
        model text,
        stop_reason text,
        ms integer,
        tokens integer,
        cost real,
        created_at text""",
    "steps": """
        run_id integer not null references runs,
        n integer not null,
        tool text,
        arguments text,
        outcome text,
        ms integer,
        primary key (run_id, n)""",
}


def connect(path: str | None = None) -> sqlite3.Connection:
    # A web request may open the connection on one worker thread and use it on another.
    conn = sqlite3.connect(path or config.DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("pragma foreign_keys = on")
    return conn
