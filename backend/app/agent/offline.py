"""A stand-in for the model: rules instead of a network call, for the demo without any key.

It reads the sentences of the demo in a few phrasings and answers with the same tool calls as a
model. A sentence with a word it does not know gets a polite question, never a card: a wrong
card would be worse than none.
"""

import json
import re
import sqlite3
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

from app import clock, names
from app.agent import tools
from app.agent.llm import Message, Reply, ToolCall
from app.agent.prompt import SHEET, STATE
from app.agent.words import spoken, status_of
from app.db import Student

GREETING = (
    "Salam! Davamiyyəti, əvəzetmə sorğusunu və Excel-dəki balları sizin üçün hazırlaya bilərəm."
    " Məsələn: “Bu gün 7B-də Nihad yoxdur, qalanları buradadır.”"
)
ASK_AGAIN = (
    "Bunu başa düşmədim. Başqa cür yazın, məsələn: “7B-də Nihad yoxdur, Leyla gecikib.” və ya"
    " “Sabah neçə dərsim var?”"
)
CONFIRM = (
    "Mən özüm təsdiqləyə bilmirəm. Kartı yoxlayın və üzərindəki düyməni basın: yalnız onda"
    " yadda saxlanır."
)
ASK_WHO = "Kim yoxdur və ya gecikib? Adları yazın, məsələn: “Nihad yoxdur, Leyla gecikib.”"
ASK_DAY = "Əvəzetmə hansı gün üçün lazımdır? Bütün sorğunu bir cümlədə yazın."
ASK_CLASS = "Bu ballar hansı sinfin hansı qiymətləndirməsi üçündür? Məsələn: “7B, KSQ-2-yə köçür.”"
NO_FILE = "Əvvəlcə balların olduğu Excel faylını əlavə edin."
NO_COLUMNS = (
    "Faylda ad və bal sütunlarını tapa bilmədim. Sütunların başlığını “Ad, soyad” və “Bal” yazın."
)

# All words below are written as names.normalize writes them: "gəlməyib" is "gelmeyib".
_MONTHS = "yanvar fevral mart aprel may iyun iyul avqust sentyabr oktyabr noyabr dekabr".split()
_WEEKDAYS = {  # longer names first
    "bazar ertesi": 0,
    "cersenbe axsami": 1,
    "cume axsami": 3,
    "cersenbe": 2,
    "senbe": 5,
    "cume": 4,
    "bazar": 6,
}
_REASONS = {"telim": "Təlim", "seminar": "Seminar", "hekim": "Həkimə gedirəm", "xeste": "Xəstəlik"}
_ARTICLES = (  # the first that fits
    (r"ne ede bil|komek ede bil", "assistant-abilities"),
    (r"sehv|deyis|duzel", "correct-attendance"),
    (r"davamiyyet|jurnal", "record-attendance"),
    (r"bal|excel|qiymet", "enter-scores"),
    (r"evez", "request-substitute"),
)
_AWAY = re.compile(
    r"\bevez(etme|edici| ed)|\bgele bilm|\bgelmeyece|\btelimde|\bseminarda|\byerime\b"
)
_REST = re.compile(r"qalan\w*|diger\w*|hami\w*")
_THAT = {"o", "onu", "onun"}
_CLASS = r"(?<!\w)(\d{1,2})[\s\-'’]{0,2}([a-g])(?:[\-'’]?(?:d[ea]n?|n[iu]n))?(?!\w)"
_WORD = re.compile(
    rf"(?P<class>{_CLASS})|(?P<lesson>\b\w+ ders\w*)|(?P<word>[^\W_]+)|(?P<end>[.,;])"
)
_LESSONS = {"birinci": 1, "ikinci": 2, "ucuncu": 3, "dorduncu": 4}
# Words that say nothing about a pupil. Any other unknown word stops the reading.
_KNOWN = set(
    "bu gun bugun dunen ve ile de da ki ise bir hem yalniz sadece eslinde sehv dedim oldu"
    " duzelis et edin qeyd salam eee ee beli he icazesi say dersde derse var idi olan".split()
)

Calls = list[tuple[str, dict[str, Any]]]


