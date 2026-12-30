"""Help articles for the "how do I / where is it" guide.

Each article is a Markdown file in backend/help with a small front matter block
("key: value" lines and "  - item" lists) followed by numbered steps.
"""

from dataclasses import dataclass
from functools import cache
from pathlib import Path

HELP_DIR = Path(__file__).resolve().parent.parent / "help"

# Elements the interface can highlight.
TARGETS: frozenset[str] = frozenset(
    {
        "timetable",
        "attendance-status",
        "attendance-save",
        "substitution-new",
        "substitution-send",
        "scores-import",
        "scores-save",
        "journal-undo",
        "assistant-open",
    }
)


@dataclass(frozen=True)
class Article:
    id: str
    title: str
    asks: list[str]
    steps: list[str]
    page: str
    target: str
    example: str | None


def _parse(text: str) -> Article:
    _, header, body = text.split("---\n", 2)
    meta: dict[str, str] = {}
    asks: list[str] = []
    for line in header.splitlines():
        if line.startswith("  - "):
            asks.append(line[4:].strip())
        else:
            key, _, value = line.partition(":")
            meta[key] = value.strip()
    steps = []
    for line in body.splitlines():
        number, dot, step = line.partition(". ")
        if dot and number.isdigit():
            steps.append(step.strip())
    return Article(
        id=meta["id"],
        title=meta["title"],
        asks=asks,
        steps=steps,
        page=meta["page"],
        target=meta["target"],
        example=meta["example"] or None,
    )


@cache
def load() -> dict[str, Article]:
    """All articles keyed by id, in file name order."""
    articles = (
        _parse(path.read_text(encoding="utf-8-sig"))
        for path in sorted(HELP_DIR.glob("*.md"))
    )
    return {article.id: article for article in articles}


def index_text() -> str:
    """One line per article for the fixed part of the model prompt."""
    return "".join(
        f"- {a.id}: {a.title} ({'; '.join(a.asks)})\n" for a in load().values()
    )
