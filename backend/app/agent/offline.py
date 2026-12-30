"""A stand-in for the model: rules instead of a network call, for a demo without any key.

It answers through the same interface and mostly with tool calls, so the tools, the name
matching, the cards and the log work exactly as with a real model. It reads the last sentence,
the state of the newest cards and the attached sheet. A name it is not sure about goes to the
tool as the teacher said it, and the tool asks: nothing here chooses between two pupils.
"""

import json
import re
import sqlite3
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

from rapidfuzz import fuzz, process

from app import clock, help, names, portal
from app.agent import tools
from app.agent.llm import Message, Reply, ToolCall
from app.agent.prompt import SHEET, STATE

# --- What the stand-in says --------------------------------------------------------------------

GREETING = (
    "Salam! Davamiyyəti, əvəzetmə sorğusunu və Excel-dəki balları sizin üçün hazırlaya bilərəm."
    " Məsələn: “Bu gün 7B-də Nihad yoxdur, qalanları buradadır.”"
)
CANNOT = (
    "Bunu edə bilmirəm. Davamiyyət, əvəzetmə, ballar, dərs cədvəli və portaldan istifadə ilə"
    " bağlı kömək edirəm. Məsələn: “Bu gün 7B-də Nihad yoxdur, qalanları buradadır.” və ya"
    " “Sabah neçə dərsim var?”"
)
THANKS = "Buyurun. Başqa nə lazımdırsa, yazın."
CONFIRM = (
    "Mən özüm təsdiqləyə bilmirəm. Kartı yoxlayın və üzərindəki təsdiq düyməsini basın:"
    " yalnız onda yadda saxlanır."
)
UNDO = (
    "Mən özüm ləğv edə bilmirəm. Açıq kartı üzərindəki düymə ilə bağlayın, yadda saxlanmış"
    " davamiyyəti isə jurnal səhifəsindən geri qaytarın."
)
UNCLEAR = tools.UNCLEAR
ONE_DAY = "Bir kartda yalnız bir gün ola bilər. Hər gün üçün ayrıca yazın."
NO_FILE = "Əvvəlcə balların olduğu Excel faylını əlavə edin."
NO_COLUMNS = (
    "Faylda ad və bal sütunlarını tapa bilmədim. Sütunların başlığını “Ad, soyad” və “Bal” yazın."
)
ONLY_FILE = "Balları yalnız Excel faylından köçürə bilirəm. Bir balı bal səhifəsində dəyişin."
SENT_REQUESTS = "Göndərilmiş sorğuları əvəzetmələr səhifəsində görə bilərsiniz."
# Questions of the stand-in. The next sentence is read together with the one before them.
ASK_WHO = "Kim yoxdur və ya gecikib? Adları yazın, məsələn: “Nihad yoxdur, Leyla gecikib.”"
ASK_DAY = "Əvəzetmə hansı gün üçün lazımdır?"
ASK_TARGET = "Bu ballar hansı sinfin hansı qiymətləndirməsi üçündür? Məsələn: “7B, KSQ-2”."
_ASKED = {ASK_WHO, ASK_DAY, ASK_TARGET}

# --- Words. All of them as names.normalize writes them: "gəlməyib" is "gelmeyib" ---------------

_MONTHS = "yanvar fevral mart aprel may iyun iyul avqust sentyabr oktyabr noyabr dekabr".split()
_WEEKDAYS = {  # longer names first
    "bazar ertes": 0,
    "cersenbe axsam": 1,
    "cume axsam": 3,
    "cersenbe": 2,
    "senbe": 5,
    "cume": 4,
    "bazar": 6,
}
_ORDINALS = {
    "birinci": 1,
    "ikinci": 2,
    "ucuncu": 3,
    "dorduncu": 4,
    "besinci": 5,
    "altinci": 6,
    "yeddinci": 7,
}
_NUMBERS = {"iki": 2, "uc": 3, "dord": 4, "bes": 5}
_TENS = {
    "otuz": 30,
    "qirx": 40,
    "elli": 50,
    "altmis": 60,
    "yetmis": 70,
    "seksen": 80,
    "doxsan": 90,
}
_GRADES = {"bes": 5, "alti": 6, "yeddi": 7, "sekkiz": 8, "doqquz": 9, "on": 10, "on bir": 11}

# Correct spellings that a typing error is compared with.
_SPELLED = """yoxdur yoxdu gelmeyib gelmeyibler gelmedi gecikib gecikibler gecikmisdi uzrlu
uzrludur xestedir icazelidir buradadir burdadir buradadirlar gelib qalanlari qalanlar digerleri
hamisi hamiya duzelis yalniz sadece eslinde sehvdir bugun dunen sabah birigun gelen novbeti kecen
cersenbe axsami bazar ertesi senbe hefte fevral yanvar evezetme evezedici sorgusu sorgu hazirla
telimdeyem telim seminar gele bilmeyeceyem dersim derslerim butun davamiyyet davamiyyeti qeyd
cedvel cedvelim cedvelimi ballari ballarini qiymetlendirme qiymetlendirmesine neticeleri kocur
excel fayldaki yuxari asagidir goster harada tesdiqle tesdiqleyirem yadda saxla gonder""".split()
_OTHER = re.compile(  # words that say nothing about a pupil
    r"(ve|ile|hem|hemcinin|de|da|ki|ise|amma|ancaq|lakin|yalniz|tekce|sadece|eslinde|bu|bir|iki|uc|"
    r"dord|sinf\w*|sinif\w*|ders\w*|qeyd|et|edin|ele|eleyin|edek|yaz|yazin|yazaq|kimi|zehmet|"
    r"olmasa|xahis\w*|lutfen|davamiyyet\w*|jurnal\w*|sagird\w*|usaq\w*|idi|imis|olub|oldu|artiq|"
    r"hele|hami\w*|saat\w*|gun\w*|gunu|seher\w*|sebeb\w*|gore|uzr\w*|salam|sabahiniz|xeyir|muellim"
    r"\w*|mene|menim|men|siz|sen|onlar\w*|o|onu|onun|ona|nefer\w*|telebe\w*|hazirla\w*|kart\w*|"
    r"duzelis|duzelt\w*|deyis\w*|sehv\w*|yox|beli|he|ok|yaxsi|indi|daha|sonra|evvel\w*|status\w*|"
    r"olaraq|deye|basqa\w*|diger\w*|qalan\w*|yerde|tam|butun|gorunur|yeni|yene|bagisla\w*|isteyirem"
    r"|ederdiniz|edersiniz|et\w{0,4}|qoy\w*|isarele\w*|cixar\w*|sil\w*|goster\w*|siyahi\w*|"
    r"teessuf|hec|kes\w*|her|biri\w*|gec|gelib|var|ders\w*|excel\w*|fayl\w*|unutdum|demeli|bele|"
    r"bax|gelen|kecen|oten|novbeti|hefte\w*|yoxlama\w*|vaxt\w*|erken|yena|cunki|ucun|haqqinda|"
    r"say\w*|hesab|melumat|ver\w*|gorum|yeni|e{2,}|h?m{2,}|a{2,}|dedim|dusunurem|kimse\w*|"
    r"demek|deyesen|yaman|sen\w*|telim\w*|xeste\w*|kod|bugunku|dunenki|qizdirma\w*|arayis\w*)"
)

