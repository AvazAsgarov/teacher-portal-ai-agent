import pytest

from app.db import Student
from app.names import match, mentions, normalize


def _class(name: str, start: int, full_names: list[str]) -> list[Student]:
    return [Student(start + i, name, *full.rsplit(" ", 1)) for i, full in enumerate(full_names)]


CLASS_7A = _class(
    "7A",
    1,
    [
        "Aysu Kərimli",
        "Aysu Vəliyeva",
        "Tunar Səfərov",
        "Elçin Quliyev",
        "Aysun Rzayeva",
        "Murad Həsənov",
    ],
)
CLASS_7B = _class(
    "7B",
    101,
    [
        "Nihad Məmmədov",
        "Leyla Hüseynova",
        "Nərgiz Əliyeva",
        "İlkin Abbasov",
        "Ay Nəbiyeva",
        "Elvin Cəfərov",
        "Elvina Sadıqova",
    ],
)
PUPILS = CLASS_7A + CLASS_7B


def names(students):
    return {s.first_name for s in students}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("İLKİN", "ilkin"),
        ("I", "i"),
        ("  Nərgiz \t  ƏLİYEVA ", "nergiz eliyeva"),
        ("ƏİÖÜÇŞĞ əıöüçşğ", "eioucsg eioucsg"),
        ("I\u0307lkin", "ilkin"),
        ("i\u0307lkin", "ilkin"),
        ("Elc\u0327in", "elcin"),
    ],
)
def test_normalize(text, expected):
    assert normalize(text) == expected


@pytest.mark.parametrize("said", ["Elçin", "ELCIN", "elcin", "ELÇİN"])
def test_letter_variants_match(said):
    assert match(said, PUPILS).kind == "exact"


@pytest.mark.parametrize("said", ["İlkin", "ilkin", "ILKIN", "İLKİN", "İlkinin"])
def test_dotted_and_dotless_i(said):
    assert names(match(said, PUPILS).students) == {"İlkin"}


def test_two_pupils_same_first_name():
    m = match("Aysu", CLASS_7A)
    assert m.kind == "ambiguous" and [s.last_name for s in m.students] == ["Kərimli", "Vəliyeva"]


@pytest.mark.parametrize("said", ["Kərimli Aysu", "Aysu Kərimli", "aysu  kerimli."])
def test_full_name_resolves_it(said):
    m = match(said, CLASS_7A)
    assert m.kind == "exact" and m.students == [CLASS_7A[0]]


def test_misheard_name_is_only_suggested():
    m = match("Tural", CLASS_7A)
    assert m.kind == "suggest" and m.students[0].first_name == "Tunar"


def test_misspelled_full_name_is_only_suggested():
    m = match("Aysu Kerimly", CLASS_7A)
    assert m.kind == "suggest" and m.students[0] == CLASS_7A[0]


def test_at_most_three_suggestions():
    m = match("Aysa", CLASS_7A)
    assert m.kind == "suggest" and len(m.students) == 3


@pytest.mark.parametrize("said", ["Zzxq", "", "  ", "?"])
def test_unknown(said):
    m = match(said, CLASS_7A)
    assert m.kind == "none" and m.students == []


def test_stranger_with_common_surname():
    assert match("Rövşən Kərimli", CLASS_7A).kind == "none"


@pytest.mark.parametrize("said", ["Nihadın", "Nihadı", "Nihada", "Nihaddan", "Nihadla"])
def test_case_endings(said):
    m = match(said, CLASS_7B)
    assert m.kind == "exact" and names(m.students) == {"Nihad"}


def test_ending_reaches_every_pupil():
    m = match("Aysunun", CLASS_7A)
    assert m.kind == "ambiguous"
    assert [s.last_name for s in m.students] == ["Kərimli", "Vəliyeva", "Rzayeva"]


def test_equal_name_does_not_hide_an_inflected_one():
    m = match("Elvina", CLASS_7B)
    assert m.kind == "ambiguous" and m.students == CLASS_7B[5:7]


SAMIRS = _class("7D", 301, ["Samir Orlov", "Samirə Petrova"])
ALIS = _class("7E", 401, ["Əli Rza Orlov", "Əli Petrov", "Anna-Maria Sidorova"])


def test_samir_dative_is_samire():
    m = match("Samirə", SAMIRS)
    assert m.kind == "ambiguous" and m.students == SAMIRS
    assert mentions("Samirə 5 yaz", SAMIRS) == SAMIRS


