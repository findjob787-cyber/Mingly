"""Detects the language/script of a message so AI suggestions reply in it
(Hindi -> Hindi, Hinglish -> Hinglish, Tamil -> Tamil ...)."""

_HINGLISH_WORDS = {
    "kaise", "kaisi", "kya", "hai", "hi", "ho", "hain", "nahi", "haan", "acha", "achha", "accha",
    "kyu", "kyun", "tum", "aap", "main", "mera", "meri", "yaar", "bhai", "batao", "sunao", "theek",
    "thik", "kar", "raha", "rahi", "kuch", "bahut", "bohot", "abhi", "kab", "kahan", "kidhar",
    "hoon", "hu", "tha", "thi", "kaha", "kyon", "mujhe", "tujhe", "tumhe", "tumhara", "tumhari", "apna", "apni",
    "karo", "karna", "chalo", "milte", "milna", "pyaar", "pyar", "dil", "accha", "bilkul", "zaroor", "jaldi",
    "aaj", "kal", "subah", "raat", "khana", "kha", "liya", "diya", "gaya", "gayi", "wala", "wali", "matlab",
    "samajh", "pata", "lagta", "lagti", "sach", "suno", "dekho", "jaan", "baat", "baatein", "kitna", "kitni",
}
_ENGLISH_HINTS = {"the", "and", "you", "are", "is", "what", "how", "your", "with", "for", "that", "this", "have",
                  "was", "do", "doing", "going", "want", "like", "love", "about", "would", "can", "will", "my", "me"}

_SCRIPTS = [
    ("ऀ", "ॿ", "Hindi written in Devanagari script (e.g. \"मैं ठीक हूँ, तुम बताओ?\")"),
    ("਀", "੿", "Punjabi in Gurmukhi script"),
    ("઀", "૿", "Gujarati in Gujarati script"),
    ("ঀ", "৿", "Bengali in Bengali script"),
    ("஀", "௿", "Tamil in Tamil script"),
    ("ఀ", "౿", "Telugu in Telugu script"),
    ("ಀ", "೿", "Kannada in Kannada script"),
    ("ഀ", "ൿ", "Malayalam in Malayalam script"),
    ("଀", "୿", "Odia in Odia script"),
    ("؀", "ۿ", "Urdu in Urdu (Arabic) script"),
]


def detect(text: str) -> str | None:
    """A language key for one message, or None when it can't tell
    ("ok", "haha", emoji only...). Neutral messages never decide the language."""
    for lo, hi, name in _SCRIPTS:
        if any(lo <= ch <= hi for ch in text):
            return name
    words = [w.strip("?!.,'\"").lower() for w in text.split()]
    words = [w for w in words if w.isalpha()]
    hing = sum(w in _HINGLISH_WORDS for w in words)
    eng = sum(w in _ENGLISH_HINTS for w in words)
    if hing and hing >= eng:
        return "Hinglish"
    if eng >= 1 and len(words) >= 2:
        return "English"
    return None


_NAMES = {"Hinglish": "Hinglish: Hindi written in English letters (e.g. \"main theek hoon, tum batao?\")",
          "English": "English"}


def conversation_language(messages: list[dict], user_id: str, window: int = 5) -> str | None:
    """The language of the chat, decided from the last `window` text messages
    (the user's own messages count double, since the suggestions are theirs to
    send). One stray message ("ok", an English word) can't flip it."""
    votes: dict[str, float] = {}
    recent = [m for m in messages if m.get("body")][-window:]
    for i, m in enumerate(recent):
        key = detect(m["body"])
        if key:
            weight = (2.0 if m.get("sender_id") == user_id else 1.0) + i * 0.01  # tie -> most recent
            votes[key] = votes.get(key, 0) + weight
    if not votes:
        return None
    best = max(votes, key=votes.get)
    return _NAMES.get(best, best)


def language_of(text: str) -> str:
    """The language/script of a message, as an instruction for the model.
    Script is detected exactly; Hinglish by common words."""
    for lo, hi, name in _SCRIPTS:
        if any(lo <= ch <= hi for ch in text):
            return name
    words = {w.strip("?!.,") for w in text.lower().split()}
    if words & _HINGLISH_WORDS:
        return "Hinglish: Hindi written in English letters (e.g. \"main theek hoon, tum batao?\")"
    return "the same language the user wrote in (English if it is English)"