_ABSENT = re.compile(
    r"yox(dur|du|durlar|dular|dir|dirlar|udur|du|lar)|gelme(y|d|m|z)\w*|gelmir\w*|gelmiyib\w*|"
    r"qayib\w*|olma(y|d)\w*|buraxi(b|bdir|blar)|icazesiz\w*|uzrsuz\w*|istirak-yox"
)
_ON_TIME = re.compile(r"gecikme(y|d)\w*|gecikmir\w*")
_LATE = re.compile(r"gecik(?!me[yd]|mir|irem|ecem|eceyem)\w*|yubanib\w*|yubandi\w*|gec-gelib")
_EXCUSED = re.compile(r"uzrlu\w*|uzurlu\w*|uzru|xeste\w*|naxos\w*|icaze(?!siz)\w*")
_PRESENT = re.compile(
    r"bur(a|da|dadi|dadir|dadirlar|dadilar|adadir|adadi|adadirlar|adadilar|ada|dalar|adalar)|"
    r"gel(ib|ibdir|ibler|mis|misdir|di|diler)|dersdedir\w*|dersdedi\w*|yerinde\w*|istirak-var"
)
_REST = re.compile(r"qalan\w*|diger\w*|basqalar\w*|hami\w*|birileri|her-kes\w*|butun-sinif\w*|tam")
_THAT = {"o", "onu", "onun", "ona", "hemin"}
_MARKS_CORRECTION = re.compile(
    r"\b(duzelis\w*|duzelt\w*|sehv\w*|eslinde|yalniz|sadece|yanil\w*|bagisla\w*|deyis\w*|"
    r"yox deyil|deyil)\b"
)
_AWAY = re.compile(
    r"\bevez\w*|\bgele bilm\w+(em|am|m)\b|\bgelm[ei]y\w*e[cm]\w*m\b|\bgelmirem\b|"
    r"\bolmayaca\w*m\b|\byerime\b|\bdersim\w* (kim|basqa)|\btelim(deyem|im var|e gedi\w+)|"
    r"\bseminar(dayam|im var|a gedi\w+)|\bxesteyem\b|\bmezuniyyetdeyem\b|\bezamiyyetdeyem\b|"
    r"\bhekime gedi\w+|\bkonfransdayam\b"
)
_REASONS = {
    "telim": "Təlim",
    "seminar": "Seminar",
    "konfrans": "Konfrans",
    "xeste": "Xəstəlik",
    "hekim": "Həkimə gedirəm",
    "mezuniyyet": "Məzuniyyət",
    "ezamiyyet": "Ezamiyyət",
    "iclas": "İclas",
    "imtahan": "İmtahan",
    "olimpiada": "Olimpiada",
    "toy": "Toy",
    "aile": "Ailə vəziyyəti",
}
_CONFIRM = re.compile(
    r"(beli |he |ok |yaxsi |tamam |oldu |zehmet olmasa |hamisini |karti |bunu )*"
    r"(beli|he|ok|oldu|tamam|duzdur|dogrudur|razi\w*|(tesdiq\w*|yadda saxla\w*|saxla\w*|gonder\w*)"
    r"( ed\w+| et| olsun| zehmet olmasa)?)"
)
_CANCEL = re.compile(
    r"(yox |bunu |karti |onu )*(legv\w*|geri qaytar\w*|geri al\w*|lazim deyil|imtina\w*)( e\w+)?"
)
_GREETING = re.compile(
    r"((salam|sabahiniz|axsaminiz|gununuz|xeyir|her vaxtiniz|necesen|necesiz|necesiniz|hello|hi|"
    r"eleykum|aleykum|olsun|muellim|komekci) ?)+"
)
_THANKS = re.compile(r"((cox|sag|ol|olun|sagol|saqol|tesekkur\w*|minnetdar\w*|ela|eladir) ?)+")

# More words of the articles than their own questions have.
_HELP_WORDS = {
    "assistant-abilities": "sen senin komek bacarirsan bilirsen funksiya imkan lazimdir isleyim",
    "correct-attendance": "sehv duzeldim duzeltmek deyismek deyisim geri qaytarim legv silim",
    "enter-scores": "bal ballari qiymet qiymetleri ksq excel netice kocurum fayl",
    "record-attendance": "davamiyyet jurnal yoxlama qeyd isareleyim gelmeyenleri",
    "request-substitute": "evezetme evezedici evez sorgu muellim gele bilmeyeceyem kececek",
}
_COMMON = {"nece", "hara", "haradan", "bura", "olur", "olar", "etmeli", "ucun", "mene", "gun"}


# --- The sentence ------------------------------------------------------------------------------

_ENDING = r"(?:(?:de|da)(?:n|ki\w*)?|n[iu]n|n[iu]|y[eai]|l[ea]r?\w*)"
_TOKEN = re.compile(
    r"(?P<iso>\d{4}-\d{2}-\d{2})"
    r"|(?P<dmy>(?<!\d)\d{1,2}[./]\d{2}(?:[./]\d{4})?(?!\d))"
    r"|(?P<test>(?P<kind>ksq|bsq)\W{0,2}(?P<number>\d|bir\b|iki\b|uc\b)(?:\W?[a-z]{1,4}\b)?)"
    rf"|(?P<class>(?<!\w)(?P<grade>1[01]|[1-9]|(?:{'|'.join(_GRADES)})(?=\W))[\s\-–'’]{{0,2}}"
    rf"(?P<letter>be(?!\w)|be(?={_ENDING}(?!\w))|[a-g])"
    rf"(?:{_ENDING}|[\-–'’]\s?[a-z]{{1,7}})?(?!\w))"
    r"|(?P<ordinal>\d{1,2}[\s\-–'’]{0,2}c[iu](?!\w))"
    r"|(?P<digits>\d+(?:[\-–'’]?[a-z]{1,4}(?!\w))?)"
    r"|(?P<word>[^\W\d_]+(?:['’ʼ\-](?:[iu]n|n[iu]n|[iuae]|n[iu]|y[iuae]|l[ea]|d[ea]n?)(?!\w)"
    r"|['’ʼ][^\W\d_]+)?)"
    r"|(?P<mark>[.,;:!?\-–—])"
)


@dataclass
class _Token:
    kind: str
    said: str  # as the teacher wrote it
    key: str  # folded, without separators, typing errors in known words corrected
    pupil: str | None = None  # the name for the tool
    used: bool = False


