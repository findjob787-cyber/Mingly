"""
AI Wingman - helps REAL users talk to their REAL matches (Gemini).

  - reply_suggestions: 3 short replies (friendly / funny / flirty) to the
    latest message, using the recent conversation.
  - icebreakers: 5 first-message ideas from both profiles.
  - bio_draft: a 20-60 word bio draft from the user's own profile.

Everything is a *suggestion* the user can edit before sending - the AI never
messages anyone on its own and never pretends to be a person.

Privacy: only what's needed is sent (first names, interests, last 12
messages). No phone, email, location or photos ever leave the server.
"""
import asyncio
import json
import logging
import urllib.error
import urllib.request

from src.config import get_settings
from src.core.exceptions import AppError
from src.database.kv import kv

settings = get_settings()
log = logging.getLogger("mingly.ai")

API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

STYLE = """You are "Wingman", a writing helper inside the Mingly dating app. You write
SUGGESTIONS that a real user may send to their real match. You never talk to the
match yourself and never claim to be a person.

How the suggestions must sound:
- Like a real person texting on WhatsApp: short, casual, everyday words.
- Match the language the conversation uses (English, Hindi, Hinglish like
  "haha acha, kaise ho?", or any other) and its mood.
- An emoji only when it fits. No "Sure!", "Absolutely!", no formal tone.
- Understand slang, short forms and typos. React to emotion: excitement ->
  share it, sadness -> empathy, jokes -> play along.
- Max one question per suggestion. Never pushy, never sexual, never
  pressure to reply or meet. Respect boundaries.
- Never invent facts about either person; only use what is given.
Return ONLY valid JSON, no markdown."""


def configured() -> bool:
    return bool(settings.gemini_api_key)


# Fixed in code on purpose (GEMINI_MODEL env is ignored). Tried in order;
# any failure (503 overload, 404 unknown model, timeout...) moves to the next.
MODELS = (
    "gemini-3.1-flash-lite-preview",
    "gemini-3-flash-preview",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
)
_RETRYABLE = {429, 500, 502, 503, 504}


def _call_sync(system: str, prompt: str, max_tokens: int) -> str:
    import time
    last_exc: Exception | None = None
    for model in MODELS:
        for attempt in range(2):
            try:
                return _call_model(model, system, prompt, max_tokens)
            except urllib.error.HTTPError as exc:
                last_exc = exc
                log.warning("Gemini %s HTTP %s (attempt %d)", model, exc.code, attempt + 1)
                if exc.code not in _RETRYABLE:
                    break  # e.g. 404 model not found -> next model, no retry
                time.sleep(0.6 * (attempt + 1))
            except Exception as exc:  # noqa: BLE001 - timeouts, bad JSON, etc.
                last_exc = exc
                log.warning("Gemini %s failed: %s: %s", model, type(exc).__name__, exc)
                break
    assert last_exc is not None
    raise last_exc


def _call_model(model: str, system: str, prompt: str, max_tokens: int) -> str:
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.95, "maxOutputTokens": max_tokens, "responseMimeType": "application/json"},
    }
    req = urllib.request.Request(
        API.format(model=model),
        data=json.dumps(body).encode(),
        method="POST",
        # Key in a header, never in the URL (URLs end up in logs).
        headers={"Content-Type": "application/json", "x-goog-api-key": settings.gemini_api_key},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode())
    return data["candidates"][0]["content"]["parts"][0]["text"]


async def _generate(prompt: str, max_tokens: int = 400) -> dict:
    if not configured():
        raise AppError(503, "AI_UNAVAILABLE", "Wingman isn't available right now. Please try again later.")
    try:
        raw = await asyncio.to_thread(_call_sync, STYLE, prompt, max_tokens)
        return json.loads(raw)
    except urllib.error.HTTPError as exc:
        log.error("Gemini HTTP %s: %s", exc.code, exc.read()[:300])
    except Exception as exc:  # noqa: BLE001
        log.error("Gemini call failed: %s: %s", type(exc).__name__, exc)
    raise AppError(503, "AI_UNAVAILABLE", "Wingman couldn't think of anything just now. Please try again.")


async def generate_with_system(system: str, prompt: str, max_tokens: int = 300) -> dict | None:
    """Like _generate but with a caller-supplied system prompt. Returns None
    (instead of raising) when the model is unavailable, so callers can fall
    back to something canned."""
    if not configured():
        return None
    try:
        raw = await asyncio.to_thread(_call_sync, system, prompt, max_tokens)
        return json.loads(raw)
    except urllib.error.HTTPError as exc:
        log.error("Gemini HTTP %s: %s", exc.code, exc.read()[:300])
    except Exception as exc:  # noqa: BLE001
        log.error("Gemini call failed: %s: %s", type(exc).__name__, exc)
    return None