class Client:
    label = "offline"

    def __init__(self, conn: sqlite3.Connection, teacher_id: int) -> None:
        self._pupils = tools.students(conn, teacher_id)

    async def complete(self, messages: list[Message], tools_: list[dict[str, Any]]) -> Reply:
        return self.answer(messages)

    def answer(self, messages: list[Message]) -> Reply:
        last = messages[-1]
        if last["role"] == "tool":  # what it asks for is fixed, so trying again changes nothing
            return Reply(text=ASK_AGAIN, host="offline")
        state = _system_part(messages, STATE)
        said = tools.with_digits(last["content"])
        found = self._decide(said, json.loads(state or "{}"), _system_part(messages, SHEET))
        if isinstance(found, str):
            return Reply(text=found, host="offline")
        calls = [
            ToolCall(f"offline-{len(messages)}-{i}", name, json.dumps(args, ensure_ascii=False))
            for i, (name, args) in enumerate(found)
        ]
        return Reply(tool_calls=calls, host="offline", finish_reason="tool_calls")

    def _decide(self, said: str, cards: dict[str, Any], sheet: str | None) -> str | Calls:
        line = spoken(said)
        if re.fullmatch(r"(salam|sabahiniz xeyir)\W*", line):
            return GREETING
        if re.match(r"(he |beli )?\W*(tesdiq|yadda saxla|gonder)", line):
            return CONFIRM
        if re.search(r"\bnece (?!ders)(\w+ )?(ed|yaz|kocur|iste)|\bhar(a|da)|\bne ede bil", line):
            fits = (article for pattern, article in _ARTICLES if re.search(pattern, line))
            article = next(fits, None)
            return [("get_help", {"article": article})] if article else ASK_AGAIN
        if re.search(r"\bkocur|\b(excel|fayl)", line):
            return self._from_file(line, sheet)
        if _AWAY.search(line):
            if names.mentions(line, self._pupils):  # two requests in one sentence
                return ASK_AGAIN
            return _substitution(line)
        if re.search(r"\bders\w* (var|saat|goster)|\bnece ders|\bcedvel", line):
            return _timetable(line)
        if re.search(r"\bbal(i|lar\w*|dan)?\b|\d+\W?d[ae]n asagi|\borta bal", line):
            return self._scores(line)
        return self._attendance(line, cards.get("attendance"))

    # Scores

    def _from_file(self, line: str, sheet: str | None) -> str | Calls:
        if sheet is None:
            return NO_FILE
        if (class_name := _class(line)) is None:
            return ASK_CLASS
        title = _title(line) or ""  # without a title that is understood the tool asks
        columns = find_columns(sheet, self._pupils)
        if columns is None:
            return NO_COLUMNS
        return [("propose_scores", {"class_name": class_name, "assessment": title, **columns})]

    def _scores(self, line: str) -> str | Calls:
        if re.search(r"\b(yaz|et|olsun|deyis)\b", line):
            return ASK_AGAIN
        below = re.search(r"\b(\d{1,3})\W?d[ae]n asagi", line)
        said = re.findall(r"\w+", line)
        named = [w for w in said if names.match(w, self._pupils).kind in ("exact", "ambiguous")]
        if len(named) > 1:
            return ASK_AGAIN
        wanted = {
            "class_name": _class(line),
            "assessment": _title(line),
            "below": int(below[1]) if below else None,
            "above": None,
            "pupil": named[0] if named else None,
        }
        return [("get_scores", wanted)]

    # Attendance

    def _attendance(self, line: str, card: dict[str, Any] | None) -> str | Calls:
        today = clock.today()
        days = set(re.findall(r"\b(bu ?gun|dunen|sabah)", line))
        if len(days) > 1 or days == {"sabah"}:
            return ASK_AGAIN
        day = today - timedelta(days=1) if days == {"dunen"} else today
        if re.search(r"\bkim\b", line):
            if class_name := _class(line):
                return [("get_attendance", {"class_name": class_name, "date": day.isoformat()})]
            return ASK_AGAIN
        corrects = card is not None and bool(
            re.match(r"yox\W+(?!deyil)|sehv|duzelis", line) or not re.search(r"\bbu ?gun", line)
        )
        if card and corrects:
            day = date.fromisoformat(card["date"])
        classes = _read(line, self._pupils, card if corrects else None)
        if isinstance(classes, str):
            return classes
        wanted = {"date": day.isoformat(), "corrects_card": corrects, "classes": classes}
        return [("propose_attendance", wanted)]


