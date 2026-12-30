"""Fail if a tracked or staged text or .xlsx file holds a private word or an API key.

Private words (one word or phrase per line, `#` starts a comment) come from the file named by
PRIVATE_WORDS_FILE (by default `teacher-portal-private/words.txt` beside the clone) and from the
PRIVATE_WORDS variable. The list is never stored in the repository, and a finding is reported
without the word itself.
"""

import io
import os
import re
import subprocess
import sys
import unicodedata
import zipfile
from pathlib import Path
from xml.etree import ElementTree

KEY_PATTERNS = [
    re.compile(pattern)
    for pattern in (
        r"(?<![A-Za-z0-9])sk[-_][A-Za-z0-9_-]{20,}",  # DeepSeek, OpenRouter, ElevenLabs
        r"(?<![A-Za-z0-9])(?:ghp_|github_pat_)[A-Za-z0-9_]{20,}",
        r"(?<![A-Za-z0-9])AIza[A-Za-z0-9_-]{35}",
        r"(?<![A-Za-z0-9])AKIA[A-Z0-9]{16}",
        # A long value given to a key setting, whatever its shape.
        r"(?:API|BACKUP)_KEY[\"']?\s*[=:]\s*[\"']?[A-Za-z0-9_-]{20,}",
    )
]

# All four Azerbaijani i letters count as one, so that İlkin, ilkin and ILKIN all match.
_SAME_I = str.maketrans({"İ": "i", "I": "i", "ı": "i"})


def normalize(text: str) -> str:
    return unicodedata.normalize("NFC", text).translate(_SAME_I).lower()


def default_words_file() -> Path:
    """Beside the main clone, also when this runs in one of its linked worktrees."""
    shared = git("rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip()
    return Path(shared).parent.parent / "teacher-portal-private" / "words.txt"


def private_words() -> list[str]:
    lines = os.environ.get("PRIVATE_WORDS", "").splitlines()
    named = os.environ.get("PRIVATE_WORDS_FILE")
    path = Path(named) if named else default_words_file()
    if path.is_file():
        lines += path.read_text(encoding="utf-8-sig").splitlines()
    return [word for line in lines if (word := line.strip()) and not word.startswith("#")]


def word_pattern(words: list[str]) -> re.Pattern[str] | None:
    if not words:
        return None
    parts = (r"\s+".join(map(re.escape, normalize(word).split())) for word in words)
    # Whole words only; an underscore separates words.
    return re.compile(rf"(?<![^\W_])(?:{'|'.join(parts)})(?![^\W_])")


def git(*args: str, data: bytes | None = None) -> bytes:
    return subprocess.run(["git", *args], input=data, check=True, capture_output=True).stdout


def indexed_files() -> list[tuple[str, bytes]]:
    """Path and staged content of every file in the index: what a commit would hold."""
    top = git("rev-parse", "--show-toplevel").decode().strip()
    entries = []
    for entry in git("-C", top, "ls-files", "--stage", "-z").split(b"\0"):
        if entry:
            info, name = entry.split(b"\t", 1)
            mode, blob, _stage = info.split()
            if mode != b"160000":  # a submodule has no content here
                entries.append((name.decode("utf-8", "replace"), blob))
    output = git("-C", top, "cat-file", "--batch", data=b"".join(b + b"\n" for _, b in entries))
    files, start = [], 0
    for path, _blob in entries:
        header_end = output.index(b"\n", start)
        size = int(output[start:header_end].split()[2])
        files.append((path, output[header_end + 1 : header_end + 1 + size]))
        start = header_end + 1 + size + 1
    return files


def as_text(content: bytes) -> str | None:
    """The text of a file, or None if it is binary."""
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return content.decode("utf-16", "replace")
    if b"\0" in content:
        return None
    return content.decode("utf-8-sig", "replace")


def xml_text(data: bytes) -> str:
    """Every text and attribute value of an XML part, one per line."""
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError:
        return as_text(data) or ""
    lines: list[str] = []
    for element in root.iter():
        # A cell or comment may be split into differently formatted runs: join them.
        if element.tag.rsplit("}", 1)[-1] in ("si", "is", "text"):
            lines.append("".join(t.text or "" for t in element.iter() if t.tag.endswith("}t")))
        lines.append(element.text or "")
        lines.extend(element.attrib.values())
    return "\n".join(lines)


def xlsx_parts(content: bytes) -> list[tuple[str, str]]:
    with zipfile.ZipFile(io.BytesIO(content)) as book:
        return [(name, xml_text(book.read(name))) for name in book.namelist()]


def texts(path: str, content: bytes) -> list[tuple[str, str]]:
    """The texts inside a file, each with the name of its part ("" for a plain file)."""
    if path.lower().endswith(".xlsx"):
        return xlsx_parts(content)
    return [("", as_text(content) or "")]


def findings(files: list[tuple[str, bytes]], words: re.Pattern[str] | None) -> list[str]:
    found = []
    for path, content in files:
        shown = path
        if words and words.search(normalize(path)):
            shown = words.sub("***", normalize(path))
            found.append(f"{shown}: private word in the file name")
        try:
            parts = texts(path, content)
        except Exception:  # a damaged or encrypted workbook cannot be checked, so it fails
            found.append(f"{shown}: cannot be read")
            continue
        for part, text in parts:
            for number, line in enumerate(text.split("\n"), start=1):
                # Inside a workbook a line number means nothing: name the part instead.
                where = f"{shown} ({part})" if part else f"{shown}:{number}"
                if words and words.search(normalize(line)):
                    found.append(f"{where}: private word")
                if any(pattern.search(line) for pattern in KEY_PATTERNS):
                    found.append(f"{where}: looks like an API key")
    return found


def main() -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    words = word_pattern(private_words())
    if words is None:
        print("check_private: no private word list found; only API keys were checked.")
    found = findings(indexed_files(), words)
    for line in found:
        print(line)
    if found:
        print(f"check_private: {len(found)} problem(s). Remove them before committing.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