async def _rate_limit(user_id: str, kind: str, per_day: int) -> None:
    from datetime import datetime, timezone

    key = f"ai:{kind}:{user_id}:{datetime.now(timezone.utc):%Y%m%d}"
    n = await kv.incr(key)
    if n == 1:
        await kv.expire(key, 60 * 60 * 26)
    if n > per_day:
        raise AppError(429, "AI_LIMIT", "You've used Wingman a lot today. It refills tomorrow.")


def _profile_brief(card: dict) -> str:
    parts = [f"name: {(card.get('display_name') or 'them').split(' ')[0]}"]
    if card.get("age"):
        parts.append(f"age: {card['age']}")
    for key in ("intention", "work", "education", "language"):
        if card.get(key):
            parts.append(f"{key}: {card[key]}")
    if card.get("interests"):
        parts.append("interests: " + ", ".join(card["interests"][:8]))
    if card.get("bio"):
        parts.append("bio: " + card["bio"][:300])
    for p in (card.get("prompts") or [])[:3]:
        parts.append(f"prompt '{p['question']}': {p['answer'][:150]}")
    return "; ".join(parts)


def _clean(items, n: int, max_words: int = 30) -> list[str]:
    out = []
    for it in items or []:
        text = str(it.get("text") if isinstance(it, dict) else it).strip().strip('"')
        if text and len(text.split()) <= max_words and text not in out:
            out.append(text)
    return out[:n]


def _reply_language(messages: list[dict], user_id: str) -> str:
    from src.modules.ai.language import conversation_language

    lang = conversation_language(messages, user_id)
    if not lang:
        return "match the language of the conversation (English if unclear)."
    return (f"this conversation is in {lang}. Write ALL 3 suggestions in {lang} only, in that same script - "
            "never switch language, even if the latest message is short or in English.")


async def reply_suggestions(user_id: str, me_card: dict, partner_card: dict, messages: list[dict]) -> list[dict]:
    await _rate_limit(user_id, "reply", 60)
    convo = "\n".join(
        f"{'ME' if m['sender_id'] == user_id else 'MATCH'}: {m['body'][:300]}"
        for m in messages[-12:] if m.get("body")
    ) or "(no messages yet)"
    prompt = f"""ME (the user you help): {_profile_brief(me_card)}
MATCH: {_profile_brief(partner_card)}

Recent chat (oldest first):
{convo}

LANGUAGE: {_reply_language(messages, user_id)}

Write 3 different replies ME could send next to MATCH's latest message: one friendly,
one funny, one lightly flirty (keep it sweet; if the mood is sad/serious make all three
kind instead). Each 1-30 words, max 2 short lines.
JSON: {{"suggestions":[{{"style":"friendly","text":"..."}},{{"style":"funny","text":"..."}},{{"style":"flirty","text":"..."}}]}}"""
    data = await _generate(prompt)
    raw = data.get("suggestions") or []
    texts = _clean(raw, 3)
    styles = [s.get("style", "") if isinstance(s, dict) else "" for s in raw]
    return [{"style": (styles[i] if i < len(styles) else "") or "reply", "text": t} for i, t in enumerate(texts)]


async def icebreakers(user_id: str, me_card: dict, partner_card: dict) -> list[str]:
    await _rate_limit(user_id, "ice", 30)
    prompt = f"""ME: {_profile_brief(me_card)}
MATCH: {_profile_brief(partner_card)}

Write 5 different first messages ME could send MATCH, based on MATCH's real interests,
bio or prompts (or shared interests). No plain "hi/hey". Mix friendly, funny and curious.
Each under 20 words.
JSON: {{"icebreakers":["...","...","...","...","..."]}}"""
    data = await _generate(prompt)
    return _clean(data.get("icebreakers"), 5, max_words=20)


_BIO_STYLES = ("warm", "fun", "simple")


