from pathlib import Path

import pytest

from app import help as help_module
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


GOOD = """---
id: sample
title: Sample
page: /
target: timetable
example:
asks:
  - One?
---

1. Step.
"""


@pytest.fixture
def help_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(help_module, "HELP_DIR", tmp_path)
    load.cache_clear()
    yield tmp_path
    load.cache_clear()


def test_sample_article_loads(help_dir):
    (help_dir / "sample.md").write_text(GOOD, encoding="utf-8")
    assert load()["sample"].steps == ["Step."]


@pytest.mark.parametrize(
    "text",
    [
        GOOD + "A note that is not a step.\n",
        GOOD + "2.No space.\n",
        GOOD.replace("title: Sample\n", ""),
        GOOD.replace("---\n", ""),
    ],
    ids=["extra-line", "bad-step", "missing-key", "no-front-matter"],
)
def test_malformed_article_is_reported_with_its_file_name(help_dir, text):
    (help_dir / "broken.md").write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="broken.md"):
        load()


def test_empty_help_directory_raises(help_dir):
    with pytest.raises(ValueError, match="no help articles"):
        load()


def test_duplicate_ids_raise(help_dir):
    (help_dir / "first.md").write_text(GOOD, encoding="utf-8")
    (help_dir / "second.md").write_text(GOOD, encoding="utf-8")
    with pytest.raises(ValueError, match="second.md.*duplicate id"):
        load()