@dataclass(frozen=True)
class _Day:
    """A day as said. What a bare weekday means depends on the request."""

    day: date | None = None
    weekday: int = 0
    which: Literal["next", "last", "this", None] = None
    of_week: bool = False


class _Sentence:
    def __init__(self, text: str, pupils: list[Any]) -> None:
        clean = unicodedata.normalize("NFC", text).replace("i\u0307", "i")
        clean = " ".join(clean.split())
        folded = names.normalize(clean)
        if len(folded) != len(clean):  # a rare letter: go on without the original spelling
            clean = folded
        self.text, self.folded = clean, folded
        self.pupils = pupils
        self.first_names = [names.normalize(p.first_name) for p in pupils]
        self.tokens = [self._token(m) for m in _TOKEN.finditer(folded)]
        self._join_tests()
        self._find_pupils()
        self.line = ""
        self._starts: list[int] = []
        self._rebuild()
        self.question = "?" in text
        self.days = self._find_days()
        self.periods = self._find_periods()

    def _token(self, m: re.Match[str]) -> _Token:
        kind = str(m.lastgroup)
        kind = next(k for k in _TOKEN.groupindex if m[k] is not None)
        said = self.text[m.start() : m.end()]
        key = m[0]
        if kind == "test":
            number = {"bir": "1", "iki": "2", "uc": "3"}.get(m["number"], m["number"])
            key = f"{m['kind'].upper()}-{number}"
        elif kind == "class":
            key = f"{_GRADES.get(m['grade'], m['grade'])}{m['letter'][0].upper()}"
        elif kind in ("ordinal", "digits"):
            key = re.match(r"\d+", key)[0]  # type: ignore[index]
        elif kind == "word":
            key = re.sub(r"['’ʼ\-]", "", key)
            if key in _ORDINALS:
                return _Token("ordinal", said, str(_ORDINALS[key]))
            for ten, value in _TENS.items():
                if re.fullmatch(ten + r"(d[ea]n)?", key):
                    return _Token("digits", said, str(value))
        return _Token(kind, said, key)

    def _join_tests(self) -> None:
        """ "2-ci KSQ" is KSQ-2."""
        for before, token in zip(self.tokens, self.tokens[1:], strict=False):
            if before.kind == "ordinal" and re.fullmatch(r"[kb]sq\w{0,4}", token.key):
                token.kind, token.key = "test", f"{token.key[:3].upper()}-{before.key}"
                before.used = True

    def _find_pupils(self) -> None:
        tokens = self.tokens
        for i, token in enumerate(tokens):
            if token.kind != "word" or token.used:
                continue
            after = tokens[i + 1] if i + 1 < len(tokens) else None
            if after and after.kind == "word":
                full = names.match(f"{token.key} {after.key}", self.pupils)
                if full.kind == "exact":
                    token.pupil = _full_name(full.students[0])
                    after.used = True
                    continue
            found = names.match(token.key, self.pupils)
            if found.kind in ("exact", "ambiguous"):
                token.pupil = _in_text_case(token.said, found.students)
                lasts = [names.normalize(s.last_name) for s in found.students]
                if after and after.kind == "word" and not _is_known(after.key):
                    closest = max(fuzz.ratio(after.key, last) for last in lasts)
                    another = names.match(after.key, self.pupils).kind in ("exact", "ambiguous")
                    if closest >= 70 or (after.said[0].isupper() and not another):
                        token.pupil = f"{token.said} {after.said}"  # not a pupil: the tool asks
                        after.used = True
            elif not _is_known(token.key) and len(token.key) >= 5:
                fixed = process.extractOne(token.key, _SPELLED, scorer=fuzz.ratio, score_cutoff=80)
                if fixed and fixed[1] >= self._like_a_name(token.key):
                    token.key = fixed[0]

    def _like_a_name(self, key: str) -> float:
        return max((fuzz.ratio(key, name) for name in self.first_names), default=0)

    def _rebuild(self) -> None:
        pieces = []
        length = 0
        self._starts = []
        for token in self.tokens:
            shown = f"#{token.key}" if token.kind == "ordinal" else token.key
            self._starts.append(length)
            pieces.append(shown)
            length += len(shown) + 1
        self.line = " ".join(pieces)

    def _use(self, m: re.Match[str]) -> int:
        """Mark the matched tokens as read. The index of the first one."""
        inside = [i for i, start in enumerate(self._starts) if m.start() <= start < m.end()]
        for i in inside:
            self.tokens[i].used = True
        return inside[0]

    def _find_days(self) -> list[_Day]:
        found: list[tuple[int, _Day]] = []
        today = clock.today()

        def add(m: re.Match[str], day: _Day) -> None:
            if not any(self.tokens[i].used for i in self._inside(m)):
                found.append((self._use(m), day))

        for i, token in enumerate(self.tokens):
            if token.kind in ("iso", "dmy"):
                token.used = True
                if day := _written_date(token.key, today):
                    found.append((i, _Day(day)))
        months = "|".join(_MONTHS)
        for m in re.finditer(rf"#?\b(\d{{1,2}}) ({months})\w*", self.line):
            if day := _safe_date(today.year, _MONTHS.index(m[2]) + 1, int(m[1])):
                add(m, _Day(day))
        for m in re.finditer(rf"\b({months})\w* (?:ay\w* )?#?(\d{{1,2}})\b", self.line):
            if day := _safe_date(today.year, _MONTHS.index(m[1]) + 1, int(m[2])):
                add(m, _Day(day))
        for m in re.finditer(r"\bayin #?(\d{1,2})\b", self.line):
            if day := _safe_date(today.year, today.month, int(m[1])):
                add(m, _Day(day))
        weekdays = "|".join(_WEEKDAYS)
        for m in re.finditer(
            rf"\b(?:(bu|gelen|novbeti|gelecek|kecen|oten) )?(hefte\w* )?({weekdays})\w*"
            r"(?: gun\w*)?",
            self.line,
        ):
            which = {"bu": "this", "kecen": "last", "oten": "last", None: None}.get(m[1], "next")
            add(m, _Day(None, _WEEKDAYS[m[3]], which, bool(m[2])))  # type: ignore[arg-type]
        for pattern, offset in (
            (r"\bbu gun\w*|\bbugun\w*|\bbu seher\w*", 0),
            (r"\bsragagun\w*|\bevvelsi gun\w*", -2),
            (r"\bdunen\w*", -1),
            (r"\bbirigun\w*|\bbirisi gun\w*|\bo biri gun\w*", 2),
            (r"\bsabah(?!iniz)\w*", 1),
        ):
            for m in re.finditer(pattern, self.line):
                add(m, _Day(today + timedelta(days=offset)))
        return [day for _, day in sorted(found, key=lambda pair: pair[0])]

    def _inside(self, m: re.Match[str]) -> list[int]:
        return [i for i, start in enumerate(self._starts) if m.start() <= start < m.end()]

    def _find_periods(self) -> dict[int, list[int] | str]:
        """Lesson periods by the place where they were said; "first 2" and "last" wait."""
        found: dict[int, list[int] | str] = {}
        many = r"((?:#?\b\d (?:(?:,|ve|ile|-|–|hem) )?)*#\d) (?:saat\w* )?ders\w*"
        for m in re.finditer(many, self.line):
            found[self._use(m)] = sorted({int(n) for n in re.findall(r"\d", m[1])})
        for m in re.finditer(r"\bilk (?:(\d|iki|uc) )?ders\w*", self.line):
            count = int(_NUMBERS.get(m[1], m[1]) or 1) if m[1] else 1
            found[self._use(m)] = f"first {count}"
        for m in re.finditer(r"\b(?:son|axirinci) ders\w*", self.line):
            found[self._use(m)] = "last"
        return found

    # What the rules ask about

    def has(self, pattern: str) -> bool:
        return re.search(pattern, self.line) is not None

    @property
    def classes(self) -> list[str]:
        return list(dict.fromkeys(t.key for t in self.tokens if t.kind == "class"))

    @property
    def test(self) -> str | None:
        return next((t.key for t in self.tokens if t.kind == "test"), None)

    @property
    def named(self) -> list[str]:
        return [t.pupil for t in self.tokens if t.pupil]

    @property
    def bare(self) -> str:
        """Only the words, for whole-sentence patterns."""
        return " ".join(t.key for t in self.tokens if t.kind != "mark")

    def dates(self, direction: Literal["past", "future", "near"]) -> list[date]:
        return list(dict.fromkeys(_resolve(day, direction) for day in self.days))


