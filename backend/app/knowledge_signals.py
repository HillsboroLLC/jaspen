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

CONFIDENCE_FORMULA_VERSION = 1
MAX_SIGNALS = 8

_ID_SAFE = re.compile(r"[^a-z0-9_]+")


def conversation_fingerprint(chat_history) -> str:
    """Stable hash of the conversation's spoken turns (role + text)."""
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
    payload = json.dumps(turns, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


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


def build_record(signals, fingerprint: str, updated_at: str) -> dict:
    normalized = normalize_signals(signals)
    return {
        "signals": normalized,
        "confidence": signals_confidence(normalized),
        "confidence_version": CONFIDENCE_FORMULA_VERSION,
        "fingerprint": fingerprint,
        "updated_at": updated_at,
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
    return {
        "signals": record.get("signals") if isinstance(record.get("signals"), list) else [],
        "confidence": int(record.get("confidence") or 0),
    }
