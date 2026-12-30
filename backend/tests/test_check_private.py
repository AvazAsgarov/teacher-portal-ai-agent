import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_private.py"
WORD = "Zorbiqİl"  # invented; the dotted capital tests Azerbaijani case handling


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "core.autocrlf", "false")
    (tmp_path / "clean.txt").write_text("nothing private here\n", encoding="utf-8")
    git(tmp_path, "add", ".")
    return tmp_path


@pytest.fixture
def words(tmp_path_factory):
    path = tmp_path_factory.mktemp("private") / "words.txt"
    path.write_text(f"# comment\n\n{WORD}\n", encoding="utf-8-sig")
    return path


def check(repo, words_file, env_words=None):
    # Always name a word file, so that a test never reads the developer's real list.
    env = {**os.environ, "PRIVATE_WORDS_FILE": str(words_file)}
    env.pop("PRIVATE_WORDS", None)
    if env_words is not None:
        env["PRIVATE_WORDS"] = env_words
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def plant(repo, text, name="notes.txt", encoding="utf-8"):
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text, encoding=encoding)
    git(repo, "add", ".")


def test_clean_tree_passes(repo, words):
    result = check(repo, words)
    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize(
    "written", ["Zorbiqİl", "zorbiqil", "ZORBİQİL", "ZORBIQIL", "zorbiqıl", "x_zorbiqil_y"]
)
def test_planted_word_fails_without_being_printed(repo, words, written):
    plant(repo, f"first\nhello {written}, bye\n")
    result = check(repo, words)
    assert result.returncode == 1
    assert "notes.txt:2" in result.stdout
    assert "orbi" not in (result.stdout + result.stderr).lower()


def test_part_of_a_longer_word_is_not_a_match(repo, words):
    plant(repo, "zorbiqilova xzorbiqil zorbiqil2\n")
    assert check(repo, words).returncode == 0


def test_words_from_the_environment(repo, tmp_path):
    plant(repo, "a Qwertuz Plim b\n")
    result = check(repo, tmp_path / "missing", env_words="other\nqwertuz plim\n")
    assert result.returncode == 1 and "notes.txt:1" in result.stdout


def test_staged_content_is_checked_not_the_working_copy(repo, words):
    plant(repo, "zorbiqil\n")
    (repo / "notes.txt").write_text("cleaned but not staged\n", encoding="utf-8")
    assert check(repo, words).returncode == 1


def test_untracked_files_are_ignored(repo, words):
    (repo / "scratch.txt").write_text("zorbiqil\n", encoding="utf-8")
    assert check(repo, words).returncode == 0


def test_word_in_a_file_name_is_reported_but_hidden(repo, words):
    plant(repo, "empty\n", name="docs/zorbiqil.txt")
    result = check(repo, words)
    assert result.returncode == 1
    assert "file name" in result.stdout and "orbiq" not in result.stdout


def test_utf16_text_is_read(repo, words):
    plant(repo, "zorbiqil\n", encoding="utf-16")
    assert check(repo, words).returncode == 1


# Keys are assembled here so that this file does not trip the check itself.
@pytest.mark.parametrize(
    "line",
    [
        "token " + "sk-" + "0123456789abcdef" * 2,
        "token " + "sk-or-v1-" + "0123456789abcdef" * 4,
        "token " + "sk_" + "0123456789abcdef" * 3,
        "token " + "ghp_" + "Ab1" * 12,
        "ELEVENLABS_API_KEY=" + "0123456789abcdef" * 2,
        'LLM_BACKUP_KEY = "' + "0123456789abcdef" * 2 + '"',
    ],
)
def test_api_key_fails_even_without_a_word_list(repo, tmp_path, line):
    plant(repo, line + "\n")
    result = check(repo, tmp_path / "missing")
    assert result.returncode == 1 and "notes.txt:1" in result.stdout
    assert "0123456789abcdef" not in result.stdout and "Ab1Ab1" not in result.stdout


def test_missing_list_is_reported(repo, tmp_path):
    result = check(repo, tmp_path / "missing")
    assert result.returncode == 0
    assert "no private word list" in result.stdout


def test_empty_key_settings_pass(repo, words):
    plant(repo, "LLM_API_KEY=\nELEVENLABS_API_KEY=\nkey = os.getenv('LLM_API_KEY', '')\n")
    assert check(repo, words).returncode == 0


def workbook(repo, shared_strings, sheet_name="Sheet1"):
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    with zipfile.ZipFile(repo / "scores.xlsx", "w", zipfile.ZIP_DEFLATED) as book:
        book.writestr("xl/sharedStrings.xml", f'<sst xmlns="{ns}">{shared_strings}</sst>')
        book.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{ns}"><sheets><sheet name="{sheet_name}"/></sheets></workbook>',
        )
    git(repo, "add", ".")


@pytest.mark.parametrize(
    "strings, sheet",
    [
        ("<si><t>Zorbiqil Quux</t></si>", "Sheet1"),
        ("<si><r><t>Zorb</t></r><r><t>iqil</t></r></si>", "Sheet1"),  # split by formatting
        ("<si><t>ok</t></si>", "Zorbiqil"),
    ],
)
def test_word_inside_an_xlsx_file_fails(repo, words, strings, sheet):
    workbook(repo, strings, sheet)
    result = check(repo, words)
    assert result.returncode == 1 and "scores.xlsx" in result.stdout
    assert "orbiq" not in result.stdout.lower()


def test_clean_xlsx_passes(repo, words):
    workbook(repo, "<si><t>Nihad</t></si><si><t>Leyla</t></si>")
    result = check(repo, words)
    assert result.returncode == 0, result.stdout


def test_unreadable_xlsx_fails(repo, words):
    plant(repo, "not a zip", name="broken.xlsx")
    assert check(repo, words).returncode == 1