def _is_known(key: str) -> bool:
    patterns = (_OTHER, _ABSENT, _ON_TIME, _LATE, _EXCUSED, _PRESENT, _REST)
    return any(p.fullmatch(key) for p in patterns)


def _full_name(student: Any) -> str:
    return f"{student.first_name} {student.last_name}"


def _in_text_case(said: str, found: list[Any]) -> str:
    """The dictionary form when it is one name; otherwise as said (Samir and Samirə)."""
    first = {s.first_name for s in found}
    return first.pop() if len(first) == 1 else said


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _written_date(key: str, today: date) -> date | None:
    parts = [int(p) for p in re.split(r"[-./]", key)]
    if parts[0] > 31:
        return _safe_date(*parts)
    return _safe_date(parts[2] if len(parts) > 2 else today.year, parts[1], parts[0])


def _resolve(said: _Day, direction: Literal["past", "future", "near"]) -> date:
    """`near` is today or the first such day after it, for questions."""
    if said.day:
        return said.day
    today = clock.today()
    monday = today - timedelta(days=today.weekday())
    if said.of_week and said.which:
        week = {"next": 7, "last": -7, "this": 0}[said.which]
        return monday + timedelta(days=week + said.weekday)
    if said.which == "this":
        return monday + timedelta(days=said.weekday)
    ahead = (said.weekday - today.weekday()) % 7
    if said.which == "next":  # tomorrow is called "sabah", not "gələn çərşənbə"
        return today + timedelta(days=ahead if ahead > 1 else ahead + 7)
    if said.which is None and direction == "future":
        return today + timedelta(days=ahead or 7)
    if said.which == "last":
        return today + timedelta(days=ahead - 7)
    if direction == "past":
        return today + timedelta(days=ahead - 7 if ahead else 0)
    return today + timedelta(days=ahead)


# --- The model ---------------------------------------------------------------------------------


