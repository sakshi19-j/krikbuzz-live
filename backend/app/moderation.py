import os
import re
import unicodedata

DEFAULT_BLOCKLIST = ("free money", "click my link", "buy followers")


def is_blocklisted(text: str) -> bool:
    configured = os.getenv("CHAT_BLOCKLIST")
    phrases = (
        tuple(phrase.strip() for phrase in configured.split(",") if phrase.strip())
        if configured is not None
        else DEFAULT_BLOCKLIST
    )
    normalized_text = _normalize(text)
    return any(_normalize(phrase) in normalized_text for phrase in phrases)


def _normalize(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", normalized)).strip()