def _system_part(messages: list[Message], prefix: str) -> str | None:
    for message in messages:
        if message["role"] == "system" and message["content"].startswith(prefix):
            return str(message["content"][len(prefix) :])
    return None


# --- Classes, titles and days ------------------------------------------------------------------


def _class(line: str) -> str | None:
    found = {f"{grade}{letter.upper()}" for grade, letter in re.findall(_CLASS, line)}
    return found.pop() if len(found) == 1 else None


def _title(line: str) -> str | None:
    found = re.search(r"\bksq\W{0,2}(\d)", line)
    return f"KSQ-{found[1]}" if found else None


def _day(line: str) -> date | None:
    """The one coming day that the sentence names."""
    today = clock.today()
    if m := re.search(rf"\b(\d{{1,2}}) ({'|'.join(_MONTHS)})", line):
        try:
            return date(today.year, _MONTHS.index(m[2]) + 1, int(m[1]))
        except ValueError:
            return None
    if re.search(r"\bsabah", line):
        return today + timedelta(days=1)
    if re.search(r"\bbu ?gun\b", line):
        return today
    if m := re.search(rf"\bgelen ({'|'.join(_WEEKDAYS)})", line):
        ahead = (_WEEKDAYS[m[1]] - today.weekday()) % 7
        return today + timedelta(days=ahead if ahead > 1 else ahead + 7)
    return None


def _timetable(line: str) -> Calls:
    first = last = _day(line) or clock.today()
    if re.search(r"\bhefte", line):
        first = clock.today() - timedelta(days=clock.today().weekday())
        first += timedelta(days=7 if "gelen" in line else 0)
        last = first + timedelta(days=4)
    return [("get_timetable", {"first_date": first.isoformat(), "last_date": last.isoformat()})]


def _substitution(line: str) -> str | Calls:
    day = _day(line)
    if day is None:
        return ASK_DAY
    if _class(line) or re.search(r"\d\W?c[iu]\b|\b(birinci|ikinci|ucuncu|dorduncu)\b", line):
        return "Bütün dərsləriniz üçün kart hazırlayım? Artıq dərsləri kartda çıxara bilərsiniz."
    reason = next((said for word, said in _REASONS.items() if re.search(rf"\b{word}", line)), None)
    wanted = {"date": day.isoformat(), "periods": None, "reason": reason, "corrects_card": False}
    return [("propose_substitution", wanted)]


# --- Pupils and their statuses -----------------------------------------------------------------


def _pieces(line: str, pupils: list[Student]) -> Iterator[tuple[str, str]]:
    """What the sentence is made of: ("class", "7B"), ("pupil", "Nihad"), ("status", "late")..."""
    found = [m for m in _WORD.finditer(line)]
    skip = False
    for m, after in zip(found, [*found[1:], None], strict=True):
        word = m[0]
        if skip:
            skip = False
        elif m["class"]:
            yield "class", f"{m[2]}{m[3].upper()}"
        elif m["end"]:
            yield "end", word
        elif m["lesson"] and (lesson := _LESSONS.get(word.split()[0])):
            yield "lesson", str(lesson)
        else:
            full = f"{word} {after[0]}" if after and after["word"] else ""
            if full and names.match(full, pupils).kind == "exact":
                skip = True
                yield "pupil", full
            elif names.match(word, pupils).kind in ("exact", "ambiguous"):
                yield "pupil", word
            elif word in _THAT:
                yield "that", word
            elif _REST.fullmatch(word):
                yield "rest", word
            elif word not in _KNOWN and (status := status_of(word)):
                yield "no" if word == "yox" else "status", status
            elif word not in _KNOWN and not all(w in _KNOWN for w in word.split()):
                yield "unknown", word


