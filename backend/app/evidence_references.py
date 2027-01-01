# backend/app/evidence_references.py
#
# Evidence references: the record of WHICH input supported a judgment.
#
# Until this existed, scoring retained only a channel ("conversation") and the
# model's own reasoning. That let Jaspen say "this rests on thin evidence" but
# never "here is the evidence, and here is where it came from", which is the
# question "how much of your direction is backed by evidence?" invites. A
# percentage nobody can drill into is a claim, not an audit trail.
#
# THE RULE THAT MAKES THIS PROVENANCE RATHER THAN A BETTER LABEL
#
# A model may PROPOSE that a passage supported its judgment. Nothing here
# trusts that proposal. Every reference is verified against the actual source
# text before it is stored, and an excerpt that cannot be located is discarded
# rather than recorded. So a stored reference means: this text demonstrably
# exists in the input, at these offsets, and the scoring pass named it.
#
# That distinction is the whole point. An unverified quote is exactly the
# fluent, confident, unsupported artifact the product exists to expose, and
# storing one under the word "evidence" would be worse than storing nothing.
#
# WHAT IS STORED, AND WHY IT IS A SNAPSHOT RATHER THAN A POINTER
#
# Every reference carries `excerpt`: the verbatim text Jaspen actually
# evaluated, taken from the SOURCE and not from the model's restatement of it.
# A pointer alone is not enough, because sources change. A NetSuite figure read
# in August may differ in October, and a Decision Record that says "see NetSuite
# field X" would then silently describe a decision nobody made. The record must
# preserve what was seen at the time it was seen.
#
# THREE PATHS, ONE SHAPE
#
# The schema is common across all three from the start, so adding attachment
# and connector capture later cannot force a migration of what conversation
# capture already wrote:
#
#   conversation   message index, role, and character offsets into that message
#   attachment     attachment id, filename, and a location inside it
#   connector      system, object, record, field, and retrieval time
#
# Conversation and attachment capture share this schema. Connector references
# are typed for future integration.

import re
import hashlib
import json
import uuid
from datetime import datetime

CONVERSATION = "conversation"
ATTACHMENT = "attachment"
CONNECTOR = "connector"

EVIDENCE_KINDS = (CONVERSATION, ATTACHMENT, CONNECTOR)

# Below this, an "excerpt" is too short to identify anything. Three or four
# characters will match somewhere in almost any conversation, which would
# produce references that verify successfully and mean nothing.
MIN_EXCERPT_CHARS = 12

# Above this, the model is quoting a wall of text rather than the passage it
# used, which makes the reference useless to a reader trying to see the basis.
MAX_EXCERPT_CHARS = 600
MAX_DOCUMENT_TEXT_CHARS = 20_000
REPLAY_UPLOAD_EXCERPT_CHARS = 4_000

# How many references one criterion may carry. A judgment resting on more than
# a handful of passages is not being evidenced, it is being justified.
MAX_REFERENCES_PER_CRITERION = 5

# A verified quote can establish either support or a gap. Both belong in the
# record, but only the former may increase the published evidence-coverage
# percentage. Otherwise statements such as "I have no data" perversely make a
# decision look better evidenced merely because the model quoted them exactly.
_GAP_PATTERNS = (
    r"\b(?:i|we)\s+(?:think|believe|assume|expect|guess|hope)\b",
    r"\b(?:assuming|assumption|gut\s+feel|my\s+gut|unknown|unverified|unvalidated|untested|unscoped)\b",
    r"\b(?:have|has|had|do|does|did)\s+not\b",
    r"\b(?:haven't|hasn't|hadn't|don't|doesn't|didn't)\b",
    r"\bno\s+(?:reliable\s+|actual\s+|supporting\s+|independent\s+)?(?:data|evidence|analysis|research|validation|test|testing|scope|estimate|plan|study|forecast|review|quote|pricing)\b",
    r"\bno\s+(?:[a-z-]+\s+){0,3}(?:study|forecast|review|analysis|estimate|plan)\b",
    r"\bnobody\s+(?:has\s+)?(?:checked|confirmed|validated|tested|scoped|estimated|reviewed|priced)\b",
)


