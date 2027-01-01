import pytest

from app.decision_facts import evidence_corpus
from app.evidence_references import verify_claimed_evidence
from app.knowledge_signals import conversation_fingerprint, evidence_window, merge_signals

HISTORY = [{"role": "user", "content": "Compare the repairs.", "attachments": [{
    "id": "estimate-1", "name": "estimate.pdf", "kind": "pdf",
    "text_excerpt": "Repair cost is $4,500.",
    "sections": [{"page": 2, "text": "Repair cost is $4,500."}],
}]}]


def test_document_evidence_has_page_and_changes_fingerprint():
    typed = [{"role": "user", "content": "Compare the repairs."}]
    assert conversation_fingerprint(HISTORY) != conversation_fingerprint(typed)
    refs = verify_claimed_evidence(["Repair cost is $4,500.", "Invented repair cost"], evidence_corpus(HISTORY))
    assert len(refs) == 1
    assert refs[0]["kind"] == "attachment"
    assert refs[0]["locator"]["filename"] == "estimate.pdf"
    assert refs[0]["locator"]["location"]["page"] == 2


def test_document_closes_insights_gap():
    evidence = evidence_window(HISTORY)
    signals = merge_signals([{"id": "cost", "label": "Repair cost", "captured": False}], {
        "signals": [{"id": "cost", "label": "Repair cost", "captured": True,
                     "evidence_quote": "Repair cost is $4,500.", "scope": "decision"}]
    }, evidence=evidence, new_evidence=evidence)
    assert signals[0]["source"] == "verified"
    assert signals[0]["filename"] == "estimate.pdf"


def test_single_batch_and_report_cite_document(app, monkeypatch):
    import json
    from app.routes import strategy
    from app.decision_report import build_report
    from app.sharing import sanitize_scorecard

    prompts = []
    def reply(messages, **kwargs):
        prompts.append(messages[0]["content"])
        return json.dumps({"dimensions": {"money": {
            "score": 70, "confidence": "medium", "rationale": "Estimate supplied.",
            "evidence": ["Repair cost is $4,500."],
        }}, "gates": []}), {"provider": "test", "total_tokens": 1}

    monkeypatch.setattr(strategy, "_strategy_generate_reply", reply)
    rubric = {"approval_status": "approved", "criteria": [{"key": "money", "label": "Money", "weight": 1.0}]}
    corpus = evidence_corpus(HISTORY)
    single = strategy._generate_jaspen_scorecard(None, "Repair", "test", rubric=rubric,
                                                evidence_corpus=corpus, option_name="Repair")
    cards, _ = strategy._generate_batch_scorecards(None, [{"name": "Repair"}], rubric=rubric,
                                                     evidence_corpus=corpus, llm_model="test")
    for card in [single, cards[0]]:
        ref = card["dimensions"]["money"]["evidence_references"][0]
        assert ref["kind"] == "attachment"
        assert ref["locator"]["location"]["page"] == 2
        assert card["evidence_profile"]["evidence_backed_pct"] > 0
        from app.decision_report_email import render_report_html, render_report_text
        report = build_report(card)
        for rendered in (render_report_html(report), render_report_text(report)):
            assert "estimate.pdf · 2" in rendered
            assert "Repair cost is $4,500." in rendered
        hidden = json.dumps(sanitize_scorecard(card, include_evidence=False, public_id="c1"))
        assert "estimate.pdf" not in hidden
        assert "Repair cost is $4,500." not in hidden
    assert all("Uploaded document evidence" in prompt for prompt in prompts)


def test_document_option_containment_and_state():
    from app.decision_facts import EvidenceCorpus, option_documents
    from app.decision_state import canonical_decision_state
    corpus = evidence_corpus(HISTORY)
    assert canonical_decision_state(evidence_corpus=corpus) != canonical_decision_state(evidence_corpus=str(corpus))
    doc = {"id": "test", "filename": "Options.pdf", "sections": [
        {"page": 1, "text": "Alpha:\nRepair cost is $4,500.\nBeta:\nRepair cost is $9,000."}
    ]}
    scoped = EvidenceCorpus("Compare options", option_documents(EvidenceCorpus("", [doc]), "Alpha", ["Alpha", "Beta"]))
    refs = verify_claimed_evidence(["Repair cost is $4,500.", "Repair cost is $9,000."], scoped)
    assert [ref["excerpt"] for ref in refs] == ["Repair cost is $4,500."]


def test_pdf_storage_and_replay(app):
    import io
    from pypdf import PdfWriter
    from app.routes.ai_agent import _extract_conversation_attachments, _user_chat_entry, _anthropic_messages_from_history
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    stream = io.BytesIO()
    writer.write(stream)
    stream.seek(0)
    with app.test_request_context(method="POST", data={"files": (stream, "scan.pdf")}):
        uploads = _extract_conversation_attachments()
    assert uploads[0]["data"]
    assert uploads[0]["sections"] == []
    assert "text_excerpt" not in _user_chat_entry("Scan", attachments=uploads)["attachments"][0]
    entry = _user_chat_entry("Estimate", attachments=[{
        "kind": "word", "name": "estimate.docx", "type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "text_content": "a" * 4000 + "Later figure" + "b" * 5000,
    }])
    assert "Later figure" in entry["attachments"][0]["text_excerpt"]
    assert "Later figure" not in _anthropic_messages_from_history([entry])[0]["content"]