def _read(
    line: str, pupils: list[Student], card: dict[str, Any] | None
) -> str | list[dict[str, Any]]:
    """The classes of an attendance card, or what to ask. The status follows the names."""
    entries: dict[tuple[str | None, int | None], dict[str, Any]] = {}
    people: list[tuple[str, str | None]] = []  # named with the class, no status yet
    denied: list[str] = []  # "Nihad yox, ..." after a card that has Nihad
    class_name: str | None = None
    lesson: int | None = None
    rest = everyone = False
    pieces = list(_pieces(re.sub(r"^(yox\W+(?!deyil))", "", line), pupils))

    def entry_of(its_class: str | None) -> dict[str, Any]:
        new = {"class_name": its_class, "periods": [lesson] if lesson else None}
        return entries.setdefault(
            (its_class, lesson), {**new, "others": "unspecified", "exceptions": []}
        )

    def give(status: str) -> None:
        for name, its_class in people:
            # The dictionary form: "Nihadla" is Nihad.
            first = {s.first_name for s in names.match(name, pupils).students}
            shown = first.pop() if len(first) == 1 and " " not in name else name
            entry_of(its_class)["exceptions"].append(
                {"name": shown, "status": status, "note": None}
            )
        people.clear()

    for kind, value in pieces:
        if kind == "unknown":
            return ASK_AGAIN
        if kind == "class":
            class_name = value
        elif kind == "lesson":
            lesson = int(value)
        elif kind in ("pupil", "that"):
            if kind == "pupil" or not people:  # "Səbinənin icazəsi var, onu ...": she again
                people.append((value if kind == "pupil" else "o", class_name))
        elif kind == "rest":
            rest = True
        elif kind == "no" and card and people:
            denied = [name for name, _ in people]
            give("present")
        elif kind in ("status", "no"):
            if people:
                give(value)
            elif rest and value == "present":
                everyone = True
            else:  # a status of nobody, or a second one: not a sentence of the demo
                return ASK_AGAIN
    if people and denied and card:  # "Nihad yox, Nərgiz": not him but her
        held = [p.rsplit(" ", 1)[1] for p in card["pupils"] if _is_on(denied[0], p, pupils)]
        if len(people) == 1 and held:
            give(held[0])
    if people or (not entries and not everyone):
        return ASK_WHO if not people or not entries else ASK_AGAIN
    if everyone:
        if not entries:
            entry_of(class_name)
        for entry in entries.values():
            entry["others"] = "present"
    return list(entries.values())


def _is_on(name: str, line: str, pupils: list[Student]) -> bool:
    """Whether a line of the card, "7B, lesson 1: Nihad Süleymanov absent", is about `name`."""
    shown = line.split(": ")[1].rsplit(" ", 1)[0]
    return shown in {f"{s.first_name} {s.last_name}" for s in names.match(name, pupils).students}


# --- The attached sheet ------------------------------------------------------------------------


def find_columns(sheet: str, pupils: list[Student]) -> dict[str, Any] | None:
    """One column with full names and one called "Bal", or None."""
    cells: dict[str, dict[int, Any]] = {}
    for column, row, raw in re.findall(r'([A-Z]{1,2})(\d+)=("(?:[^"\\]|\\.)*"|\S+)', sheet):
        try:
            cells.setdefault(column, {})[int(row)] = json.loads(raw)
        except ValueError:
            cells.setdefault(column, {})[int(row)] = raw

    def rows_with_pupils(column: str) -> list[int]:
        values = cells[column].items()
        return [r for r, v in values if names.match(str(v), pupils).kind == "exact"]

    def called(words: str) -> str | None:
        found = [c for c, v in cells.items() if re.search(words, names.normalize(str(v.get(1))))]
        return found[0] if len(found) == 1 else None

    name_col = max(cells, key=lambda column: len(rows_with_pupils(column)), default=None)
    score_col = called(r"\bbal")
    if name_col is None or score_col is None or not rows_with_pupils(name_col):
        return None
    return {
        "name_col": name_col,
        "surname_col": None,
        "score_col": score_col,
        "note_col": called(r"qeyd"),
        "first_row": 2,
        "last_row": max(cells[name_col]),
    }
