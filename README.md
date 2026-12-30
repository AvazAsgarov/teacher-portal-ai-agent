<h1><img src="docs/images/banner.webp" width="100%" alt="Teacher Portal AI Agent. One sentence. One approval."></h1>

[![Tests](https://github.com/AvazAsgarov/teacher-portal-ai-agent/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/AvazAsgarov/teacher-portal-ai-agent/actions/workflows/test.yml)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-2742b8)](backend/pyproject.toml)
[![React 19](https://img.shields.io/badge/React-19-2742b8)](frontend/package.json)
[![Licence: MIT](https://img.shields.io/badge/Licence-MIT-2742b8)](LICENSE)

**An AI agent that turns one spoken or typed Azerbaijani sentence into finished work on the school platform, ready for the teacher to approve.**

A working prototype, built as a proposal for the teacher platform of the Rəqəmsal Biliklər Liseyi (Digital Skills Lyceum) in Baku.

[<img src="docs/images/film.webp" width="100%" alt="A teacher speaks one sentence, the agent fills in the attendance of four lessons, and the teacher approves it.">](https://github.com/AvazAsgarov/teacher-portal-ai-agent/releases/download/v1.0.0/teacher-portal-ai-agent.mp4)

<p align="center"><a href="https://github.com/AvazAsgarov/teacher-portal-ai-agent/releases/download/v1.0.0/teacher-portal-ai-agent.mp4"><b>Watch the film</b></a> (1:55, in Azerbaijani, with sound)</p>

## What it does

### Attendance for a whole day

> “Bu gün 7B-də Nihad və Leyla, 7A-da Aysu yoxdur, qalanları buradadır.”<br>
> *Today Nihad and Leyla are absent in 7B and Aysu in 7A, everyone else is here.*

Four lessons, two classes, one card. The class has two pupils called Aysu, so the agent asks which one.

<img src="docs/images/attendance.webp" width="100%" alt="The agent has asked which Aysu is meant. Below, one card lists the absent pupils of both classes, with a button that saves four lessons.">

### And the rest of the day

<table>
<tr>
<td width="50%" valign="top">
<img src="docs/images/correction.webp" alt="A new card in which Leyla is late to the first lesson and present in the second.">
<b>Correct it by talking</b><br>
“Yox, Leyla yalnız gecikib.”<br>
<i>No, Leyla was only late.</i>
</td>
<td width="50%" valign="top">
<img src="docs/images/saved.webp" alt="The same card after approval, with a green line that says four lessons are saved, and an undo button.">
<b>Approve once, undo if needed</b><br>
“4 dərsi yadda saxla”<br>
<i>Save 4 lessons</i>
</td>
</tr>
<tr>
<td valign="top">
<img src="docs/images/substitution.webp" alt="A card with four lessons of one day and the reason, Training.">
<b>Ask for a substitute</b><br>
“Gələn çərşənbə axşamı təlimdəyəm, bütün dərslərim üçün əvəzetmə sorğusu hazırla.”<br>
<i>I am at a training next Tuesday, prepare substitution requests for all my lessons.</i>
</td>
<td valign="top">
<img src="docs/images/scores.webp" alt="A card with scores from an Excel file. Three rows wait for a decision: a misspelled name, a score of 105 and an unknown pupil.">
<b>Move scores from Excel</b><br>
“Bu balları 7B-nin KSQ-2 qiymətləndirməsinə köçür.”<br>
<i>Copy these scores to the KSQ-2 assessment of 7B.</i>
</td>
</tr>
<tr>
<td valign="top">
<img src="docs/images/guide.webp" alt="Four numbered steps with two buttons: show me, and prepare it for me.">
<b>Learn the portal</b><br>
“Davamiyyəti necə qeyd edim?”<br>
<i>How do I record attendance?</i>
</td>
<td valign="top">
<img src="docs/images/answer.webp" alt="A short table of three pupils with a score under 60, and a refusal to show another teacher's class.">
<b>Ask about your own classes only</b><br>
“7B-də KSQ-1 üzrə kimlərin balı 60-dan aşağıdır?”<br>
<i>Who scored under 60 in KSQ-1 in 7B?</i>
</td>
</tr>
</table>

## The agent prepares, the teacher approves

- **The model cannot save.** Its tools only read or prepare a card. Saving needs a button press.
- **It never guesses a pupil.** If a name fits two, it asks. If it fits none, it says so.
- **Code checks the facts.** Names, dates, rights and scores are checked by the server, before the card and again on approval.
- **A file is data.** An instruction hidden in an Excel cell is shown, not followed.
- **Every change is recorded.** The journal keeps the sentence, the values before and after, and the time.

## How it works

```mermaid
flowchart LR
    T(["Teacher"]) -- "text or Excel" --> A["Agent"]
    T -- "voice" --> E["ElevenLabs<br/>Scribe v3"] -- "text to check" --> T
    A <-- "sentence / tool call" --> M["DeepSeek<br/>V4.1 Flash"]
    A -- "reads" --> D[("School data<br/>and journal")]
    A -- "prepares" --> C["Card"]
    C -- "teacher presses<br/>the button" --> S["Server<br/>checks again"]
    S -- "saves" --> D
```

On the live model the median reply took 0.9 s, and one model call cost about $0.0001 to $0.0004.
More in [Architecture](docs/ARCHITECTURE.md).

## Quick start

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and [Node.js](https://nodejs.org/) 22 or newer.

```sh
git clone https://github.com/AvazAsgarov/teacher-portal-ai-agent.git
cd teacher-portal-ai-agent/frontend
npm ci
npm run build
cd ../backend
uv sync
uv run python -m app.seed
uv run python -m app.main
```

Open <http://127.0.0.1:8000>.

**Without keys** the agent follows built-in rules: it understands the sentences above and close variants. The microphone offers example sentences instead of listening. For scores, attach [`scores-mixed.xlsx`](backend/sample_files/scores-mixed.xlsx).

**With keys** it understands free speech and text. Copy `.env.example` to `.env`, fill in `LLM_API_KEY` (DeepSeek) and `ELEVENLABS_API_KEY`, and start it again.

**With Docker**, from the root of the repository:

```sh
docker build -t teacher-portal-ai-agent .
docker run --rm -p 127.0.0.1:8000:8000 teacher-portal-ai-agent
```

Add `--env-file .env` before the image name to use your keys.

> [!NOTE]
> All pupils, scores and records are invented, and the calendar stands at Tuesday, 2 February 2027. There is no sign-in, so keep it on your own computer.

## Tests

```sh
cd backend
uv run pytest
```

The backend tests never call a paid service. Checks for the interface are in [Contributing](CONTRIBUTING.md).

## Project layout

```text
backend/app/          portal rules, cards, journal and web API
backend/app/agent/    the agent: loop, tools, prompt, models
backend/help/         articles of the how-to guide
backend/sample_files/ Excel files to try
frontend/src/         the interface
docs/                 architecture and images
```

## Documents

[Architecture](docs/ARCHITECTURE.md) · [Design](frontend/DESIGN.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md) · [Code of conduct](CODE_OF_CONDUCT.md)

Released under the [MIT licence](LICENSE).
