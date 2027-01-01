"""What Jaspen knows about a conversation, and how confident that makes it.

The AI judges which facts matter for this decision and which of them the
conversation has already supplied (the signals). Code owns the number: the
confidence is computed from those signals with one formula, so the same
signals always give the same confidence. The model is never asked for a
confidence value.

Signals are re-extracted only when the conversation changes. The fingerprint
of the conversation they were computed from is stored with them, so a reload
or a repeated refresh of an unchanged conversation reuses what is saved.
"""

from __future__ import annotations

import hashlib
import json
import re

from .evidence_references import bounded_documents, conversation_documents, document_reference

CONFIDENCE_FORMULA_VERSION = 1
MAX_SIGNALS = 8
EARLY_CONTEXT_CHARS = 800
RECENT_CONTEXT_CHARS = 4400

_ID_SAFE = re.compile(r"[^a-z0-9_]+")


def conversation_fingerprint(chat_history, *, include_documents=True) -> str:
    """Stable hash of spoken turns and unique document evidence."""
    turns = []
    for message in chat_history or []:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "").strip().lower()
        if role not in ("user", "assistant"):
            continue
        text = str(message.get("content") or message.get("text") or "").strip()
        if not text:
            continue
        turns.append([role, text])
    documents = conversation_documents(chat_history) if include_documents else []
    if documents:
        turns.append(["documents", documents])
    payload = json.dumps(turns, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def saved_history_match(record, history):
    """Match the saved prefix, including legacy records made before document evidence."""
    covered = record.get("history_length")
    if not isinstance(covered, int) or not 0 <= covered <= len(history):
        return None
    prefix = history[:covered]
    if record.get("fingerprint") == conversation_fingerprint(prefix):
        return "current"
    if not record.get("document_fingerprint") and record.get("fingerprint") == conversation_fingerprint(prefix, include_documents=False):
        return "legacy"
    return None


def evidence_window(chat_history, *, covered=None, new_documents=False):
    earlier, recent = bounded_documents(chat_history, covered=0 if new_documents else covered or 0)
    if covered is None:
        return [*_typed_evidence_window(chat_history), *recent]
    return [*_typed_evidence_window(chat_history[:covered]), *earlier], [*_typed_evidence_window(chat_history[covered:]), *recent]


def _typed_evidence_window(chat_history):
    """Keep the initial decision and the latest user evidence within a fixed budget."""
    user_turns = [
        str(message.get("content") or message.get("text") or "").strip()
        for message in chat_history
        if isinstance(message, dict) and message.get("role") == "user"
    ]
    user_turns = [text for text in user_turns if text]
    if sum(len(text) + 1 for text in user_turns) <= EARLY_CONTEXT_CHARS + RECENT_CONTEXT_CHARS:
        return user_turns
    recent = []
    remaining = RECENT_CONTEXT_CHARS
    for text in reversed(user_turns):
        if remaining <= 0:
            break
        recent.append(text[-remaining:])
        remaining -= len(text) + 1
    return [user_turns[0][:EARLY_CONTEXT_CHARS], *reversed(recent)]


def _supported_quote(quote, evidence):
    quote = str(quote or "").strip().casefold()
    return len(quote) >= 4 and any(quote in text.casefold() for text in evidence if isinstance(text, str))


def _document_quote(quote, evidence):
    quote = str(quote or "").strip()
    if len(quote) < 4:
        return None
    return document_reference(quote, [doc for doc in evidence if isinstance(doc, dict)], min_chars=4)


def merge_signals(previous, extracted, *, evidence, new_evidence):
    """Apply evidence-backed changes while retaining stable signal identities."""
    prior = {signal["id"]: signal for signal in normalize_signals(previous)}
    updates = extracted.get("signals")
    if not isinstance(updates, list) or (updates and not normalize_signals(updates)):
        return None
    if _supported_quote(extracted.get("decision_change_quote"), new_evidence):
        prior.clear()
    for raw in updates[:MAX_SIGNALS]:
        normalized = normalize_signals([raw])
        if not normalized:
            continue
        signal = normalized[0]
        key = signal["id"]
        existing = prior.get(key)
        quote = raw.get("evidence_quote")
        typed_support = _supported_quote(quote, evidence)
        new_document = _document_quote(quote, new_evidence)
        document = new_document or _document_quote(quote, evidence)
        supported = typed_support or document
        if typed_support and not (existing and existing.get("source") == "user_stated" and new_document):
            document = None
        if existing and existing["captured"]:
            # Omission, rewording and unsupported claims cannot erase saved evidence.
            if not (_supported_quote(quote, new_evidence) or new_document):
                continue
            if not signal["captured"] and raw.get("retracted") is not True:
                continue
        if signal["captured"]:
            if not supported:
                continue
            signal["source"] = "verified" if document else "user_stated"
            if document:
                signal["filename"] = document["locator"]["filename"]
                signal["source_id"] = document["locator"]["attachment_id"]
            if raw.get("scope") == "decision" or (document and existing and existing.get("scope") == "decision" and raw.get("scope") is None):
                signal["scope"] = "decision"
                signal["evidence_quote"] = document["excerpt"] if document else str(raw["evidence_quote"]).strip()
        prior[key] = signal
    return list(prior.values())[:MAX_SIGNALS]


def normalize_signals(raw) -> list[dict]:
    """Keep well-formed signals only, with unique ids, capped at MAX_SIGNALS."""
    signals: list[dict] = []
    seen: set[str] = set()
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        if not label:
            continue
        signal_id = _ID_SAFE.sub("_", str(item.get("id") or label).strip().lower()).strip("_")
        if not signal_id or signal_id in seen:
            continue
        seen.add(signal_id)
        captured = item.get("captured") is True
        signal = {"id": signal_id, "label": label[:80], "captured": captured}
        if captured:
            if item.get("source") in ("user_stated", "verified"):
                signal["source"] = item["source"]
            quote = str(item.get("evidence_quote") or "").strip()
            if quote and item.get("scope") == "decision" and signal.get("source") in ("user_stated", "verified"):
                signal["scope"] = "decision"
                signal["evidence_quote"] = quote
            if signal.get("source") == "verified":
                for key in ("filename", "source_id"):
                    if item.get(key):
                        signal[key] = item[key]
            summary = str(item.get("value_summary") or "").strip()
            if summary:
                signal["value_summary"] = summary[:240]
        else:
            hint = str(item.get("hint") or "").strip()
            if hint:
                signal["hint"] = hint[:240]
        signals.append(signal)
        if len(signals) >= MAX_SIGNALS:
            break
    return signals


def signals_confidence(signals) -> int:
    """Share of the facts that matter which the conversation has captured."""
    items = [s for s in signals or [] if isinstance(s, dict)]
    if not items:
        return 0
    captured = sum(1 for s in items if s.get("captured") is True)
    return int(round(100 * captured / len(items)))


def build_record(signals, fingerprint: str, updated_at: str, *, history_length=None) -> dict:
    normalized = normalize_signals(signals)
    return {
        "signals": normalized,
        "confidence": signals_confidence(normalized),
        "confidence_version": CONFIDENCE_FORMULA_VERSION,
        "fingerprint": fingerprint,
        "updated_at": updated_at,
        "history_length": history_length,
    }


def saved_record(session) -> dict | None:
    """The thread's saved signals with the confidence computed by code.

    Records saved before the formula existed carry a model-written confidence;
    it is recomputed from their signals so every surface shows the same number.
    """
    saved = session.get("knowledge_signals") if isinstance(session, dict) else None
    if not isinstance(saved, dict) or not isinstance(saved.get("signals"), list):
        return None
    signals = normalize_signals(saved.get("signals"))
    return {
        **saved,
        "signals": signals,
        "confidence": signals_confidence(signals),
        "confidence_version": CONFIDENCE_FORMULA_VERSION,
    }


def public_payload(record) -> dict:
    record = record if isinstance(record, dict) else {}
    signals = record.get("signals")
    return {
        "signals": [
            {key: value for key, value in signal.items() if key not in {"scope", "evidence_quote"}}
            for signal in (signals if isinstance(signals, list) else []) if isinstance(signal, dict)
        ],
        "confidence": int(record.get("confidence") or 0),
    }