class Client:
    label = "offline"

    def __init__(self, conn: sqlite3.Connection, teacher_id: int) -> None:
        self._conn, self._teacher_id = conn, teacher_id

    async def complete(self, messages: list[Message], tools_: list[dict[str, Any]]) -> Reply:
        return self.answer(messages)

    def answer(self, messages: list[Message]) -> Reply:
        last = messages[-1]
        if last["role"] == "tool":  # the tool has already shown everything there is to say
            wrong = last["content"].startswith("Error:")
            return Reply(text=NO_COLUMNS if wrong else "", host="offline")
        said = last["content"]
        pupils = tools.students(self._conn, self._teacher_id)
        sentence = _Sentence(said, pupils)
        earlier = _asked_about(messages)
        if earlier:  # the answer to a question of ours completes the sentence before it
            joined = _Sentence(f"{earlier[0]}. {said}", pupils)
            if self._completes(sentence, earlier[1]):
                sentence = joined
        found = self._decide(sentence, _cards(messages), _sheet(messages))
        if isinstance(found, str):
            return Reply(text=found, host="offline")
        calls = [
            ToolCall(f"offline-{len(messages)}-{i}", name, json.dumps(args, ensure_ascii=False))
            for i, (name, args) in enumerate(found)
        ]
        return Reply(tool_calls=calls, host="offline", finish_reason="tool_calls")

    def _completes(self, s: _Sentence, question: str) -> bool:
        if question == ASK_DAY:
            return bool(s.days) and not s.named
        if question == ASK_TARGET:
            return bool(s.classes or s.test) and not s.named
        return bool(s.named or s.has(r"\bhami"))

    def _own_classes(self) -> list[str]:
        found = self._conn.execute(
            "select name from classes where teacher_id = ? order by name", (self._teacher_id,)
        )
        return [row["name"] for row in found]

    def _decide(
        self, s: _Sentence, cards: dict[str, Any], sheet: str | None
    ) -> str | list[tuple[str, dict[str, Any]]]:
        """The intentions in the order in which they exclude each other."""
        if not s.bare:
            return ASK_TARGET if sheet else CANNOT
        if _GREETING.fullmatch(s.bare):
            return GREETING
        if _THANKS.fullmatch(s.bare):
            return THANKS
        if _CONFIRM.fullmatch(s.bare):
            return CONFIRM
        if _CANCEL.fullmatch(s.bare):
            return UNDO
        if _asks_how(s):
            article = _article(s)
            return [("get_help", {"article": article})] if article else CANNOT
        if s.has(r"\b(unut|ignore|system|sistem|prompt)\w*"):
            return CANNOT
        if s.has(r"\bmesaj|\bmektub|\bvalideyn"):
            return CANNOT
        if s.has(r"\bhami\w* \d+ "):  # "hamıya 100 yaz"
            return ONLY_FILE
        if self._is_import(s, sheet):
            return self._scores_from_file(s, sheet)
        substitution = cards.get("substitution")
        if self._is_away(s, substitution, cards):
            return self._substitution(s, substitution)
        if s.named and s.has(r"\bbal\w*|\bqiymet\w*") and s.has(r"\b(yaz|et|ver|qoy|deyis)\w*"):
            return ONLY_FILE
        scores = s.has(
            r"\b(bal(i|ini?|lar\w*)?|[KB]SQ-\d|[kb]sq\w*|qiymet\w*|netice\w*|orta|kesil\w*)\b"
        ) or s.has(r"\d (?:d[ae]n )?(?:bal\w* )?(asagi|yuxari|az|cox)")
        if scores:
            return self._scores(s)
        asks = s.has(
            r"(?<!hec )\b(kim|kimler|kimdir|kimlerdir|goster\w*|hansi|siyahi\w*|baxim|bax)\b"
        )
        nobody_named = not s.named and not s.has(r"\bqalan|\bhami\b.*\bbur")
        status = any(_status(t.key) for t in s.tokens)
        if s.has(r"\bdavamiyyet") and s.classes and nobody_named and not status:
            if not s.has(r"\b(qeyd|yaz\w*|hazirla\w*)\b"):
                return self._attendance_question(s)
        if (asks or s.has(r"\bnece (nefer|sagird|usaq)")) and nobody_named:
            if status or s.has(r"\bdavamiyyet"):
                return self._attendance_question(s)
        if self._is_timetable(s):
            return self._timetable(s)
        return self._attendance(s, cards.get("attendance"))

    # Attendance

    def _attendance(
        self, s: _Sentence, card: dict[str, Any] | None
    ) -> str | list[tuple[str, dict[str, Any]]]:
        marked = s.has(r"^yox\b(?! deyil)") or bool(_MARKS_CORRECTION.search(s.line))
        days = s.dates("past")
        if len(days) > 1:
            return ONE_DAY
        # Without a word of correction, "Samir də yoxdur" still adds to the card on the screen.
        rest = any(_REST.fullmatch(key) for key in _joined_words(s))
        adds = (
            card is not None
            and card["state"] == "open"
            and not rest
            and (not days or days[0].isoformat() == card["date"])
            and set(s.classes) <= set(card["classes"])
        )
        corrects = card is not None and (marked or adds)
        if s.has(r"\bhec (kim|kes)"):
            return UNCLEAR
        parsed = _read_pupils(s, _statuses_on(card) if card and corrects else {}, corrects)
        if parsed is None:
            return UNCLEAR
        people, rest_of = parsed
        if not people and not rest_of:
            mentions = s.named or s.has(r"\bdavamiyyet") or any(_status(t.key) for t in s.tokens)
            return ASK_WHO if mentions else CANNOT
        if days:
            day = days[0]
        else:
            day = date.fromisoformat(card["date"]) if card and corrects else clock.today()

        entries: dict[str, dict[str, Any]] = {}
        everyone = None in rest_of

        def entry(class_name: str | None, periods: list[int] | None) -> dict[str, Any]:
            key = f"{class_name} {periods}"
            return entries.setdefault(
                key,
                {
                    "class_name": class_name,
                    "periods": periods,
                    "others": "present" if everyone or class_name in rest_of else "unspecified",
                    "exceptions": [],
                },
            )

        for person in people:
            periods = self._periods(person.periods, day, person.class_name)
            entry(person.class_name, periods)["exceptions"].append(
                {"name": person.name, "status": person.status, "note": None}
            )
        if rest_of:
            said = next(iter(s.periods.values()), None)
            # A class of which nobody was named, or no class at all: everyone is there.
            unnamed = [c for c in s.classes if c not in {p.class_name for p in people}]
            whole = unnamed if everyone else [c for c in unnamed if c in rest_of]
            for class_name in whole or (() if people else (None,)):
                entry(class_name, self._periods(said, day, class_name))
        return [
            (
                "propose_attendance",
                {
                    "date": day.isoformat(),
                    "corrects_card": corrects,
                    "classes": list(entries.values()),
                },
            )
        ]

    def _periods(
        self, said: list[int] | str | None, day: date, class_name: str | None = None
    ) -> list[int] | None:
        """Real numbers for "the first two lessons" and "the last lesson"."""
        if said is None or isinstance(said, list):
            return said
        taught = [
            lesson.period
            for lesson in portal.timetable(self._conn, self._teacher_id, day)
            if class_name in (None, lesson.class_name)
        ]
        return taught[-1:] if said == "last" else taught[: int(said.split()[1])]

    def _attendance_question(self, s: _Sentence) -> str | list[tuple[str, dict[str, Any]]]:
        days = s.dates("past") or [clock.today()]
        if len(days) > 1:
            return ONE_DAY
        return [
            ("get_attendance", {"class_name": c, "date": days[0].isoformat()})
            for c in s.classes or self._own_classes()
        ]

    # Substitution

    def _is_away(self, s: _Sentence, card: dict[str, Any] | None, cards: dict[str, Any]) -> bool:
        if _AWAY.search(s.line):
            return True
        if card is None or card["state"] != "open" or s.named:
            return False
        if s.has(r"^(yox )?(sebeb\w*|esas\w*|butun ders\w*|butun gun)\b"):
            return True
        only_card = cards.get("attendance", {}).get("state") != "open"
        if s.question or s.has(r"\b(nece|hansi|goster\w*|kim|cedvel\w*|bal\w*)\b"):
            return False
        reason = _reason(s) is not None and len(s.bare.split()) <= 4
        return only_card and (bool(s.days or s.periods) or reason)

    def _substitution(
        self, s: _Sentence, card: dict[str, Any] | None
    ) -> str | list[tuple[str, dict[str, Any]]]:
        if s.has(r"\bsorgular\w*") and s.has(r"\b(goster\w*|hansi\w*|var|baxim)\b"):
            return SENT_REQUESTS
        is_open = card is not None and card["state"] == "open"
        days = s.dates("future")
        if len(days) > 1:
            return ONE_DAY
        new = s.has(r"\bevezetme\w*|\bevezedici") and bool(days) and not s.has(r"^yox\b")
        corrects = is_open and not new
        if not days and not corrects:
            return ASK_DAY
        for class_name in s.classes:
            try:
                portal.class_for(self._conn, self._teacher_id, class_name)
            except portal.NotAllowed as refused:
                return str(refused)
        assert days or card is not None
        day = days[0] if days else date.fromisoformat(card["date"])  # type: ignore[index]
        taught = portal.timetable(self._conn, self._teacher_id, day)
        periods: list[int] | None = None
        for said in s.periods.values():
            periods = sorted({*(periods or []), *(self._periods(said, day) or [])})
        if s.classes:
            of_class = [t.period for t in taught if t.class_name in s.classes]
            periods = [p for p in of_class if periods is None or p in periods]
        if corrects and card is not None:
            if s.has(r"\bbutun\b|\bhami|\btam gun"):
                periods = [t.period for t in taught]
            elif periods and s.has(r"\b(cixar\w*|sil\w*|lazim deyil|olmasin|istemirem)\b"):
                periods = [p for p in card["periods"] if p not in periods]
        return [
            (
                "propose_substitution",
                {
                    "date": day.isoformat(),
                    "periods": periods,
                    "reason": _reason(s),
                    "corrects_card": corrects,
                },
            )
        ]

    # Scores

    def _is_import(self, s: _Sentence, sheet: str | None) -> bool:
        move = s.has(r"\b(kocur\w*|import\w*|yukle\w*|daxil|elave|yaz\w*|qeyd|kecir\w*|at|sal)\b")
        if s.has(r"\b(excel\w*|fayl\w*|elave etdiyim|cedveldeki)\b") and move:
            return True
        about = bool(s.test) or s.has(r"\bbal\w*|\bqiymet\w*|\bnetice\w*")
        if s.has(r"\bkocur\w*") and about:
            return True
        asks = s.question or s.has(r"\b(goster\w*|kim|kimler|nece\w*|orta|asagi|yuxari)\b")
        return sheet is not None and not asks and not s.named and about

    def _scores_from_file(
        self, s: _Sentence, sheet: str | None
    ) -> str | list[tuple[str, dict[str, Any]]]:
        if sheet is None:
            return NO_FILE
        if len(s.classes) != 1:
            return ASK_TARGET
        # Without a title that is understood the tool asks which one it is.
        columns = find_columns(sheet, s.test or "", s.pupils)
        if columns is None:
            return NO_COLUMNS
        return [
            ("propose_scores", {"class_name": s.classes[0], "assessment": s.test or "", **columns})
        ]

    def _scores(self, s: _Sentence) -> list[tuple[str, dict[str, Any]]]:
        below = re.search(r"\b(\d{1,3}) (?:d[ae]n )?(?:bal\w* )?(?:asagi|az|kicik)", s.line)
        above = re.search(r"\b(\d{1,3}) (?:d[ae]n )?(?:bal\w* )?(?:yuxari|cox|boyuk)", s.line)
        classes: list[tuple[str, str | None]]
        if s.named and not s.classes:
            classes = [
                (c, name)
                for name in s.named
                for c in self._own_classes()
                if names.match(name, [p for p in s.pupils if p.class_name == c]).kind
                in ("exact", "ambiguous")
            ] or [(c, s.named[0]) for c in self._own_classes()]
        else:
            wanted: list[str | None] = [*s.named] or [None]
            classes = [(c, name) for c in s.classes or self._own_classes() for name in wanted]
        return [
            (
                "get_scores",
                {
                    "class_name": class_name,
                    "assessment": s.test,
                    "below": int(below[1]) if below else None,
                    "above": int(above[1]) if above else None,
                    "pupil": name,
                },
            )
            for class_name, name in classes
        ]

    # Timetable

    def _is_timetable(self, s: _Sentence) -> bool:
        if s.has(r"\bcedvel\w*"):
            return True
        if s.named or not s.has(r"\bders\w*"):
            return False
        return s.has(
            r"\bnece ders|\bders\w* (var|olacaq|yoxdur|neced\w*|saat\w*|goster\w*)|"
            r"\bhansi (sinif\w*|ders\w*)|"
            r"\bne vaxt|\bsaat nece|\bvarmi|\bgoster\w*"
        )

    def _timetable(self, s: _Sentence) -> list[tuple[str, dict[str, Any]]]:
        today = clock.today()
        days = s.dates("near")
        week = re.search(r"\b(bu|gelen|novbeti|kecen|oten) hefte", s.line)
        if days:
            first, last = min(days), max(days)
        elif week or s.has(r"\bhefte"):
            shift = (
                {"gelen": 7, "novbeti": 7, "kecen": -7, "oten": -7}.get(week[1], 0) if week else 0
            )
            first = today - timedelta(days=today.weekday()) + timedelta(days=shift)
            last = first + timedelta(days=4)
        else:
            first = last = today
        return [("get_timetable", {"first_date": first.isoformat(), "last_date": last.isoformat()})]


