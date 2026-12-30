from app.text import ordinal


def test_azerbaijani_ordinals() -> None:
    assert [ordinal(n) for n in range(1, 11)] == (
        "1-ci 2-ci 3-cü 4-cü 5-ci 6-cı 7-ci 8-ci 9-cu 10-cu".split()
    )
