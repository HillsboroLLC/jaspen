"""Reusable AI reply patterns from real Jaspen failures, for regression tests.

Each pattern reproduces how a real provider reply went wrong. The content is
synthetic: the shapes come from staging logs and investigations, never from
customer messages.

Patterns (``PATTERNS``), each a function of a JSON-able payload:

* ``complete``        well-formed compact JSON.
* ``fenced``          JSON inside a markdown code fence (models add these).
* ``long_structured`` complete but pretty-printed and long: the Dec 5 2026
                      Insights reply ran to 150 lines (~7,700 characters) for
                      seven signals, past a 2,000-token cap.
* ``truncated``       cut off mid-string at the output-token cap ("Unterminated
                      string", Insights, Dec 5 2026).
* ``unquoted_key``    malformed JSON ("Expecting property name enclosed in
                      double quotes", Insights, Dec 5 2026).
* ``non_object``      valid JSON that is not an object.

``scripted_text_operation(*replies)`` replaces ``execute_customer_text_operation``
with a recorder that returns the replies in order; a reply that is an
``Exception`` is raised instead (provider, credit or persistence failures).

Cut-off tool calls (``stop_reason == "max_tokens"``) are scripted at the tool
loop with ``tests.journeys.test_turn_project_tools._response``; see
``tests/journeys/test_free_session_blockers.py``.
"""

import json

# Synthetic decision evidence in the shape of the Dec 5 2026 health insurance
# conversation (seven captured signals with exact quotes). Not customer data.
HEALTH_INSURANCE_EVIDENCE = (
    "I'm 40, in stable health, with one dependent who only needs routine care. "
    "My employer plan costs me $140 per month. I average about $1,800 a year out of pocket. "
    "No hospital stays or emergencies in the last five years. "
    "I keep $7,000 set aside only for medical costs. My job and income are stable."
)
HEALTH_INSURANCE_SIGNALS = [
    {"id": "user_health", "label": "Your age and baseline health", "captured": True,
     "value_summary": "40, stable health", "evidence_quote": "I'm 40, in stable health", "scope": "decision"},
    {"id": "dependent", "label": "Dependent health profile", "captured": True,
     "value_summary": "Routine care only", "evidence_quote": "one dependent who only needs routine care",
     "scope": "decision"},
    {"id": "premium", "label": "Employee premium contribution", "captured": True,
     "value_summary": "$140 per month", "evidence_quote": "My employer plan costs me $140 per month",
     "scope": "option"},
    {"id": "out_of_pocket", "label": "Historical out-of-pocket costs", "captured": True,
     "value_summary": "About $1,800 a year", "evidence_quote": "about $1,800 a year out of pocket",
     "scope": "decision"},
    {"id": "emergencies", "label": "Hospitalization or emergency history", "captured": True,
     "value_summary": "None in five years", "evidence_quote": "No hospital stays or emergencies in the last five years",
     "scope": "decision"},
    {"id": "reserve", "label": "Dedicated healthcare fund", "captured": True,
     "value_summary": "$7,000", "evidence_quote": "I keep $7,000 set aside only for medical costs",
     "scope": "decision"},
    {"id": "income", "label": "Employment and income stability", "captured": True,
     "value_summary": "Stable", "evidence_quote": "My job and income are stable", "scope": "decision"},
]


# Synthetic first-turn reply with a rubric-dependent choice and no rubric tool call.
UNSAVED_RUBRIC_REPLY = (
    "I propose a rubric balancing margin, reliability and cash flow. Does it fit?\n"
    '[[choice]]\n{"question":"How should we continue?","options":'
    '[{"label":"Use this rubric and score all options"},{"label":"Adjust the rubric first"},'
    '{"label":"Answer one question first"}],"allow_text":true,"allow_multi":false}\n[[/choice]]'
)


def complete(payload):
    return json.dumps(payload)


def fenced(payload):
    return "```json\n" + json.dumps(payload, indent=2) + "\n```"


def long_structured(payload):
    """Pretty-printed, with a long rationale per item, as models write when unconstrained."""
    expanded = json.loads(json.dumps(payload))
    for item in expanded.get("signals", []) if isinstance(expanded, dict) else []:
        item.setdefault("rationale", "This matters because " + "it changes the expected cost and risk. " * 6)
    return json.dumps(expanded, indent=4)


def truncated(payload):
    """Cut off inside a string value, the way a reply ends at the output-token cap."""
    text = json.dumps(payload, indent=2)
    cut = text.find('"evidence_quote": "') if '"evidence_quote": "' in text else len(text) // 2
    return text[:cut + len('"evidence_quote": "') + 12]


def unquoted_key(payload):
    text = json.dumps(payload)
    return text.replace('"label":', "label:", 1) if '"label":' in text else text[:-1] + ", oops: 1}"


def non_object(payload):
    return json.dumps(list(payload.values()) if isinstance(payload, dict) else [payload])


PATTERNS = {
    "complete": complete,
    "fenced": fenced,
    "long_structured": long_structured,
    "truncated": truncated,
    "unquoted_key": unquoted_key,
    "non_object": non_object,
}
READABLE = ("complete", "fenced", "long_structured")
UNREADABLE = ("truncated", "unquoted_key", "non_object")


def scripted_text_operation(*replies):
    """A stand-in for ``execute_customer_text_operation`` returning ``replies`` in order.

    The returned function records each call's keyword arguments in ``.calls``.
    The last reply repeats if more calls are made than replies given.
    """
    calls = []

    def operation(*_args, **kwargs):
        calls.append(kwargs)
        reply = replies[min(len(calls), len(replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply, {}, None

    operation.calls = calls
    return operation