def evidence_role(excerpt):
    """Classify a verified passage as affirmative support or an exposed gap.

    This is intentionally conservative and deterministic. It does not attempt
    sentiment analysis; it only catches explicit uncertainty and absence
    language that must never be counted as evidence *for* the decision case.
    """
    text = _text(excerpt).lower()
    if not text:
        return "gap"
    return "gap" if any(re.search(pattern, text) for pattern in _GAP_PATTERNS) else "support"


def reference_supports_decision(reference):
    if not isinstance(reference, dict):
        return False
    role = str(reference.get("evidence_role") or "").strip().lower()
    if role in {"support", "gap"}:
        return role == "support"
    return evidence_role(reference.get("excerpt")) == "support"


def _now():
    return datetime.utcnow().isoformat()


def _reference_id():
    return f"ev_{uuid.uuid4().hex[:12]}"


def _text(value):
    return str(value or "").strip()


def _normalize_for_match(text):
    """Collapse whitespace and case, and return an index map back to the source.

    Models reformat what they quote: they re-wrap lines, straighten quotes, and
    change spacing. Matching the raw strings would reject correct references for
    cosmetic reasons, which would quietly push the system back toward having no
    provenance at all.

    Returns (normalized, index_map) where index_map[i] is the offset in the
    original string that produced normalized[i]. The map is what lets a match
    found in normalized space be reported as real offsets into the source, so
    the stored excerpt is the SOURCE's wording and not the model's.
    """
    normalized = []
    index_map = []
    previous_was_space = False
    for index, char in enumerate(text):
        if char.isspace():
            if previous_was_space or not normalized:
                continue
            normalized.append(" ")
            index_map.append(index)
            previous_was_space = True
            continue
        normalized.append(char.lower())
        index_map.append(index)
        previous_was_space = False

    # A trailing collapsed space would let a match run past the real content.
    while normalized and normalized[-1] == " ":
        normalized.pop()
        index_map.pop()

    return "".join(normalized), index_map


# Document numbers must be cited in full, including attached units.
DOCUMENT_NUMBER = re.compile(r"[-+]?\d+(?:[,.]\d+)*(?:%|(?:mm|bn|tn|[kmb])(?![a-z]))?", re.I)


def locate_excerpt(excerpt, source, *, min_chars=MIN_EXCERPT_CHARS, whole_numbers=False):
    """Find `excerpt` inside `source`, tolerating reformatting.

    Returns (start, end, verbatim) with offsets into the ORIGINAL source and
    the source's own wording, or None when the passage is not present.

    Returning None is the important case: it means the model quoted something
    that is not in the input, and the caller must discard the reference rather
    than record an unverifiable one.
    """
    excerpt = _text(excerpt)
    source = str(source or "")
    if not excerpt or not source:
        return None
    if not (min_chars <= len(excerpt) <= MAX_EXCERPT_CHARS):
        return None

    normalized_source, index_map = _normalize_for_match(source)
    normalized_excerpt, _ = _normalize_for_match(excerpt)
    if not normalized_excerpt:
        return None

    position = normalized_source.find(normalized_excerpt)
    number_spans = [match.span() for match in DOCUMENT_NUMBER.finditer(source)] if whole_numbers else []
    while position != -1:
        start = index_map[position]
        # Map the normalized match back to the original source offsets.
        end = index_map[position + len(normalized_excerpt) - 1] + 1
        if not any(left < start < right or left < end < right for left, right in number_spans):
            return start, end, source[start:end]
        position = normalized_source.find(normalized_excerpt, position + 1)
    return None


def _as_turns(source):
    """Accept either a chat history or the raw text the model was shown.

    Scoring is handed a description string rather than a transcript (see
    routes/strategy.py _generate_jaspen_scorecard), and that string is the only
    thing the model could have quoted from. Verifying against anything wider
    would let a reference cite text the scoring pass never saw, which is a
    quieter version of not verifying at all.
    """
    if isinstance(source, list):
        return source
    text = _text(source)
    return [{"role": "user", "content": text}] if text else []