def test_document_fact_binding_and_legacy_behavior():
    from app.decision_facts import EvidenceCorpus, ground_document_fact
    from app.decision_kits import get_decision_kit
    kit = get_decision_kit("rfp_bid")
    quote = "Contract value $22M"
    doc = {"id": "d1", "filename": "contracts.pdf", "sections": [
        {"page": 3, "text": "Alpha:\nContract value $11M\nBeta:\n" + quote}
    ]}
    corpus = EvidenceCorpus("Compare options", [doc])
    entry = {"source": "user", "value": 22_000_000, "evidence": quote}
    assert ground_document_fact("contract_value", entry, corpus, "Alpha", ["Alpha", "Beta"], kit=kit) == "excluded"
    assert ground_document_fact("contract_value", entry, corpus, "Beta", ["Alpha", "Beta"], kit=kit) == "grounded"
    assert entry["source"] == "document"
    assert entry["source_id"] == "d1"
    assert entry["locator"]["location"]["page"] == 3
    legacy = {"source": "document", "value": 22_000_000, "evidence": quote}
    assert ground_document_fact("contract_value", legacy, "", "Beta", ["Alpha", "Beta"]) is None
    assert "source_id" not in legacy


def test_document_support_upgrades_saved_user_signal():
    old = [{"id": "cost", "label": "Repair cost", "captured": True, "source": "user_stated"}]
    evidence = evidence_window(HISTORY)
    signals = merge_signals(old, {"signals": [{"id": "cost", "label": "Repair cost", "captured": True,
                                             "evidence_quote": "Repair cost is $4,500."}]},
                            evidence=["Repair cost is $4,500.", *evidence], new_evidence=evidence)
    assert signals[0]["source"] == "verified"


def test_pdf_extraction_preserves_page(app):
    import io
    from reportlab.pdfgen import canvas
    from app.routes.ai_agent import _extract_conversation_attachments, _user_chat_entry
    stream = io.BytesIO()
    pdf = canvas.Canvas(stream)
    pdf.showPage()
    pdf.drawString(40, 700, "Repair cost is $4,500.")
    pdf.save()
    stream.seek(0)
    with app.test_request_context(method="POST", data={"files": (stream, "estimate.pdf")}):
        uploads = _extract_conversation_attachments()
    entry = _user_chat_entry("Compare repairs", attachments=uploads)
    refs = verify_claimed_evidence(["Repair cost is $4,500."], evidence_corpus([entry]))
    assert refs[0]["locator"]["location"]["page"] == 2


def test_duplicate_quote_uses_the_page_for_the_correct_option():
    from app.decision_facts import EvidenceCorpus, option_documents
    quote = "Repair cost is $4,500."
    doc = {"id": "d", "filename": "estimate.pdf", "sections": [
        {"page": 1, "text": "Beta:\n" + quote},
        {"page": 2, "text": "Alpha:\n" + quote},
    ]}
    corpus = EvidenceCorpus("", [doc])
    scoped = EvidenceCorpus("", option_documents(corpus, "Alpha", ["Alpha", "Beta"]))
    assert verify_claimed_evidence([quote], scoped)[0]["locator"]["location"]["page"] == 2


def test_word_and_csv_uploads_share_provenance(app):
    import io
    from docx import Document
    from app.routes.ai_agent import _extract_conversation_attachments, _user_chat_entry
    doc = Document()
    doc.add_paragraph("Repair cost is $4,500.")
    word = io.BytesIO()
    doc.save(word)
    word.seek(0)
    csv = io.BytesIO(b"repair,cost\nRoof,4500\n")
    with app.test_request_context(method="POST", data={"files": [
        (word, "estimate.docx"), (csv, "costs.csv")
    ]}):
        uploads = _extract_conversation_attachments()
    entry = _user_chat_entry("Compare repairs", attachments=uploads)
    corpus = evidence_corpus([entry])
    assert [doc["filename"] for doc in corpus.documents] == ["estimate.docx", "costs.csv"]
    assert verify_claimed_evidence(["Repair cost is $4,500."], corpus)[0]["kind"] == "attachment"
    assert "4500" in corpus.documents[1]["sections"][0]["text"]


def test_thread_export_includes_document_filename_by_default():
    from app.routes.export import _transcript_markdown
    session = {"chat_history": HISTORY}
    assert "estimate.pdf" in _transcript_markdown(session)


@pytest.mark.parametrize("stream", [False, True])
def test_upload_turn_saves_document_in_both_delivery_modes(client, app, db, test_user, auth_headers, monkeypatch, stream):
    import io
    from reportlab.pdfgen import canvas
    from tests.journeys.test_conversation_turn_lifecycle import _script_generation
    from app.routes.sessions import load_user_sessions
    from app import limiter

    monkeypatch.setattr(limiter, "enabled", False)
    _script_generation(monkeypatch)
    data = io.BytesIO()
    pdf = canvas.Canvas(data)
    pdf.drawString(40, 700, "Repair cost is $4,500.")
    pdf.save()
    data.seek(0)
    thread_id = f"uploaded-document-{stream}"
    response = client.post("/api/v1/ai-agent/conversation/start" + ("?stream=1" if stream else ""),
                           headers=auth_headers,
                           data={"thread_id": thread_id, "message": "Compare repairs",
                                 "files": (data, "estimate.pdf")})
    assert response.status_code == 200
    response.get_data()
    history = load_user_sessions(test_user.id)[thread_id]["chat_history"]
    refs = verify_claimed_evidence(["Repair cost is $4,500."], evidence_corpus(history))
    assert refs[0]["locator"]["filename"] == "estimate.pdf"
    assert refs[0]["locator"]["location"]["page"] == 1