def _fallback_bios(card: dict) -> list[dict]:
    """Profile-based drafts used when the AI is unavailable, so the bio
    task always works and every user still gets bios built from their own
    details."""
    first = (card.get("display_name") or "").split(" ")[0] or "me"
    interests = card.get("interests") or []
    likes = ", ".join(interests[:3]) if interests else "good food, music and long walks"
    work = card.get("work")
    city = card.get("city")
    goal = (card.get("intention") or "something real").lower()
    values = ", ".join((card.get("values") or [])[:2]).lower() or "honesty and kindness"
    place = f" in {city}" if city else ""
    job = f"I work as {work}, but " if work else ""
    return [
        {"style": "warm", "text": f"Hi, I'm {first}{place}. {job}outside of work you'll find me into {likes}. "
                                  f"I value {values} and I'm here for {goal}. If you enjoy easy conversations "
                                  "that turn into great plans, say hi and tell me about your favourite weekend."},
        {"style": "fun", "text": f"Professional overthinker, part-time fan of {likes}. {job}I promise my playlists "
                                 f"are better than my jokes. Looking for {goal} with someone who laughs easily. "
                                 "Bonus points if you can recommend a place I haven't tried yet."},
        {"style": "simple", "text": f"{first}{place}. I like {likes} and people who are kind and curious. "
                                    f"I'm looking for {goal}, nothing complicated. Message me with your best "
                                    "travel story or the last thing that made you smile."},
    ]


async def bio_options(user_id: str, me_card: dict, current_bio: str | None) -> list[dict]:
    """Three different bio drafts (warm / fun / simple) written from THIS
    user's profile - so two users never get the same bio."""
    await _rate_limit(user_id, "bio", 10)
    if configured():
        prompt = f"""Profile: {_profile_brief(me_card)}
Current bio: {current_bio or '(empty)'}

Analyse this person's profile and write 3 different dating-profile bios in first person,
each 25-60 words, using only the facts given (no invented jobs, places or hobbies):
1. warm  - sincere and friendly
2. fun   - playful, light humour
3. simple - short, clear, confident
Simple everyday words, max one emoji each, each ends with a light hook that invites a message.
Write in the language of the current bio if it has one, otherwise English.
JSON: {{"bios":[{{"style":"warm","text":"..."}},{{"style":"fun","text":"..."}},{{"style":"simple","text":"..."}}]}}"""
        data = await generate_with_system(STYLE, prompt, max_tokens=1600)  # 3 bios: room so JSON is never cut off
        out = []
        for i, item in enumerate((data or {}).get("bios") or []):
            text = str(item.get("text") if isinstance(item, dict) else item).strip().strip('"')
            if len(text.split()) >= 20:
                style = (item.get("style") if isinstance(item, dict) else None) or _BIO_STYLES[min(i, 2)]
                out.append({"style": str(style)[:12], "text": text[:900]})
        if out:
            return out[:3]
    return _fallback_bios(me_card)


async def bio_draft(user_id: str, me_card: dict, current_bio: str | None) -> str:
    await _rate_limit(user_id, "bio", 10)
    prompt = f"""Profile: {_profile_brief(me_card)}
Current bio: {current_bio or '(empty)'}

Write a warm, genuine dating-profile bio in first person for this user, 25-60 words,
using only the facts given (improve the current bio if there is one). Simple words,
one emoji max, end with a light hook that invites a message.
JSON: {{"bio":"..."}}"""
    data = await _generate(prompt, max_tokens=300)
    bio = str(data.get("bio", "")).strip()
    if len(bio.split()) < 20:
        raise AppError(503, "AI_UNAVAILABLE", "Wingman couldn't write a good bio this time. Please try again.")
    return bio[:900]


async def autocorrect_label(text: str) -> str:
    """Fixes spelling/capitalisation of a short label someone typed (e.g. an
    event type "kity partyy" -> "Kitty Party"). Never fails: without AI, or on
    any AI error, it returns a tidied version of what was typed."""
    import re

    clean = re.sub(r"\s+", " ", (text or "").strip())[:60]
    tidy = clean.title() if clean.islower() or clean.isupper() else clean
    if not clean or not configured():
        return tidy
    try:
        raw = await asyncio.wait_for(asyncio.to_thread(_call_sync, "You fix typos.", f"""Fix the spelling and capitalisation of this short event type a user typed.
Keep the meaning and the language (Hinglish/Hindi stays as it is), 1-4 words, Title Case, no emoji, no quotes.
Text: {clean}
JSON: {{"text": "..."}}""", 40), timeout=6)
        fixed = str(json.loads(raw).get("text") or "").strip().strip('"')[:60]
        return fixed or tidy
    except Exception:  # noqa: BLE001 - autocorrect is best-effort
        return tidy
