# Architecture

The agent sits inside a small teacher portal built for it: a timetable, attendance, scores, substitutions and a journal. The teacher says or types one sentence, the agent prepares a card, the teacher approves it, and the server saves it.

The scope is one teacher role on one computer. There is no connection to a real portal and no sign-in. All data is invented, and the calendar stands at Tuesday, 2 February 2027 (`FIXED_DATE` in `clock.py`).

## One request

```mermaid
sequenceDiagram
    actor T as Teacher
    participant B as Browser
    participant S as Server
    participant M as Model
    T->>B: speaks, types or attaches a file
    B->>S: sentence
    S->>M: rules, calendar, conversation, tools
    M-->>S: a tool call
    S->>S: finds pupils, checks dates and rights
    S-->>B: steps, then a card or a question
    T->>B: checks, edits, presses the button
    B->>S: approval
    S->>S: checks everything again, saves, writes the journal
    S-->>B: saved
```

1. **Speech** goes to ElevenLabs Scribe v3, with the portal's words and the teacher's class lists as hints. The text comes back into the field: the teacher reads it and sends it. Audio is not stored.
2. **The loop** (`agent/loop.py`) asks the model and runs the tools it calls: at most 6 model calls and 25 seconds. Events reach the browser as they happen, and the last one is always `done`, also after an error.
3. **A question** appears when two pupils fit. The choice continues the stored request without asking the model again.
4. **A card** holds the sentence, the proposed values and what they replace. The teacher can edit it. It stays open for 15 minutes, and a newer card of the same kind replaces it.
5. **Approval** saves everything in one transaction and writes the journal. Attendance can be undone while nobody has changed it since; scores and substitution requests cannot.

## Safety rules

1. **The model has no path to a function that saves.** It has seven tools. Four read (`get_timetable`, `get_attendance`, `get_scores`, `get_help`) and three prepare a card (`propose_attendance`, `propose_substitution`, `propose_scores`). Writing “təsdiqlə” (*approve*) saves nothing, and a model text that claims something was saved is replaced.
2. **The server owns identity.** Every read and every save checks that the class belongs to the teacher.
3. **Code owns facts.** Names, dates, averages and score limits are not left to the model. A name must be in the teacher's sentence. A misspelled one is offered, never accepted silently.
4. **Scores are copied by code.** The model only says which columns hold names and scores, so it cannot change a value. Text inside a file is data, not instructions.
5. **Approval checks again.** A card works once, expires, and is refused if the data behind it has changed.
6. **What is not said is not invented.** A missing reason is an empty required field, and a pupil missing from a file keeps an empty score, never 0.

## Models

One small interface (`agent/llm.py`) with three implementations, chosen by `LLM_MODE`:

| Mode | What answers | Used for |
|---|---|---|
| `live` | DeepSeek V4.1 Flash, or any host with the same API | free speech and text |
| `offline` | rules in `agent/offline.py` | running without keys, and the tests |
| `replay` | answers kept earlier with `LLM_RECORD=1` | repeating a live session |

A second host can be set as a backup. It is asked when the first gives nothing usable.

The fixed part of the prompt comes first, so that the provider can cache it. The calendar comes with the prompt, so the model looks a date up instead of calculating it. On the live model the median reply took 0.9 s, and one model call cost about $0.0001 to $0.0004.

Seven tools and five help articles fit in one prompt, so there is no retrieval, and one short loop needs no agent framework.

## Where things are

| Part | Files in `backend/app/` |
|---|---|
| What a teacher may see | `portal.py` |
| The three actions | `attendance.py`, `substitution.py`, `scores.py` |
| Cards, approval, undo, journal | `proposals.py` |
| Azerbaijani names and case endings | `names.py` |
| Reading Excel files safely | `sheets.py`, `files.py` |
| Speech | `speech.py` |
| Loop, tools, prompt, conversation, log | `agent/` |
| Shapes shared with the browser | `contracts.py`, mirrored in `frontend/src/lib/types.ts` |
| Web API | `routes/` |

The manual forms of the portal use the same proposals and the same rules as the agent. Data is in one SQLite file, `backend/portal.db`; `uv run python -m app.seed` puts the school data back and keeps the log of requests.

The interface is React without a component library. Its look and the reasons for it are in [DESIGN.md](../frontend/DESIGN.md).
