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
_NAME_SEPARATORS = str.maketrans("-", " ", "'’‘ʼ")  # hyphen is a space, apostrophes go
_PUNCTUATION = ' .,;:!?"()«»“”'
_PHRASE_BREAK = re.compile(r"[.,;:!?\"()«»“”\n]+")  # a name does not run across these
_WORD = re.compile(r"\w+")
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


def _key(text: str) -> str:
    """The form in which names and speech are compared."""
    return " ".join(normalize(text).translate(_NAME_SEPARATORS).split())


def _full_names(student: Student) -> tuple[str, str]:
    first, last = _key(student.first_name), _key(student.last_name)
    return f"{first} {last}", f"{last} {first}"


def _is_form_of(said: str, name: str) -> bool:
    """Whether `said` is the name itself or the name with a case ending."""
    return said == name or (said.startswith(name) and said[len(name) :] in _ENDINGS)


def _by_full_name(said: str, students: list[Student]) -> list[Student]:
    return [s for s in students if any(_is_form_of(said, n) for n in _full_names(s))]


def _by_first_name(said: str, students: list[Student]) -> list[Student]:
    # Equal and inflected together: "Samirə" is also the dative of Samir.
    return [s for s in students if _is_form_of(said, _key(s.first_name))]


def _by_name_part(said: str, students: list[Student]) -> list[Student]:
    """Pupils with a two-part first name of which `said` is one part: people shorten them."""
    return [
        s
        for s in students
        if len(parts := _key(s.first_name).split()) > 1 and any(_is_form_of(said, p) for p in parts)
    ]


def _suggestions(said: str, students: list[Student]) -> list[Student]:
    if " " in said:
        limit = _MIN_FULL_NAME_RATIO
        scored = [(max(fuzz.ratio(said, n) for n in _full_names(s)), s) for s in students]
    else:
        limit = _MIN_FIRST_NAME_RATIO
        scored = [(fuzz.ratio(said, _key(s.first_name)), s) for s in students]
    close = sorted((p for p in scored if p[0] >= limit), key=lambda p: p[0], reverse=True)
    return [student for _, student in close[:_MAX_SUGGESTIONS]]


def match(said: str, students: list[Student]) -> Match:
    said = _key(said.strip(_PUNCTUATION)).strip(_PUNCTUATION)
    if len(said) < 2:
        return Match("none", [])
    if full := _by_full_name(said, students):
        return Match("exact" if len(full) == 1 else "ambiguous", full)
    named = _by_first_name(said, students)
    shortened = _by_name_part(said, students)
    found = [s for s in students if s in named or s in shortened]
    if len(found) > 1:
        return Match("ambiguous", found)
    if found:
        # Part of a name alone is never enough to be sure.
        return Match("exact" if named else "suggest", found)
    close = _suggestions(said, students)
    return Match("suggest" if close else "none", close)


def mentions(text: str, students: list[Student]) -> list[Student]:
    """Every pupil named in the sentence, in the order of `students`.

    A full name gives only its pupil. All other words, alone and in runs, are first names.
    """
    longest = max((len(_full_names(s)[0].split()) for s in students), default=0)
    found: set[int] = set()
    for phrase in _PHRASE_BREAK.split(text):
        words = _WORD.findall(_key(phrase))
        runs = [
            (range(i, j), " ".join(words[i:j]))
            for i in range(len(words))
            for j in range(i + 1, min(i + longest, len(words)) + 1)
        ]
        used: set[int] = set()
        for span, run in runs:
            if full := _by_full_name(run, students):
                found.update(s.id for s in full)
                used.update(span)
        for span, run in runs:
            if used.isdisjoint(span):
                named = _by_first_name(run, students) + _by_name_part(run, students)
                found.update(s.id for s in named)
    return [s for s in students if s.id in found]