@pytest.mark.parametrize("said", ["Samir", "Samirin"])
def test_samir_alone(said):
    assert match(said, SAMIRS).students == [SAMIRS[0]]
    assert mentions(said, SAMIRS) == [SAMIRS[0]]


@pytest.mark.parametrize("text", ["Əli Rza yoxdur", "Əli Rzaya 5 yaz", "Əli Rzanın", "Əli-Rzaya"])
def test_mentions_two_part_first_name(text):
    assert mentions(text, ALIS) == ALIS[:2]


@pytest.mark.parametrize("said", ["Anna Maria", "anna-maria", "Anna Mariaya"])
def test_hyphen_and_space_are_alike(said):
    assert match(said, ALIS).students == [ALIS[2]]
    assert mentions(f"{said} gəldi", ALIS) == [ALIS[2]]


@pytest.mark.parametrize("said", ["Aysu Kərimlinin", "Kərimli Aysuya", "Aysu Kərimli"])
def test_full_name_with_ending(said):
    assert match(said, CLASS_7A) == match("Aysu Kərimli", CLASS_7A)
    assert match(said, CLASS_7A).kind == "exact"
    assert mentions(f"{said} beş yaz", CLASS_7A) == [CLASS_7A[0]]


def test_full_name_does_not_swallow_other_mentions():
    found = mentions("Aysu Kərimli, Aysu və Murad", CLASS_7A)
    assert [s.id for s in found] == [1, 2, 6]


def test_full_name_reached_two_ways_is_ambiguous():
    pupils = _class("7F", 501, ["Samir Aliyev", "Samir Aliyeva"])
    assert match("Samir Aliyeva", pupils).kind == "ambiguous"


@pytest.mark.parametrize("said", ["Nihad'ın", "Nihad’ın"])
def test_match_handles_apostrophes(said):
    m = match(said, CLASS_7B)
    assert m.kind == "exact" and m.students == [CLASS_7B[0]]


@pytest.mark.parametrize("said", ["a", "A.", "u"])
def test_one_letter_is_none(said):
    assert match(said, PUPILS).kind == "none"


def test_mentions():
    assert names(mentions("Nihadla Leyla yoxdur", CLASS_7B)) == {"Nihad", "Leyla"}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Yoxdur: Nihad, Leyla!", {"Nihad", "Leyla"}),
        ("(NİHADIN) dəftəri", {"Nihad"}),
        ("Nihad-Leyla gecikib", {"Nihad", "Leyla"}),
        ("Nihad'ın, Leyla’nın", {"Nihad", "Leyla"}),
        ("Ayxan aydındır, nihadlar gəldi", set()),
        ("Aydan gəldi", {"Ay"}),
        ("", set()),
    ],
)
def test_mentions_words(text, expected):
    assert names(mentions(text, CLASS_7B)) == expected


def test_mentions_every_pupil_reached_once():
    found = mentions("Aysunun və Aysunun jurnalı", CLASS_7A)
    assert [s.id for s in found] == [1, 2, 5]


def test_mentions_hyphenated_name_keeps_single_word_hits():
    pupils = _class("7C", 201, ["Anna Orlova", "Anna-Maria Orlova"])
    assert mentions("Anna-Mariaya beş", pupils) == pupils


@pytest.mark.parametrize("said", ["Əli", "Əliyə", "Əlinin"])
def test_short_form_of_two_part_name_is_ambiguous(said):
    m = match(said, ALIS)
    assert m.kind == "ambiguous" and m.students == ALIS[:2]
    assert mentions(f"{said} 5 yaz", ALIS) == ALIS[:2]


@pytest.mark.parametrize("said", ["Əli", "Əliyə", "Rza", "Rzanın"])
def test_one_part_of_the_only_two_part_name_is_suggested(said):
    m = match(said, [ALIS[0], ALIS[2]])
    assert m.kind == "suggest" and m.students == [ALIS[0]]
    assert mentions(said, [ALIS[0], ALIS[2]]) == [ALIS[0]]


def test_other_part_reaches_every_pupil():
    pupils = ALIS + _class("7G", 601, ["Rza Quliyev"])
    m = match("Rza", pupils)
    assert m.kind == "ambiguous" and m.students == [pupils[0], pupils[3]]