def test_adding_document_forces_a_fresh_rescore(app, db, test_user, monkeypatch):
    from tests.test_scoring_user_words_paths import seed
    from tests.test_scoring_uses_user_words import judge, RIVERSIDE
    from tests.test_decision_flow_stabilization import mock_accounting
    from app.routes import ai_agent, strategy
    from app.routes.sessions import load_user_sessions, save_user_sessions
    mock_accounting(monkeypatch)
    judge(monkeypatch, ["Repair cost is $4,500."])
    seed(test_user, "uploaded-rescore")
    calls = []
    generate = strategy._strategy_generate_reply
    monkeypatch.setattr(strategy, "_strategy_generate_reply", lambda *a, **k: (calls.append(1), generate(*a, **k))[1])
    def score(**extra):
        result = ai_agent._execute_mutation_tool("generate_scorecard",
            {"name": RIVERSIDE, "idea_description": RIVERSIDE, **extra},
            user=test_user, user_id=test_user.id, thread_id="uploaded-rescore")
        assert result["ok"], result
        return result
    first = score()
    card_id = first["scorecard"]["id"]
    assert len(calls) == 1
    assert score(rescore_scorecard_id=card_id)["reused_stored_result"]
    sessions = load_user_sessions(test_user.id)
    sessions["uploaded-rescore"]["chat_history"][0]["attachments"] = HISTORY[0]["attachments"]
    assert save_user_sessions(test_user.id, sessions)
    fresh = score(rescore_scorecard_id=card_id)
    assert len(calls) == 2
    assert not fresh.get("reused_stored_result")


def test_insights_refresh_returns_document_filename_and_closes_gap(client, auth_headers, test_user, monkeypatch):
    import json
    from app.routes import ai_agent
    from app.routes.sessions import load_user_sessions, save_user_sessions
    from tests.test_knowledge_confidence_and_title import _seed, _refresh
    tid = "document-insights"
    _seed(test_user.id, tid, chat_history=[{"role": "user", "content": "Compare repairs."}], name_source="user")
    responses = iter([
        {"signals": [{"id": "cost", "label": "Repair cost", "captured": False}]},
        {"signals": [{"id": "cost", "label": "Repair cost", "captured": True,
                      "scope": "decision", "evidence_quote": "Repair cost is $4,500."}]},
    ])
    prompts = []
    def extract(*args, **kwargs):
        prompts.append(kwargs["messages"][0]["content"])
        return json.dumps(next(responses)), {}, None
    monkeypatch.setattr(ai_agent, "execute_customer_text_operation", extract)
    assert _refresh(client, auth_headers, tid)["confidence"] == 0
    sessions = load_user_sessions(test_user.id)
    sessions[tid]["chat_history"][0]["attachments"] = HISTORY[0]["attachments"]
    assert save_user_sessions(test_user.id, sessions)
    captured = _refresh(client, auth_headers, tid)
    assert captured["confidence"] == 100
    assert captured["signals"][0]["source"] == "verified"
    assert captured["signals"][0]["filename"] == "estimate.pdf"
    assert "UPLOADED DOCUMENT EVIDENCE" in prompts[1]
    assert _refresh(client, auth_headers, tid) == captured
    assert len(prompts) == 2


def test_document_numbers_and_gates_are_grounded():
    from app.routes.strategy import _remove_unverified_model_numbers
    from app.decision_processing import normalize_gates
    from app.decision_facts import EvidenceCorpus, option_documents
    corpus = evidence_corpus(HISTORY)
    scoped = EvidenceCorpus(str(corpus), option_documents(corpus, "Repair", []))
    rubric = {"approval_status": "approved", "criteria": [
        {"key": "cost", "label": "Cost confirmed", "gate": True, "gate_rule": "Estimate supplied"},
    ]}
    gates = normalize_gates([{"key": "cost", "status": "pass", "confidence": "medium",
                             "source": "user", "evidence": ["Repair cost is $4,500."]}],
                            rubric, scoped)
    assert gates[0]["status"] == "pass"
    assert gates[0]["source"] == "document"
    payload = {"top_risks": [{"risk": "Repair cost is $4,500.", "mitigation": "Estimate supplied."}]}
    checked = _remove_unverified_model_numbers(payload, source_text=corpus.documents[0]["sections"][0]["text"])
    assert "$4,500" in checked["top_risks"][0]["risk"]


def test_public_link_document_evidence_is_explicit(client, db, test_user, auth_headers):
    from tests.test_sharing import THREAD, _card, _session, _create, _token
    from app.routes.sessions import save_user_sessions
    from app.scorecards import upsert_scorecard
    test_user.subscription_plan = "starter"
    test_user.subscription_status = "active"
    db.session.commit()
    session = _session()
    session["chat_history"] = HISTORY
    assert save_user_sessions(test_user.id, {THREAD: session})
    ref = verify_claimed_evidence(["Repair cost is $4,500."], evidence_corpus(HISTORY))[0]
    card = _card("card-a", "Repair", dimensions={"fit": {
        "score": 80, "label": "Repair cost", "rationale": "estimate.pdf: Repair cost is $4,500.",
        "evidence_references": [ref],
    }})
    upsert_scorecard(user_id=test_user.id, thread_id=THREAD, payload=card)
    db.session.commit()
    from app.models import SharedArtifact, SharedArtifactOwnership
    created_ids = []
    try:
        for included in (False, True):
            created = _create(client, auth_headers, include_evidence=included)
            assert created.status_code == 201, created.get_json()
            created_ids.append(created.get_json()["link"]["id"])
            public = client.get(f"/api/v1/shares/public/{_token(created)}")
            snapshot = public.get_json()["snapshot"]
            dimension = snapshot["scorecard"]["dimensions"]["fit"]
            assert dimension.pop("rationale") == "estimate.pdf: Repair cost is $4,500."
            assert ("estimate.pdf" in str(snapshot)) is included
            assert ("Repair cost is $4,500." in str(snapshot)) is included
            assert ("locator" in str(snapshot)) is included
    finally:
        SharedArtifactOwnership.query.filter(SharedArtifactOwnership.shared_artifact_id.in_(created_ids)).delete()
        SharedArtifact.query.filter(SharedArtifact.id.in_(created_ids)).delete()
        db.session.commit()