def conversation_reference(excerpt, source, *, criterion=None):
    """A verified reference to a passage in the input, or None.

    Only user-authored turns are searchable. Assistant text is Jaspen's own
    output, and letting a judgment cite Jaspen back to itself would create a
    loop that looks like corroboration while adding no evidence at all. This
    mirrors the same rule the readiness engine applies when scoring input.
    """
    turns = _as_turns(source)
    for index, message in enumerate(turns):
        if not isinstance(message, dict):
            continue
        if str(message.get("role") or "").strip().lower() != "user":
            continue
        located = locate_excerpt(excerpt, message.get("content"))
        if not located:
            continue
        start, end, verbatim = located
        return {
            "id": _reference_id(),
            "kind": CONVERSATION,
            "criterion": criterion,
            "captured_at": _now(),
            # The SOURCE's wording, not the model's restatement of it.
            "excerpt": verbatim,
            "evidence_role": evidence_role(verbatim),
            "locator": {
                "message_index": index,
                "role": "user",
                "start": start,
                "end": end,
            },
        }
    return None


def attachment_reference(excerpt, *, attachment_id, filename,
                         location=None, criterion=None):
    """A reference into an uploaded document.

    `location` is the
    human-meaningful position inside the file: a page for a document, a sheet
    and cell for a spreadsheet. It is deliberately open-ended because those
    differ per format and pinning a shape now would be guessing.
    """
    excerpt = _text(excerpt)
    if not excerpt or not attachment_id:
        return None
    return {
        "id": _reference_id(),
        "kind": ATTACHMENT,
        "criterion": criterion,
        "captured_at": _now(),
        "excerpt": excerpt,
        "evidence_role": evidence_role(excerpt),
        "locator": {
            "attachment_id": str(attachment_id),
            "filename": _text(filename) or None,
            "location": location or None,
        },
    }


def connector_reference(observed_value, *, system, object_name=None,
                        record_id=None, field=None, retrieved_at=None,
                        criterion=None):
    """A reference to a value read from a connected system.

    CONNECTOR: not yet called from scoring. This is the path where the snapshot
    rule matters most. A connector value is the only evidence that can change
    after the decision was made, so `excerpt` holds the value as observed and
    `retrieved_at` records when it was true. A reference that only pointed at
    the field would let a Decision Record silently re-describe itself every
    time the underlying system moved, which would make the record worse than
    useless: it would look authoritative while no longer describing the
    decision anyone actually took.
    """
    observed = _text(observed_value)
    if not observed or not system:
        return None
    return {
        "id": _reference_id(),
        "kind": CONNECTOR,
        "criterion": criterion,
        "captured_at": _now(),
        "excerpt": observed,
        "evidence_role": evidence_role(observed),
        "locator": {
            "system": _text(system).lower(),
            "object": _text(object_name) or None,
            "record_id": _text(record_id) or None,
            "field": _text(field) or None,
            # When the value was true, which is not the same as when the
            # decision was scored, and is what makes staleness detectable.
            "retrieved_at": retrieved_at or _now(),
        },
    }


def conversation_documents(history, *, seen=None, latest_positions=None):
    """Unique uploads in first-upload order, optionally recording their latest positions."""
    documents = {}
    positions = {}
    seen = set() if seen is None else seen
    for turn_index, turn in enumerate(history or []):
        if not isinstance(turn, dict) or turn.get("role") != "user":
            continue
        attachments = turn.get("attachments")
        for attachment_index, attachment in enumerate(attachments if isinstance(attachments, list) else []):
            if not isinstance(attachment, dict) or attachment.get("kind") == "image":
                continue
            sections = attachment.get("sections")
            if not isinstance(sections, list) or not sections:
                sections = [{"text": attachment.get("text_excerpt")}]
            sections = [
                section for section in sections if isinstance(section, dict)
                and isinstance(section.get("text"), str) and section["text"].strip()
            ]
            if not sections and not attachment.get("id"):
                continue
            filename = str(attachment.get("name") or "file")
            identity = attachment.get("id") or hashlib.sha256(
                json.dumps([filename, attachment.get("size"), sections], sort_keys=True).encode()
            ).hexdigest()
            content_identity = attachment.get("content_hash") or identity
            if content_identity not in seen:
                seen.add(content_identity)
                documents[content_identity] = {"id": identity, "filename": filename, "sections": sections}
            if latest_positions is not None and content_identity in documents:
                positions[content_identity] = (turn_index, attachment_index)
    if latest_positions is not None:
        latest_positions.extend(positions[key] for key in documents)
    return list(documents.values())


