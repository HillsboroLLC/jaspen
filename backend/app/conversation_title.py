"""The one title a conversation carries, everywhere it is shown.

The AI names the decision once, after the conversation has started. Until it
has, and whenever its name is unusable, code derives a title from the user's
first message. Every title is cleaned by code to at most MAX_TITLE_WORDS words
that end on a real word. Once the AI or the user has named the thread, the
title never changes on its own; only a rename (by the user, or Jaspen asked to
rename it) replaces it.

session["name_source"]:
  "auto" -- derived by code; the AI may replace it once.
  "ai"   -- named by the AI; stays until a rename.
  "user" -- chosen: renamed by the user, at the user's request, or named
            explicitly when the thread was started; never replaced.
"""

from __future__ import annotations

import re

MAX_TITLE_WORDS = 7
DEFAULT_TITLE = "Jaspen Intake"

SOURCE_AUTO = "auto"
SOURCE_AI = "ai"
SOURCE_USER = "user"

# Words a title must not end on: a title that stops here reads as cut off.
_TRAILING_WORDS = {
    "a", "an", "the", "and", "or", "but", "nor", "of", "to", "for", "with", "in",
    "on", "at", "by", "from", "into", "onto", "over", "via", "about", "between",
    "as", "if", "whether", "that", "which", "who", "whom", "whose", "than", "then",
    "is", "are", "was", "were", "be", "been", "being", "am", "do", "does", "did",
    "has", "have", "had", "will", "would", "should", "could", "can", "may", "might",
    "must", "my", "our", "your", "their", "its", "his", "her", "this", "these",
    "those", "vs", "versus", "it", "we", "i", "they", "so", "because", "while",
}

# Placeholders that are never a real name for a conversation.
_GENERIC_TITLES = {
    "", "jaspen intake", "untitled", "untitled idea", "untitled project",
    "untitled scorecard", "new conversation", "conversation", "new chat",
    "decision", "project", "idea", "initiative", "baseline", "baseline analysis",
}

# How people open a request; removing it leaves the subject of the decision.
_LEAD_IN = re.compile(
    r"^(?:"
    r"(?:i'?m|i am|we'?re|we are)\s+(?:questioning|wondering|thinking about|considering|"
    r"trying to (?:decide|figure out|work out|understand)|deciding|weighing|exploring|"
    r"evaluating|looking (?:at|into)|planning)\s*(?:whether|if|how|what|about)?"
    r"|(?:i|we)\s+(?:want|need|would like|'d like|plan|hope)\s+to"
    r"|(?:help me|can you help me|could you help me|please help me)\s*(?:decide|figure out|think through|with|to)?"
    r"|should (?:i|we)"
    r"|(?:goal|idea|question|decision)\s*[:\-–]"
    r")\s+",
    re.IGNORECASE,
)

_WS = re.compile(r"\s+")
_EDGE_PUNCT = " \t\"'`“”‘’*_#:;,.!?-–—()[]{}"


def _bare(word: str) -> str:
    return re.sub(r"[^a-z']", "", word.lower())


def clean_title(value) -> str:
    """At most MAX_TITLE_WORDS words, ending on a real word; '' if unusable."""
    text = _WS.sub(" ", str(value or "")).strip().strip(_EDGE_PUNCT)
    if not text:
        return ""
    words = [w for w in text.split(" ") if w.strip(_EDGE_PUNCT)]
    words = words[:MAX_TITLE_WORDS]
    while words and _bare(words[-1].strip(_EDGE_PUNCT)) in _TRAILING_WORDS:
        words.pop()
    title = " ".join(words).strip(_EDGE_PUNCT)
    if not title or title.lower() in _GENERIC_TITLES:
        return ""
    return title[0].upper() + title[1:]


def fallback_title(first_user_message) -> str:
    """Deterministic title from the user's first message."""
    text = _WS.sub(" ", str(first_user_message or "")).strip()
    sentence = re.split(r"(?<=[.!?])\s|\n", text, maxsplit=1)[0] if text else ""
    sentence = _LEAD_IN.sub("", sentence, count=1).strip()
    return clean_title(sentence) or clean_title(text) or DEFAULT_TITLE


def first_user_message(chat_history) -> str:
    for message in chat_history or []:
        if isinstance(message, dict) and str(message.get("role") or "").lower() == "user":
            text = str(message.get("content") or message.get("text") or "").strip()
            if text:
                return text
    return ""


def _is_derived_name(name: str, first_message: str) -> bool:
    """A stored name that code derived from the first message (older threads)."""
    normalized = _WS.sub(" ", name or "").strip().lower()
    if normalized in _GENERIC_TITLES:
        return True
    first = _WS.sub(" ", first_message or "").strip().lower()
    return bool(first) and first.startswith(normalized)


def name_source(session) -> str:
    """Who set this thread's name. Older threads carry no source: a name that
    is a cut of the first message was derived; anything else was chosen."""
    if not isinstance(session, dict):
        return SOURCE_AUTO
    source = str(session.get("name_source") or "").strip().lower()
    if source in (SOURCE_AUTO, SOURCE_AI, SOURCE_USER):
        return source
    first = first_user_message(session.get("chat_history"))
    return SOURCE_AUTO if _is_derived_name(str(session.get("name") or ""), first) else SOURCE_USER


def display_title(session) -> str:
    """The title every surface shows for this thread."""
    if not isinstance(session, dict):
        return DEFAULT_TITLE
    name = str(session.get("name") or "").strip()
    if name_source(session) == SOURCE_AUTO:
        cleaned = clean_title(name)
        derived = fallback_title(first_user_message(session.get("chat_history")))
        # Older threads stored a raw cut of the first message; show the
        # derived title for those instead of the cut.
        if not cleaned or _is_derived_name(name, first_user_message(session.get("chat_history"))):
            return derived
        return cleaned
    return name or DEFAULT_TITLE


def needs_ai_title(session) -> bool:
    return name_source(session) == SOURCE_AUTO


def apply_ai_title(session, candidate) -> bool:
    """Name the thread from the AI's title, once. Returns True if applied."""
    if not isinstance(session, dict) or not needs_ai_title(session):
        return False
    title = clean_title(candidate)
    if not title:
        return False
    session["name"] = title
    session["name_source"] = SOURCE_AI
    return True


def set_start_title(session, requested_name, first_message) -> str:
    """Title for a new thread: an explicit name is kept; else derived."""
    requested = clean_title(requested_name)
    session["name"] = requested or fallback_title(first_message)
    session["name_source"] = SOURCE_USER if requested else SOURCE_AUTO
    return session["name"]


def set_user_title(session, name) -> None:
    session["name"] = name
    session["name_source"] = SOURCE_USER