def test_document_budget_and_scoring_state():
    from app.decision_state import canonical_decision_state
    old = {"role": "user", "content": "Old", "attachments": [
        {"id": "old", "name": "old.pdf", "kind": "pdf", "sections": [
            {"page": 1, "text": "Old hidden evidence " + "o" * 9990},
        ]}
    ]}
    new = {"role": "user", "content": "New", "attachments": [
        {"id": "new", "name": "new.pdf", "kind": "pdf", "sections": [
            {"page": 1, "text": "n" * 15000}, {"page": 2, "text": "Latest evidence " + "n" * 4984},
        ]}
    ]}
    corpus = evidence_corpus([old, new])
    assert sum(len(s["text"]) for d in corpus.documents for s in d["sections"]) <= 20000
    assert verify_claimed_evidence(["Latest evidence"], corpus)
    assert not verify_claimed_evidence(["Old hidden evidence"], corpus)
    before = canonical_decision_state(evidence_corpus=corpus)
    old["attachments"][0]["sections"][0]["text"] += "changed"
    assert canonical_decision_state(evidence_corpus=evidence_corpus([old, new])) == before


def test_insights_document_budget():
    from app.knowledge_signals import evidence_window
    history = [{"role": "user", "content": "Evidence", "attachments": [
        {"id": str(i), "name": f"{i}.pdf", "kind": "pdf",
         "sections": [{"page": 1, "text": str(i) * 12000}]}
    ]} for i in range(3)]
    earlier, latest = evidence_window(history, covered=2)
    old_docs = [d for d in earlier if isinstance(d, dict)]
    new_docs = [d for d in latest if isinstance(d, dict)]
    assert [sum(len(s["text"]) for s in d["sections"]) for d in old_docs] == [4000, 4000]
    assert sum(len(s["text"]) for d in new_docs for s in d["sections"]) == 12000
    assert sum(len(s["text"]) for d in old_docs + new_docs for s in d["sections"]) == 20000


def test_wrapped_pdf_quotes_and_single_storage(app):
    import io
    from reportlab.pdfgen import canvas
    from app.routes.ai_agent import _extract_conversation_attachments, _user_chat_entry
    from app.decision_facts import ground_document_fact
    from app.decision_kits import get_decision_kit
    from app.decision_processing import normalize_gates
    from app.evidence_references import conversation_documents
    stream = io.BytesIO()
    pdf = canvas.Canvas(stream)
    pdf.drawString(40, 700, "Contract value $680.00 is not shown on this ")
    pdf.drawString(40, 684, "page.")
    pdf.save()
    stream.seek(0)
    with app.test_request_context(method="POST", data={"files": (stream, "wrapped.pdf")}):
        uploads = _extract_conversation_attachments()
    entry = _user_chat_entry("Compare", attachments=uploads)
    docs = conversation_documents([entry])
    quote = "not shown on this page."
    ref = verify_claimed_evidence([quote], evidence_corpus([entry]))[0]
    assert "\n" in ref["excerpt"]
    assert not verify_claimed_evidence(["not shown on that page.", "Contract value $681.00"], evidence_corpus([entry]))
    evidence = evidence_window([entry])
    signals = merge_signals([], {"signals": [{"id": "page", "label": "Page", "captured": True,
        "scope": "decision", "evidence_quote": quote.upper()}]}, evidence=evidence, new_evidence=evidence)
    assert signals[0]["evidence_quote"] == ref["excerpt"]
    fact = {"source": "user", "value": 680, "evidence": "$680.00"}
    assert ground_document_fact("contract_value", fact, evidence_corpus([entry]), "Compare", [],
                                kit=get_decision_kit("rfp_bid")) == "grounded"
    incorrect_fact = {"source": "user", "value": 681, "evidence": "$680.00"}
    assert ground_document_fact("contract_value", incorrect_fact, evidence_corpus([entry]), "Compare", [],
                                kit=get_decision_kit("rfp_bid")) == "excluded"
    rubric = {"approval_status": "approved", "criteria": [{"key": "page", "label": "Page", "gate": True}]}
    gates = normalize_gates([{"key": "page", "status": "fail", "source": "user", "evidence": [quote]}],
                            rubric, evidence_corpus([entry]))
    assert gates[0]["evidence"] == [ref["excerpt"]]
    assert "text_excerpt" not in entry["attachments"][0]
    assert docs[0]["sections"]


def test_share_snapshot_preserves_narrative_and_scrubs_provenance():
    from app.sharing import sanitize_scorecard
    import json
    quote = "Repair cost is $4,500."
    narrative = "According to estimate.pdf, " + quote
    ref = verify_claimed_evidence([quote], evidence_corpus(HISTORY))[0]
    card = {"project_name": "Repair", "executive_summary": narrative,
            "dimensions": {"cost": {"rationale": narrative, "evidence_references": [ref],
                                   "filename": "estimate.pdf", "evidence_quote": quote}}}
    for included in (False, True):
        shared = sanitize_scorecard(card, include_evidence=included, public_id="c1")
        assert shared["executive_summary"] == narrative
        dim = shared["dimensions"]["cost"]
        assert dim.pop("rationale") == narrative
        assert ("estimate.pdf" in json.dumps(dim)) is included
        assert (quote in json.dumps(dim)) is included
        assert ("locator" in json.dumps(dim)) is included


def test_readable_pdf_is_serialized_once(app):
    from app.routes.ai_agent import _user_chat_entry
    entry = _user_chat_entry("Read", attachments=[{
        "kind": "pdf", "name": "read.pdf", "type": "application/pdf",
        "sections": [{"page": 1, "text": "Readable page."}],
    }])
    attachment = entry["attachments"][0]
    assert attachment["sections"] == [{"page": 1, "text": "Readable page."}]
    assert "text_excerpt" not in attachment


