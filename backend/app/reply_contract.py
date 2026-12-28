"""Structured declarations that accompany the conversational model's own words."""

import json

from .decision_capture import CHOICE_CLOSE, CHOICE_OPEN

FINISH_REPLY = "finish_reply"
FINISH_REPLY_TOOL = {
    "name": FINISH_REPLY,
    "description": "Finish the reply accompanying your visible text.",
    "input_schema": {
        "type": "object",
        "properties": {
            "question": {"type": "string"},
            "options": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string"},
                        "description": {"type": "string"},
                        "exclusive": {"type": "boolean"},
                    },
                    "required": ["label"],
                    "additionalProperties": False,
                },
            },
            "allow_text": {"type": "boolean"},
            "allow_multi": {"type": "boolean"},
            "rubric_requirement": {"type": "string", "enum": ["new", "existing", "none"]},
            "needs_criteria": {"type": "boolean"},
            "figures": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "The figure as written in the reply."},
                        "source": {"type": "string", "enum": ["user", "saved", "calculated", "not_a_claim"]},
                        "quote": {"type": "string"},
                        "reference": {"type": "string"},
                        "formula": {"type": "string"},
                    },
                    "required": ["text", "source"],
                },
            },
        },
        "required": ["question", "options", "allow_text", "allow_multi", "rubric_requirement",
                     "needs_criteria", "figures"],
        "additionalProperties": False,
    },
}


def choice_block(declaration):
    """Serialize only the fields understood by the existing choice-card readers."""
    options = []
    raw_options = declaration.get("options")
    for option in raw_options if isinstance(raw_options, list) else []:
        if not isinstance(option, dict) or not isinstance(option.get("label"), str) or not option["label"].strip():
            continue
        item = {"label": option["label"]}
        if isinstance(option.get("description"), str):
            item["description"] = option["description"]
        if option.get("exclusive") is True:
            item["exclusive"] = True
        options.append(item)
    if not options:
        return ""
    payload = {
        "question": declaration.get("question") if isinstance(declaration.get("question"), str) else "",
        "options": options,
        "allow_text": declaration.get("allow_text") is not False,
        "allow_multi": declaration.get("allow_multi") is True,
    }
    return CHOICE_OPEN + "\n" + json.dumps(payload, ensure_ascii=False) + "\n" + CHOICE_CLOSE