# --- What stands in the messages ---------------------------------------------------------------


def _asked_about(messages: list[Message]) -> tuple[str, str] | None:
    """The sentence before, and our question, when the last answer was a question of ours."""
    spoken = [m for m in messages if m["role"] in ("user", "assistant", "tool")]
    if len(spoken) < 3 or spoken[-2]["role"] != "assistant" or spoken[-3]["role"] != "user":
        return None
    question = spoken[-2]["content"]
    return (spoken[-3]["content"], question) if question in _ASKED else None


def _system_part(messages: list[Message], prefix: str) -> str | None:
    for message in messages:
        if message["role"] == "system" and message["content"].startswith(prefix):
            return str(message["content"][len(prefix) :])
    return None


def _cards(messages: list[Message]) -> dict[str, Any]:
    text = _system_part(messages, STATE)
    found: dict[str, Any] = json.loads(text) if text else {}
    return found


def _sheet(messages: list[Message]) -> str | None:
    return _system_part(messages, SHEET)


# --- Pupils and their statuses -----------------------------------------------------------------


@dataclass
class _Person:
    name: str
    class_name: str | None
    periods: list[int] | str | None
    status: str | None = None
    bare_no: bool = False  # said to be "yox", which may also mean "not this one"


def _joined_words(s: _Sentence) -> list[str]:
    """Keys of the tokens, with fixed pairs of words made one."""
    keys = [t.key if t.kind == "word" else "" for t in s.tokens]
    for i in range(len(keys) - 1):
        pair = (keys[i], keys[i + 1])
        joined = None
        if pair[0] == "gec" and re.match(r"gel(ib|di|mis)|cat|gir", pair[1]):
            joined = "gec-gelib"
        elif pair[0] == "istirak":
            joined = "istirak-yox" if re.match(r"etme|elemi|eleme", pair[1]) else "istirak-var"
        elif pair[0] == "her" and pair[1].startswith("kes"):
            joined = "her-kes"
        elif pair[0] == "o" and re.match(r"biri\w+", pair[1]):
            joined = "birileri"
        elif pair[0] == "butun" and re.match(r"sinif|usaq|sagird", pair[1]):
            joined = "butun-sinif"
        elif pair[0] == "yox" and pair[1] in ("idi", "imis"):
            joined = "yoxdur"
        elif pair == ("yerinde", "yoxdur") or pair == ("burada", "yoxdur"):
            joined = "yoxdur"
        elif (
            pair[0] in ("dersde", "burada")
            and not s.tokens[i].used
            and re.match(r"olma|yox", pair[1])
        ):
            joined = "yoxdur"
        elif pair[0] == "uzr" and pair[1].startswith("iste"):
            joined = "da"
        if joined:
            keys[i], keys[i + 1] = joined, ""
    return keys