def bounded_documents(history, *, covered=0):
    """Select newest uploads first, returning earlier and new document windows."""
    seen = set()
    earlier_positions, recent_positions = [], []
    earlier = conversation_documents(history[:covered], seen=seen, latest_positions=earlier_positions)
    recent = conversation_documents(history[covered:], seen=seen, latest_positions=recent_positions)
    remaining = MAX_DOCUMENT_TEXT_CHARS
    selected = []
    for documents, positions, per_document in (
        (recent, recent_positions, MAX_DOCUMENT_TEXT_CHARS),
        (earlier, earlier_positions, REPLAY_UPLOAD_EXCERPT_CHARS),
    ):
        kept = {}
        for index in sorted(range(len(documents)), key=positions.__getitem__, reverse=True):
            document = documents[index]
            allowance = min(remaining, per_document)
            sections = []
            for section in document["sections"]:
                if allowance <= 0:
                    break
                text = section["text"]
                text = text[:allowance]
                sections.append({**section, "text": text})
                allowance -= len(text)
                remaining -= len(text)
            if sections:
                kept[index] = {**document, "sections": sections}
        # Keep first-upload order, so unchanged evidence has identical prompts and fingerprints.
        selected.append([kept[index] for index in sorted(kept)])
    return selected[1], selected[0]


def document_reference(excerpt, documents, *, criterion=None, min_chars=MIN_EXCERPT_CHARS):
    def locate(text):
        return locate_excerpt(excerpt, text, min_chars=min_chars, whole_numbers=True)

    for document in documents:
        if "quotable_text" in document and not locate(document["quotable_text"]):
            continue
        for section in document.get("quotable_sections", document["sections"]):
            located = locate(section["text"])
            if located:
                start, end, verbatim = located
                location = {}
                if section.get("page") is not None:
                    location["page"] = section["page"]
                reference = attachment_reference(
                    verbatim, attachment_id=document["id"], filename=document["filename"],
                    location=location, criterion=criterion,
                )
                reference["locator"].update(start=start + section.get("offset", 0), end=end + section.get("offset", 0))
                return reference
    return None


def verify_claimed_evidence(claimed, source, *, criterion=None):
    """Turn a model's claimed excerpts into verified references.

    `claimed` is whatever the scoring pass returned for one criterion: a list
    of strings, or of objects carrying an "excerpt". Anything that cannot be
    located in a user turn is dropped silently, because a rejected claim is not
    an error the user needs to see, it is simply the absence of evidence, and
    the confidence grade already reports that.

    Duplicate passages collapse: a criterion citing the same sentence twice has
    one piece of evidence, not two, and counting it twice would overstate how
    grounded the judgment is.
    """
    if not claimed:
        return []
    if isinstance(claimed, (str, dict)):
        claimed = [claimed]
    if not isinstance(claimed, list):
        return []

    references = []
    seen_spans = set()
    for item in claimed:
        if isinstance(item, dict):
            excerpt = item.get("excerpt") or item.get("text") or item.get("quote")
        else:
            excerpt = item
        reference = conversation_reference(excerpt, source, criterion=criterion)
        if not reference:
            reference = document_reference(excerpt, getattr(source, "documents", []), criterion=criterion)
        if not reference:
            continue
        locator = reference["locator"]
        span = json.dumps(locator, sort_keys=True)
        if span in seen_spans:
            continue
        seen_spans.add(span)
        references.append(reference)
        if len(references) >= MAX_REFERENCES_PER_CRITERION:
            break
    return references


def attach_evidence_references(dimensions, source):
    """Verify and attach references for every dimension that claimed evidence.

    Mutates `dimensions` in place and returns the count of verified references,
    so a caller can log how much of what the model claimed actually held up.

    The claimed field is removed once processed. Leaving it would put an
    unverified model assertion next to a verified record under similar names,
    and something downstream would eventually read the wrong one.
    """
    if not isinstance(dimensions, dict):
        return 0

    verified_total = 0
    for key, dim in dimensions.items():
        if not isinstance(dim, dict):
            continue
        claimed = dim.pop("evidence", None)
        references = verify_claimed_evidence(claimed, source, criterion=key)
        if references:
            dim["evidence_references"] = references
            verified_total += len(references)
    return verified_total