def test_scoring_prompt_and_verification_share_document_budget(app, monkeypatch):
    import json
    from app.routes import strategy
    quote = "Old hidden evidence from the estimate."
    latest = "New confirmed evidence from the estimate."
    history = [
        {"role": "user", "content": "Compare", "attachments": [
            {"id": "old", "name": "old.pdf", "kind": "pdf",
             "sections": [{"page": 1, "text": quote}]}]},
        {"role": "user", "content": "Latest", "attachments": [
            {"id": "new", "name": "new.pdf", "kind": "pdf",
             "sections": [{"page": 1, "text": latest + "x" * (20000 - len(latest))}]}]},
    ]
    prompts = []
    def reply(messages, **kwargs):
        prompts.append(messages[0]["content"])
        return json.dumps({"dimensions": {"money": {"score": 70, "confidence": "medium",
            "rationale": "Estimate supplied.", "evidence": [quote, latest]}}}), {"provider": "test", "total_tokens": 1}

    monkeypatch.setattr(strategy, "_strategy_generate_reply", reply)
    rubric = {"approval_status": "approved", "criteria": [{"key": "money", "label": "Money", "weight": 1.0}]}
    card = strategy._generate_jaspen_scorecard(None, "Repair", "test", rubric=rubric,
        evidence_corpus=evidence_corpus(history), option_name="Repair",
        context_notes=[{"label": "Saved cost", "value": 680, "source": "document",
                        "source_id": "old", "evidence": quote}])
    assert latest in prompts[0]
    assert quote not in prompts[0]
    assert [r["excerpt"] for r in card["dimensions"]["money"]["evidence_references"]] == [latest]


def test_insights_keeps_verified_fact_after_document_leaves_replay_window():
    quote = "Contract value $680.00"
    old = {"role": "user", "content": "Compare", "attachments": [
        {"id": "old", "name": "old.pdf", "kind": "pdf",
         "sections": [{"page": 1, "text": "x" * 5000 + quote}]}]}
    first = evidence_window([old])
    saved = merge_signals([], {"signals": [{"id": "cost", "label": "Contract value",
        "captured": True, "scope": "decision", "evidence_quote": quote}]},
        evidence=first, new_evidence=first)
    assert saved[0]["source"] == "verified"
    new = {"role": "user", "content": "Latest", "attachments": [
        {"id": "new", "name": "new.pdf", "kind": "pdf",
         "sections": [{"page": 1, "text": "y" * 20000}]}]}
    earlier, recent = evidence_window([old, new], covered=1)
    assert quote not in str(earlier + recent)
    assert merge_signals(saved, {"signals": [{"id": "cost", "label": "Contract value",
        "captured": False}]}, evidence=earlier + recent, new_evidence=recent) == saved


def test_scoring_retains_saved_verified_fact_after_new_uploads(app, db, test_user, monkeypatch):
    from app.knowledge_signals import build_record
    from app.routes import ai_agent
    from app.routes.sessions import load_user_sessions, save_user_sessions
    from tests.test_decision_flow_stabilization import mock_accounting
    from tests.test_scoring_user_words_paths import seed
    from tests.test_scoring_uses_user_words import judge, RIVERSIDE

    mock_accounting(monkeypatch)
    quote = "Shared repair budget is $680.00."
    _, prompts = judge(monkeypatch, [quote])
    thread_id = "older-verified-document"
    seed(test_user, thread_id)
    sessions = load_user_sessions(test_user.id)
    session = sessions[thread_id]
    history = session["chat_history"]
    history[0]["attachments"] = [{
        "id": "old", "name": "budget.pdf", "kind": "pdf",
        "sections": [{"page": 3, "text": quote}],
    }]
    signal = {"id": "budget", "label": "Shared budget", "captured": True,
              "source": "verified", "source_id": "old", "filename": "budget.pdf",
              "scope": "decision", "evidence_quote": quote, "value_summary": "$680.00"}
    session["knowledge_signals"] = build_record(
        [signal], conversation_fingerprint(history), "2026-12-01", history_length=len(history))
    history.append({"role": "user", "content": "Additional evidence", "attachments": [{
        "id": "new", "name": "latest.pdf", "kind": "pdf",
        "sections": [{"page": 1, "text": "x" * 15000}, {"page": 2, "text": "y" * 5000}],
    }]})
    assert save_user_sessions(test_user.id, sessions)
    result = ai_agent._execute_mutation_tool("generate_scorecard",
        {"name": RIVERSIDE, "idea_description": RIVERSIDE},
        user=test_user, user_id=test_user.id, thread_id=thread_id)
    assert result["ok"], result
    note = next(n for n in result["scorecard"]["context_notes"] if n["label"] == "Shared budget")
    assert note["source"] == "document"
    assert note["evidence"] == quote
    assert note["locator"]["location"]["page"] == 3
    assert quote not in prompts[RIVERSIDE]
    assert not result["scorecard"]["dimensions"]["money"].get("evidence_references")


REPAIR_QUOTE = "Total estimate $2,900.00"
REPAIR_FACT = {"value": 2900, "source": "document", "evidence": REPAIR_QUOTE}
WORD_HISTORY = [{"role": "user", "content": "Compare repairs.", "attachments": [
    {"kind": "word", "name": "estimate.docx", "text_excerpt": REPAIR_QUOTE}
]}]


@pytest.mark.parametrize("value,quote,status", [
    (2900, REPAIR_QUOTE, "grounded"),
    ("estimate", REPAIR_QUOTE, "grounded"),
    (29, REPAIR_QUOTE, None),
    ("unknown", REPAIR_QUOTE, None),
])
def test_unknown_document_field(value, quote, status):
    from app.decision_facts import ground_document_fact
    fact = {"source": "document", "value": value, "evidence": quote}
    assert ground_document_fact("repair_cost", fact, evidence_corpus(WORD_HISTORY), "Repair", []) == status
    assert ("source_id" in fact) == (status == "grounded")
    assert ("locator" in fact) == (status == "grounded")


