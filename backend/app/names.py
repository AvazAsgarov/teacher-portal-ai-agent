"""Pupil name matching. A wrong pupil is the worst error, so nothing here guesses."""

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from rapidfuzz import fuzz

from app.db import Student

_FOLD = str.maketrans("əıöüçşğ", "eioucsg")
# Azerbaijani case endings, already folded.
_ENDINGS = frozenset("in un nin nun i u ni nu yi yu a e ya ye da de dan den la le yla yle".split())
_PUNCTUATION = " .,;:!?\"'()«»“”‘’"
_WORD = re.compile(r"\w+(?:-\w+)*")
_MIN_FIRST_NAME_RATIO = 60  # "tural" against "tunar" is exactly 60
_MIN_FULL_NAME_RATIO = 85  # surnames share endings, so strangers score high
_MAX_SUGGESTIONS = 3


@dataclass(frozen=True)
class Match:
    kind: Literal["exact", "ambiguous", "suggest", "none"]
    students: list[Student]


def normalize(text: str) -> str:
    """Azerbaijani-aware lower case, folded to plain letters, spaces collapsed."""
    text = unicodedata.normalize("NFC", text)
    text = text.replace("İ", "i").replace("I", "ı").lower().replace("i\u0307", "i")
    return " ".join(text.translate(_FOLD).split())


def _full_names(student: Student) -> tuple[str, str]:
    first, last = normalize(student.first_name), normalize(student.last_name)
    return f"{first} {last}", f"{last} {first}"


def _is_inflected(word: str, name: str) -> bool:
    return word.startswith(name) and word[len(name) :] in _ENDINGS


def _reached(said: str, students: list[Student]) -> list[Student]:
    """Pupils named by normalized text: equal names first, case endings only if none."""
    equal = [s for s in students if said == normalize(s.first_name) or said in _full_names(s)]
    return equal or [s for s in students if _is_inflected(said, normalize(s.first_name))]


def _suggestions(said: str, students: list[Student]) -> list[Student]:
    if " " in said:
        limit = _MIN_FULL_NAME_RATIO
        scored = [(max(fuzz.ratio(said, n) for n in _full_names(s)), s) for s in students]
    else:
        limit = _MIN_FIRST_NAME_RATIO
        scored = [(fuzz.ratio(said, normalize(s.first_name)), s) for s in students]
    close = sorted((p for p in scored if p[0] >= limit), key=lambda p: p[0], reverse=True)
    return [student for _, student in close[:_MAX_SUGGESTIONS]]


def match(said: str, students: list[Student]) -> Match:
    said = normalize(said).strip(_PUNCTUATION)
    found = _reached(said, students)
    if found:
        return Match("exact" if len(found) == 1 else "ambiguous", found)
    close = _suggestions(said, students)
    return Match("suggest" if close else "none", close)


def mentions(text: str, students: list[Student]) -> list[Student]:
    """Every pupil whose first name occurs in the sentence, in the order of `students`."""
    found: set[int] = set()
    for word in _WORD.findall(normalize(text)):
        # A hyphenated word is split only when it names nobody as a whole.
        parts = [word] if _reached(word, students) else word.split("-")
        for part in parts:
            found.update(s.id for s in _reached(part, students))
    return [s for s in students if s.id in found]
