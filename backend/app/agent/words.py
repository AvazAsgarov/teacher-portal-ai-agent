"""Azerbaijani words that decide what a sentence says, as `names.normalize` writes them."""

import re

from app import names
from app.contracts import Status

_STATUSES: tuple[tuple[Status, str], ...] = (
    ("present", r"gecikme(?:yib|di|mis)\w*"),
    ("late", r"gecik(?:ib|di|mis)\w*"),
    ("absent", r"yox(?:du\w*|dir\w*|lar)?|gelme(?:yib|di|mis)\w*|olma(?:yib|di|mis)\w*|qayib\w*"),
    ("excused", r"u[zu]*rlu\w*|xeste\w*|icaze(?!siz)\w*"),
    ("present", r"bur(?:a|da|ada)(?:d[iu]\w*)?|gel(?:ib|di|mis)\w*|dersdedi\w*|yerinde\w*|var"),
)
_GEC_GELIB = re.compile(r"(?<!\w)gec gel(?:ib|di|mis)\w*")
_ORDINALS = "birinci ikinci ucuncu dorduncu besinci altinci yeddinci".split()
_LESSON = re.compile(
    rf"(?<!\w)(?:(\d)\W{{0,2}}c[iu]|({'|'.join(_ORDINALS)}))(?:n?d[ea]n?|y?[ea])?\b"
)
_NOT_A_LESSON = re.compile(r"\W*(?:def|sinif|sinf|ksq|nefer|gun)")


def spoken(text: str) -> str:
    """The sentence in plain letters, with "gec gəlib" (came late) as one word."""
    return _GEC_GELIB.sub("gecikib", names.normalize(text))


def status_of(word: str) -> Status | None:
    return next((s for s, pattern in _STATUSES if re.fullmatch(pattern, word)), None)


def lessons_said(text: str) -> dict[int, Status | None]:
    """Lessons named by number, each with the status that follows it: "2-ci dərsdə yox idi"."""
    said = spoken(text)
    if not re.search(r"(?<!\w)(?:ders|saat)", said):
        return {}
    found: dict[int, Status | None] = {}
    for m in _LESSON.finditer(said):
        if _NOT_A_LESSON.match(said, m.end()):
            continue
        number = int(m[1]) if m[1] else _ORDINALS.index(m[2]) + 1
        after = (status_of(word) for word in re.findall(r"\w+", said[m.end() :]))
        found[number] = next((status for status in after if status), None)
    return found