@pytest.mark.parametrize("path", ["single", "batch", "set", "edit", "saved"])
def test_unknown_document_fact_paths(client, app, db, test_user, auth_headers, monkeypatch, path):
    from app.routes import ai_agent, strategy
    from app.routes.sessions import load_user_sessions, save_user_sessions
    from app.scorecards import upsert_scorecard
    from tests.test_scoring_user_words_paths import seed
    from tests.test_scoring_uses_user_words import judge, RIVERSIDE
    from tests.test_decision_flow_stabilization import mock_accounting
    mock_accounting(monkeypatch)
    judge(monkeypatch, [REPAIR_QUOTE])
    tid = "unknown-document-" + path
    seed(test_user, tid, attributes={"repair_cost": REPAIR_FACT} if path == "saved" else {})
    sessions = load_user_sessions(test_user.id)
    sessions[tid]["chat_history"][0]["attachments"] = WORD_HISTORY[0]["attachments"]
    assert save_user_sessions(test_user.id, sessions)
    if path == "set":
        result = ai_agent._execute_mutation_tool("set_option_attributes",
            {"option": RIVERSIDE, "fields": [{"key": "repair_cost", **REPAIR_FACT}]},
            user=test_user, user_id=test_user.id, thread_id=tid)
        assert result["ok"], result
        session = load_user_sessions(test_user.id)[tid]
        attributes = next(a for a in session["option_attributes_by_key"].values() if "repair_cost" in a)
    elif path == "edit":
        upsert_scorecard(user_id=test_user.id, thread_id=tid, payload={
            "id": "repair-card", "project_name": RIVERSIDE, "jaspen_score": 50})
        db.session.commit()
        response = client.patch(f"/api/v1/strategy/threads/{tid}/scorecards/repair-card/attributes",
                                headers=auth_headers, json={"attributes": {"repair_cost": REPAIR_FACT}})
        assert response.status_code == 200, response.get_json()
        attributes = response.get_json()["attributes"]
    elif path == "batch":
        cards, _ = strategy._generate_batch_scorecards(None, [
            {"name": RIVERSIDE, "attributes": {"repair_cost": REPAIR_FACT}}],
            evidence_corpus=evidence_corpus(WORD_HISTORY), rubric=sessions[tid]["scoring_rubric"], llm_model="test")
        attributes = cards[0]["attributes"]
    else:
        payload = {"name": RIVERSIDE, "idea_description": RIVERSIDE}
        if path == "single":
            payload["attributes"] = {"repair_cost": REPAIR_FACT}
        result = ai_agent._execute_mutation_tool("generate_scorecard", payload,
            user=test_user, user_id=test_user.id, thread_id=tid)
        assert result["ok"], result
        attributes = result["scorecard"]["attributes"]
    assert float(attributes["repair_cost"]["value"]) == 2900
    assert attributes["repair_cost"]["locator"]["filename"] == "estimate.docx"


@pytest.mark.parametrize("quote,source,valid", [
    ("Contract value $680", "Contract value $680,000", False),
    ("Contract value $680", "Contract value $680.50", False),
    ("Contract value $680", "Contract value $680M", False),
    ("Contract value $680", "Contract value $680%", False),
    ("680 dollars", "1,680 dollars", False),
    ("680 dollars", "1680 dollars", False),
    ("680 dollars", "1.680 dollars", False),
    ("Contract value $680", "Contract value $680.", True),
    ("Contract value $680", "Contract value $680, payable now", True),
    ("Contract value $680", "Contract value $680,000; Contract value $680.", True),
])
def test_whole_document_number(quote, source, valid):
    from app.evidence_references import document_reference, locate_excerpt
    docs = [{"id": "d", "filename": "estimate.pdf", "sections": [{"text": source}]}]
    assert bool(document_reference(quote, docs, min_chars=4)) is valid
    assert locate_excerpt(quote, source, min_chars=4)


def test_duplicate_upload_is_not_new_evidence():
    from app.evidence_references import conversation_documents, bounded_documents
    from app.decision_state import canonical_decision_state
    first = {"id": "first", "name": "one.docx", "kind": "word", "content_hash": "same",
             "text_excerpt": "a" * 15000}
    second = {**first, "name": "two.docx", "id": "second"}
    history = [{"role": "user", "content": "Compare", "attachments": [first]},
               {"role": "user", "content": "", "attachments": []}]
    duplicate = [history[0], {**history[1], "attachments": [second]}]
    assert conversation_documents(duplicate) == conversation_documents(history)
    assert conversation_fingerprint(duplicate) == conversation_fingerprint(history)
    assert canonical_decision_state(evidence_corpus=evidence_corpus(duplicate)) == canonical_decision_state(evidence_corpus=evidence_corpus(history))
    earlier, recent = bounded_documents(duplicate, covered=1)
    assert not recent
    assert earlier[0]["filename"] == "one.docx"


def test_legacy_insights_refresh_preserves_saved_signals(client, auth_headers, test_user, monkeypatch):
    import json
    from app.routes import ai_agent
    from app.routes.sessions import load_user_sessions
    from app.knowledge_signals import build_record
    from tests.test_knowledge_confidence_and_title import _seed, _refresh
    tid = "legacy-word-insights"
    typed = [{"role": "user", "content": "Compare repairs."}]
    old = {"id": "other", "label": "Other fact", "captured": True, "source": "user_stated"}
    _seed(test_user.id, tid, chat_history=WORD_HISTORY, name_source="user",
          knowledge_signals=build_record([old], conversation_fingerprint(typed), "2026-12-01", history_length=1))
    calls = []
    def extract(*args, **kwargs):
        calls.append(kwargs["messages"][0]["content"])
        return json.dumps({"signals": [{"id": "repair", "label": "Repair cost", "captured": True,
                                      "evidence_quote": REPAIR_QUOTE}]}), {}, None
    monkeypatch.setattr(ai_agent, "execute_customer_text_operation", extract)
    result = _refresh(client, auth_headers, tid)
    assert {s["id"] for s in result["signals"]} == {"other", "repair"}
    assert _refresh(client, auth_headers, tid) == result
    assert len(calls) == 1
    saved = load_user_sessions(test_user.id)[tid]["knowledge_signals"]
    assert saved["fingerprint"] == conversation_fingerprint(WORD_HISTORY)


