"""Small pieces of Azerbaijani wording."""

# By last digit; a number that ends in 0 goes by its tens.
_UNITS = {1: "ci", 2: "ci", 3: "cü", 4: "cü", 5: "ci", 6: "cı", 7: "ci", 8: "ci", 9: "cu"}
_TENS = {10: "cu", 20: "ci", 30: "cu", 40: "cı", 50: "ci", 60: "cı", 70: "ci", 80: "ci", 90: "cı"}


def ordinal(number: int) -> str:
    """`3` becomes `3-cü`. Meant for small positive numbers such as lesson periods."""
    suffix = _UNITS.get(number % 10) or _TENS.get(number % 100, "cü")
    return f"{number}-{suffix}"
