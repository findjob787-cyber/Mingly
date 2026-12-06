"""Small text helpers shared by request validators."""
import re

_WORD = re.compile(r"[^\s]+")

BIO_MIN_WORDS = 20
EVENT_DESC_MIN_WORDS = 50


def word_count(text: str | None) -> int:
    return len(_WORD.findall(text or ""))


def require_words(text: str | None, minimum: int, what: str) -> str:
    text = (text or "").strip()
    n = word_count(text)
    if n < minimum:
        raise ValueError(f"{what} must be at least {minimum} words (you have {n}).")
    return text