@pytest.mark.parametrize("kind", ["pdf", "word", "data"])
def test_invalid_upload_characters_are_cleaned(client, app, db, test_user, auth_headers, monkeypatch, kind):
    import io
    import json
    from app.routes import ai_agent
    from app.routes.sessions import load_user_sessions
    from tests.journeys.test_conversation_turn_lifecycle import _script_generation
    from tests.test_knowledge_confidence_and_title import _refresh
    from app import limiter
    monkeypatch.setattr(limiter, "enabled", False)
    _script_generation(monkeypatch)
    raw = "Repair B\ud835B\x00 \ud83d\ude00 é"
    expected = "Repair BB 😀 é"
    if kind == "pdf":
        from pypdf import PdfWriter, PageObject
        monkeypatch.setattr(PageObject, "extract_text", lambda self: raw)
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        data = io.BytesIO()
        writer.write(data)
        data.seek(0)
        filename = "repair.pdf"
    else:
        monkeypatch.setattr(ai_agent, f"_extract_{kind}_attachment_text", lambda **kwargs: raw)
        data = io.BytesIO(b"test")
        filename = "repair.docx" if kind == "word" else "repair.csv"
    tid = "invalid-upload-" + kind
    response = client.post("/api/v1/ai-agent/conversation/start", headers=auth_headers,
                           data={"thread_id": tid, "message": "Compare repairs", "files": (data, filename)})
    assert response.status_code == 200
    history = load_user_sessions(test_user.id)[tid]["chat_history"]
    assert evidence_corpus(history).documents[0]["sections"][0]["text"] == expected
    monkeypatch.setattr(ai_agent, "execute_customer_text_operation", lambda *a, **k: (
        json.dumps({"signals": [{"id": "repair", "label": "Repair", "captured": True,
                                 "evidence_quote": expected}]}), {}, None))
    assert _refresh(client, auth_headers, tid)["confidence"] == 100
    response = client.post("/api/v1/ai-agent/conversation/continue", headers=auth_headers,
                           json={"thread_id": tid, "message": "What next?"})
    assert response.status_code == 200


def test_legacy_shared_insights_are_used_by_scorer(app, db, test_user, monkeypatch):
    from app.knowledge_signals import build_record
    from app.routes import ai_agent
    from app.routes.sessions import load_user_sessions, save_user_sessions
    from tests.test_scoring_user_words_paths import seed
    from tests.test_scoring_uses_user_words import judge, RIVERSIDE
    from tests.test_decision_flow_stabilization import mock_accounting
    mock_accounting(monkeypatch)
    judge(monkeypatch, [])
    tid = "legacy-saved-shared-fact"
    seed(test_user, tid, message="Shared budget is $5000.")
    sessions = load_user_sessions(test_user.id)
    session = sessions[tid]
    history = session["chat_history"]
    session["knowledge_signals"] = build_record([{
        "id": "budget", "label": "Shared budget", "source": "user_stated",
        "captured": True, "scope": "decision", "evidence_quote": "Shared budget is $5000.",
        "value_summary": "$5000",
    }], conversation_fingerprint(history), "2026-12-01", history_length=len(history))
    history[0]["attachments"] = WORD_HISTORY[0]["attachments"]
    assert save_user_sessions(test_user.id, sessions)
    result = ai_agent._execute_mutation_tool("generate_scorecard",
        {"name": RIVERSIDE, "idea_description": RIVERSIDE},
        user=test_user, user_id=test_user.id, thread_id=tid)
    assert result["ok"], result
    assert any(note["label"] == "Shared budget" for note in result["scorecard"]["context_notes"])


@pytest.mark.parametrize("change", ["document_removed", "regenerated", "undone"])
def test_document_insights_invalidated_on_history_change(client, auth_headers, test_user, monkeypatch, change):
    import copy
    import json
    from app.routes import ai_agent
    from app.routes.sessions import load_user_sessions, save_user_sessions
    from tests.test_knowledge_confidence_and_title import _seed, _refresh
    tid = "document-invalidation-" + change
    history = [*copy.deepcopy(WORD_HISTORY), {"role": "assistant", "content": "Old reply."}]
    _seed(test_user.id, tid, chat_history=history, name_source="user")
    replies = iter([{"signals": [{"id": "repair", "label": "Repair cost", "captured": True,
                                  "evidence_quote": REPAIR_QUOTE}]},
                    {"signals": [{"id": "new", "label": "Other fact", "captured": False}]}])
    monkeypatch.setattr(ai_agent, "execute_customer_text_operation",
                        lambda *a, **k: (json.dumps(next(replies)), {}, None))
    assert _refresh(client, auth_headers, tid)["confidence"] == 100
    sessions = load_user_sessions(test_user.id)
    session = sessions[tid]
    assert session["knowledge_signals"]["document_fingerprint"] is True
    history = session["chat_history"]
    if change == "document_removed":
        history[0].pop("attachments")
    elif change == "regenerated":
        history[1]["content"] = "New reply."
    else:
        history.pop()
    assert save_user_sessions(test_user.id, sessions)
    result = _refresh(client, auth_headers, tid)
    assert [signal["id"] for signal in result["signals"]] == ["new"]