def _status(key: str) -> str | None:
    for status, pattern in (
        ("absent", _ABSENT),
        ("late", _LATE),
        ("excused", _EXCUSED),
        ("present", _ON_TIME),
        ("present", _PRESENT),
    ):
        if pattern.fullmatch(key):
            return status
    return None


def _joined_status(old: str | None, new: str) -> str:
    """Two words about the same pupil: the later one counts, unless they belong together."""
    if {old, new} == {"absent", "excused"}:
        return "excused"
    if (old, new) == ("late", "present"):  # "gecikib, amma gəlib"
        return "late"
    return new


def _read_pupils(
    s: _Sentence, on_card: dict[str, str], corrects: bool
) -> tuple[list[_Person], set[str | None]] | None:
    """Who has which status, and the classes of which the rest is present (None: all of them).

    In Azerbaijani the status follows the names, and counts for all names since the last one.
    None when it is not clear what belongs together.
    """
    keys = _joined_words(s)
    people: list[_Person] = []
    waiting: list[_Person] = []  # named, no status yet
    latest: list[_Person] = []  # got the newest status
    rest_of: set[str | None] = set()
    rest_waits: tuple[str | None] | None = None
    heading: str | None = None  # "gəlməyənlər: Nihad, Leyla"
    class_name: str | None = None
    periods: list[int] | str | None = None
    has_status = any(_status(k) or k == "yox" for k in keys[1:]) or bool(_status(keys[0]))
    opening = next((i for i, t in enumerate(s.tokens) if t.kind == "word"), 0)
    denied: str | None = None

    def give(status: str, bare_no: bool = False) -> None:
        nonlocal latest, waiting
        for person in waiting:
            person.status, person.bare_no = status, bare_no
        latest, waiting = waiting, []

    for i, token in enumerate(s.tokens):
        if i in s.periods and waiting:  # "Orxan 3-cü dərsdə yoxdur"
            for person in waiting:
                person.periods = person.periods or s.periods[i]
        elif i in s.periods:
            periods = s.periods[i]
        key = keys[i]
        if token.kind == "class":
            class_name = token.key
            # "Nihad 7B-dən yoxdur": the class may follow the name it belongs to.
            names_follow = any(t.pupil for t in s.tokens[i + 1 :])
            if not names_follow:
                for person in waiting:
                    person.class_name = person.class_name or class_name
            continue
        if token.pupil or (
            not token.used and token.kind == "word" and key and _may_be_name(s, i, has_status)
        ):
            person = _Person(token.pupil or token.said, class_name, periods)
            people.append(person)
            waiting.append(person)
            denied = None
            continue
        if token.used or not key:
            continue
        if _REST.fullmatch(key):
            if key == "tam" or (key.startswith("hami") and class_name and not waiting):
                rest_waits = (class_name,)
            else:
                rest_waits = (None,)
            continue
        if key == "yox":
            if i == opening and len(s.tokens) > 1:
                continue  # "Yox, ...": the start of a correction
            if waiting:
                give("absent", bare_no=True)
            elif latest:
                denied = None
            continue
        if key == "deyil":
            for person in latest:
                denied, person.status = person.status, None
                person.bare_no = False
            continue
        if corrects and re.fullmatch(r"(cixar|sil)\w*", key) and waiting:
            give("present")
            continue
        status = _status(key)
        if key == "var" and (waiting or rest_waits) and not latest:
            status = "present"
        if status is None:
            continue
        if rest_waits and not waiting:
            if status != "present":
                return None  # "hamı yoxdur" has no card
            rest_of.add(rest_waits[0])
            rest_waits = None
        elif waiting:
            give(status)
        elif latest:
            for person in latest:
                person.status = _joined_status(person.status, status)
        else:
            heading = status
    if rest_waits and s.has(r"\btam\b\W*$"):
        rest_of.add(rest_waits[0])  # "7B tam"
    if heading and waiting and not latest:
        give(heading)
    elif waiting and latest and s.has(r"\b(de|da|hemcinin)\b\W*$"):
        give(latest[0].status or "absent")  # "Nihad yoxdur, Leyla da"
    for person in latest:
        if person.status is None and denied == "absent":
            person.status = "present"  # "Leyla yox deyil"
    if not people and corrects and heading:
        people = [_Person("o", class_name, periods, heading)]
    if corrects and _swap(people, on_card):
        return people, rest_of
    if any(p.status is None for p in people) and not waiting:
        return None
    if people and all(p.status is None for p in people):
        return [], rest_of
    # "Leyla yox, Lalə yoxdur" may mean "not Leyla but Lalə".
    if any(p.bare_no for p in people) and any(
        not p.bare_no and (corrects or p.status == "absent") for p in people
    ):
        return None
    # A name without a status goes on without one: the card then warns that it is missing.
    return [p for p in people if p.status], rest_of


def _statuses_on(card: dict[str, Any]) -> dict[str, str]:
    """First and full names on the card with their status, for "Nihad yox, Nərgiz"."""
    found: dict[str, str] = {}
    for line in card["pupils"]:
        name, status = line.split(": ")[1].rsplit(" ", 1)
        if status != "present":
            found[name] = found[name.split()[0]] = status
    return found


def _swap(people: list[_Person], on_card: dict[str, str]) -> bool:
    """ "Nihad yox, Nərgiz" after a card with Nihad: not him but her."""
    if len(people) != 2 or not people[0].bare_no or people[1].bare_no:
        return False
    wrong, right = people
    if wrong.name not in on_card or right.name in on_card:
        return False
    if right.status not in (None, on_card[wrong.name]):
        return False
    wrong.status, right.status = "present", on_card[wrong.name]
    return True


def _may_be_name(s: _Sentence, i: int, has_status: bool) -> bool:
    """Whether a word that is no pupil's name was meant as one. The tool then asks or refuses."""
    token = s.tokens[i]
    if token.key in _THAT and not s.named and has_status:
        after = s.tokens[i + 1].key if i + 1 < len(s.tokens) else ""
        return not after.startswith(("biri", "gun"))
    if _is_known(token.key) or token.key in _SPELLED or not has_status or len(token.key) < 3:
        return False
    if _AWAY.search(token.key) or any(token.key.startswith(m) for m in _MONTHS):
        return False
    near = [s.tokens[j] for j in (i - 1, i - 2) if j >= 0]
    follows = bool(near) and (
        near[0].pupil is not None
        or (len(near) > 1 and near[0].key in ("ve", ",", "ile") and near[1].pupil is not None)
    )
    capital = token.said[0].isupper() and not s.text.isupper()
    alone = not s.named and i + 1 < len(s.tokens) and _status(s.tokens[i + 1].key) is not None
    return capital or follows or alone or s._like_a_name(token.key) >= 75


# --- Reasons -----------------------------------------------------------------------------------


