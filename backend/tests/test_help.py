from pathlib import Path

import pytest

from app.help import TARGETS, index_text, load

SNAPSHOT = Path(__file__).parent / "snapshots" / "help_index.txt"
IDS = {
    "assistant-abilities",
    "correct-attendance",
    "enter-scores",
    "record-attendance",
    "request-substitute",
}
PAGES = {"/", "/attendance/:class", "/substitutions", "/scores/:class", "/journal"}


def test_targets_match_the_interface():
    assert TARGETS == {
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


def test_loads_the_five_articles_keyed_by_id():
    articles = load()
    assert set(articles) == IDS
    assert all(key == article.id for key, article in articles.items())


@pytest.mark.parametrize("article_id", sorted(IDS))
def test_article_is_complete(article_id):
    article = load()[article_id]
    assert article.title
    assert 3 <= len(article.asks) <= 5
    assert all(article.asks)
    assert 1 <= len(article.steps) <= 5
    assert all(article.steps)
    assert article.page in PAGES
    assert article.target in TARGETS


def test_only_the_article_without_an_action_has_no_example():
    without = {a.id for a in load().values() if a.example is None}
    assert without == {"assistant-abilities"}


def test_index_text_matches_snapshot():
    assert index_text() == SNAPSHOT.read_text(encoding="utf-8")