def test_replay_preserves_document_across_turns():
    from app.routes.ai_agent import _anthropic_messages_from_history
    first = {"id": "first", "name": "one.docx", "kind": "word", "content_hash": "same",
             "text_excerpt": REPAIR_QUOTE}
    history = [{"role": "user", "content": "Compare", "attachments": [first]},
               {"role": "user", "content": "Again", "attachments": [
                   {**first, "id": "second", "name": "two.docx"}]}]
    replay = str(_anthropic_messages_from_history(history))
    assert replay.count(REPAIR_QUOTE) == 2
    assert "one.docx" in replay
    assert "[Earlier upload — two.docx" in replay


def _repeat_upload_history(size):
    first = {"id": "first", "name": "one.docx", "kind": "word",
             "content_hash": "a", "text_excerpt": REPAIR_QUOTE}
    history = [{"role": "user", "content": "Compare", "attachments": [first]}]
    for name in ("b", "c"):
        history.append({"role": "user", "content": "", "attachments": [{
            "id": name, "name": name + ".docx", "kind": "word",
            "content_hash": name, "text_excerpt": name * size,
        }]})
    history.append({"role": "user", "content": "", "attachments": []})
    repeated = [*history[:-1], {**history[-1], "attachments": [
        {**first, "id": "second", "name": "two.docx"}
    ]}]
    return history, repeated


def test_reuploaded_word_survives_context_window(app, monkeypatch):
    from app.routes.ai_agent import _prepare_context_window

    monkeypatch.setitem(app.config, "CONTEXT_BUDGET_MODE", "enforce")
    history, repeated = _repeat_upload_history(100)
    filler = [{"role": "assistant", "content": f"Reply {i}"} for i in range(10)]
    messages, _, _ = _prepare_context_window(
        {}, [*history[:-1], *filler, repeated[-1]], {"recent_turns": 8},
        {"llm_model": "offline"},
    )
    assert len(messages) == 8
    assert REPAIR_QUOTE in str(messages[-1])


@pytest.mark.parametrize("size,inside", [(100, True), (10000, False)])
def test_repeat_upload_scoring_window_and_fingerprints(size, inside):
    from app.decision_fingerprint import scoring_fingerprint

    history, repeated = _repeat_upload_history(size)
    before, after = evidence_corpus(history), evidence_corpus(repeated)
    assert ("first" in [doc["id"] for doc in before.documents]) is inside
    selected = [doc for doc in after.documents if doc["id"] == "first"]
    assert selected == [{"id": "first", "filename": "one.docx",
                         "sections": [{"text": REPAIR_QUOTE}]}]
    assert conversation_fingerprint(history) == conversation_fingerprint(repeated)
    def fingerprint(corpus):
        return scoring_fingerprint(option_key="repair", attributes={}, rubric={},
                                   objective="balanced", decision_kit=None,
                                   decision_kit_version=None, evidence_corpus=corpus)
    assert (fingerprint(before) == fingerprint(after)) is inside


def test_reuploaded_document_is_in_scoring_prompt(app, monkeypatch):
    import json
    from app.routes import strategy

    _, repeated = _repeat_upload_history(10000)
    def reply(messages, **kwargs):
        prompt = messages[0]["content"]
        assert REPAIR_QUOTE in prompt
        assert "one.docx" in prompt
        assert "two.docx" not in prompt
        return json.dumps({"dimensions": {"money": {
            "score": 70, "confidence": "medium", "rationale": "Estimate supplied.",
            "evidence": [REPAIR_QUOTE],
        }}, "gates": []}), {"provider": "test", "total_tokens": 1}

    monkeypatch.setattr(strategy, "_strategy_generate_reply", reply)
    rubric = {"approval_status": "approved", "criteria": [{"key": "money", "label": "Money", "weight": 1.0}]}
    card = strategy._generate_jaspen_scorecard(None, "Repair", "test", rubric=rubric,
                                              evidence_corpus=evidence_corpus(repeated), option_name="Repair")
    locator = card["dimensions"]["money"]["evidence_references"][0]["locator"]
    assert locator["attachment_id"] == "first"


def test_repeat_upload_insights_does_not_refresh(client, auth_headers, test_user, monkeypatch):
    import json
    from app.routes import ai_agent
    from app.routes.sessions import load_user_sessions, save_user_sessions
    from tests.test_knowledge_confidence_and_title import _seed, _refresh

    history, repeated = _repeat_upload_history(10000)
    tid = "repeat-upload-insights"
    _seed(test_user.id, tid, chat_history=history[:-1], name_source="user")
    calls = []
    def extract(*args, **kwargs):
        calls.append(1)
        return json.dumps({"signals": [{"id": "other", "label": "Other fact",
                                        "captured": False}]}), {}, None
    monkeypatch.setattr(ai_agent, "execute_customer_text_operation", extract)
    result = _refresh(client, auth_headers, tid)
    sessions = load_user_sessions(test_user.id)
    sessions[tid]["chat_history"] = [*repeated, {"role": "assistant", "content": "Received."}]
    assert save_user_sessions(test_user.id, sessions)
    assert _refresh(client, auth_headers, tid) == result
    assert _refresh(client, auth_headers, tid) == result
    assert len(calls) == 1
    saved = load_user_sessions(test_user.id)[tid]
    assert saved["knowledge_signals"]["fingerprint"] == conversation_fingerprint(saved["chat_history"])


@pytest.mark.parametrize("quote,source,valid", [
    ("$22", "$22MM", False),
    ("$5", "$5bn", False),
    ("$1", "$1tn", False),
    ("$5", "$5 million", True),
    ("$22MM", "$22MM", True),
])
def test_attached_document_number_suffix(quote, source, valid):
    from app.evidence_references import locate_excerpt

    assert bool(locate_excerpt(quote, source, min_chars=1, whole_numbers=True)) is valid