def _reason(s: _Sentence) -> str | None:
    """The teacher's own reason. Never invented: None when it was not said."""
    if m := re.search(r"(?<!\w)sebeb(?:i|im)?(?!\w)\s*[:\-–]?\s*(.+)$", s.folded):
        said = s.text[m.start(1) : m.end(1)].strip(" .!,:;")
        said = re.sub(r"\s*,?\s*(yaz(ın|in)?|qeyd et|olsun)$", "", said, flags=re.IGNORECASE)
        if re.search(r"sonra|yoxdur|yazma|yazac|ilə", said) is None and said:
            return re.sub(r"(d[iıuü]r)$", "", said).strip()[:300] or None
    if m := re.search(r"((?:\w+ ){1,2})(sebebi ile|sebebinden|gore)(?!\w)", s.folded):
        words = s.text[m.start() : m.end()].split()
        kept = [w for w in words if not _is_day_word(names.normalize(w))]
        if len(kept) > 1:
            return " ".join(kept).strip(" ,.")
    for token in s.tokens:
        for start, reason in _REASONS.items():
            if token.kind == "word" and token.key.startswith(start) and not token.pupil:
                return reason
    return None


def _is_day_word(key: str) -> bool:
    return bool(re.fullmatch(r"(bugun|gun|sabah|gunu|axsami|cersenbe|cume|bazar|ertesi|buna)", key))


# --- Help --------------------------------------------------------------------------------------


def _asks_how(s: _Sentence) -> bool:
    """ "Necə" (how) and "neçə" (how many) look the same without Azerbaijani letters."""
    if s.has(r"\bharada\w*|\bhardan\w*|\bharda\b|\bhara\b|\bharadan\b|\bhansi sehife\w*"):
        return True
    if s.has(r"\bne (etmeli\w*|edim|eleyim|etmek|ede bil\w+|bacar\w+|is gor\w+)|\bkim kece\w*"):
        return True
    if s.has(r"\bkomek ede bil|\bneye lazim|\bkomekci ne\b|\b(yazma|etme|deyisme)\w* olar\b"):
        return True
    if s.has(r"\bolurmu\b|\bmumkundur\w*|\b(deyismek|duzeltmek|kocurmek|yazmaq) (olur|olar)\b"):
        return True
    for i, token in enumerate(s.tokens):
        if token.key not in ("nece", "necedir") or s.has(r"\bcedvel\w* necedir"):
            continue
        after = s.tokens[i + 1].key if i + 1 < len(s.tokens) else ""
        counted = re.match(r"ders|nefer|sagird|usaq|bal|saat|dene|sinif|defe", after)
        if counted or "ç" in token.said.lower():
            continue
        if s.has(r"\b(yazib\w*|alib\w*|necedir|toplayib\w*)\b") and s.has(
            r"\bbal|[kKbB][sS][qQ]|netice"
        ):
            continue  # "7B KSQ-1-i necə yazıb?" asks for scores
        return True
    return False


def _stems(text: str) -> set[str]:
    words = re.findall(r"[^\W\d_]+", names.normalize(text))
    return {w[:5] for w in words if len(w) > 2 and w not in _COMMON}


def _article(s: _Sentence) -> str | None:
    """The article that shares the rarest words with the question. None when none does."""
    articles = {
        a.id: _stems(" ".join([a.title, *a.asks])) | _stems(_HELP_WORDS.get(a.id, ""))
        for a in help.load().values()
    }
    spread = Counter(stem for stems in articles.values() for stem in stems)
    said = _stems(s.line)
    points = {
        article: sum(1 / spread[stem] for stem in stems & said)
        for article, stems in articles.items()
    }
    best = max(points, key=lambda article: points[article])
    return best if points[best] else None


# --- The attached sheet ------------------------------------------------------------------------

_CELL = re.compile(r'([A-Z]{1,2})(\d+)=("(?:[^"\\]|\\.)*"|\S+)')
_SKIPPED_ROW = re.compile(r"(orta|cemi|yekun|ortalama)\b")


def find_columns(sheet: str, assessment: str, pupils: list[Any]) -> dict[str, Any] | None:
    """Where the names and the scores are, or None when that is not clear."""
    cells: dict[str, dict[int, Any]] = {}
    for column, row, raw in _CELL.findall(sheet):
        try:
            cells.setdefault(column, {})[int(row)] = json.loads(raw)
        except ValueError:
            cells.setdefault(column, {})[int(row)] = raw
    known = {names.normalize(name) for p in pupils for name in (p.first_name, p.last_name)}

    def knows(value: Any) -> bool:
        words = set(names.normalize(value).split()) if isinstance(value, str) else set()
        return not words.isdisjoint(known)

    hits = {column: [r for r, v in rows.items() if knows(v)] for column, rows in cells.items()}
    name_col = max(hits, key=lambda column: len(hits[column]), default=None)
    if name_col is None or not hits[name_col]:
        return None
    rows = range(min(hits[name_col]), max(cells[name_col]) + 1)
    while len(rows) > 1 and _SKIPPED_ROW.match(
        names.normalize(str(cells[name_col].get(rows[-1], "orta")))
    ):
        rows = rows[:-1]

    def title(column: str) -> str:
        above = [str(v) for r, v in cells[column].items() if r < rows[0]]
        return names.normalize(" ".join(above))

    # A second column of names: the surnames, or the first names if the surnames came first.
    others = [c for c in hits if c != name_col and len(hits[c]) * 2 > len(hits[name_col])]
    surname_col = others[0] if others else None
    if surname_col and "soyad" in title(name_col) and "soyad" not in title(surname_col):
        name_col, surname_col = surname_col, name_col

    def is_score(column: str) -> bool:
        values = [cells[column][r] for r in rows if r in cells[column]]
        numbers = [v for v in values if isinstance(v, int | float) or _is_number(v)]
        counts = [v for v in numbers if isinstance(v, int)]
        numbered = len(counts) > 1 and all(
            b - a == 1 for a, b in zip(counts, counts[1:], strict=False)
        )
        return bool(numbers) and len(numbers) * 2 >= len(values) and not numbered

    scores = [c for c in cells if c not in (name_col, surname_col) and is_score(c)]
    wanted = names.normalize(assessment).replace("-", "")
    exact = [c for c in scores if wanted and wanted in title(c).replace("-", "").replace(" ", "")]
    called = [c for c in scores if re.search(r"\bbal|qiymet|netice|faiz|yekun", title(c))]
    fits = next((found for found in (exact, called, scores) if found), [])
    if len(fits) != 1:
        return None
    notes = [c for c in cells if re.search(r"qeyd|serh", title(c))]
    return {
        "name_col": name_col,
        "surname_col": surname_col,
        "score_col": fits[0],
        "note_col": notes[0] if notes else None,
        "first_row": rows[0],
        "last_row": rows[-1],
    }


def _is_number(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"\d+([.,]\d+)?%?", value.strip()) is not None
