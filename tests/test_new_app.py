"""Smoke tests for app.py (the full app) with a FAKE Gemini client."""
import json
import os
import re
import types as pytypes

from streamlit.testing.v1 import AppTest

APP = os.path.join(os.path.dirname(__file__), "../main.py")

REQUEST = (
    "Hi, we want a booking website with basic analytics tracking hooked up. "
    "We might consider a mobile app in Phase 2. We don't need a blog. "
    "It should feel modern and simple. Deadline: Wednesday, December 9th."
)


def item(title, quote, status, **kw):
    d = dict(title=title, quote=quote, status=status, reason="because", question=None,
             contains_concrete_spec=status == "Confirmed", has_pending_dependency=False,
             contains_hedging_or_ambiguity=False, self_audit_check="ok")
    d.update(kw)
    return d


def initial_payload():
    return {
        "project_summary": "Booking website.",
        "items": [
            item("Booking website", "booking website", "Confirmed"),
            item("Analytics tracking", "basic analytics tracking hooked up", "Confirmed"),
            item("Modern simple UI", "feel modern and simple", "Unclear", question="What does modern mean?"),
            item("Mobile app", "We might consider a mobile app in Phase 2", "Unclear", is_future_possibility=True),
            item("Blog", "We don't need a blog", "Confirmed", is_rejected_suggestion=True),
        ],
        "deliverables_checklist": ["Booking website", "Analytics tracking", "Mobile app (assumed)"],
        "client_inputs_checklist": ["Brand assets"],
        "client_followup_message": "Hi, a few questions.",
    }


class FakeModels:
    def __init__(self):
        self.calls = []

    def generate_content(self, model, contents, config):
        self.calls.append(model)
        m = re.search(r'"title":\s*"(InitialBriefResponse|ReanalysisResponse|ScopeImpactAnalysis|SimulatedSampleReplyResponse)"', contents)
        schema = m.group(1) if m else ""
        if schema == "InitialBriefResponse":
            body = initial_payload()
        elif schema == "ScopeImpactAnalysis":
            body = {"overall_summary": "none", "proposals": []}
        else:
            raise RuntimeError(f"unexpected schema in test: {schema!r}")
        return pytypes.SimpleNamespace(text=json.dumps(body))


def start(monkeypatch):
    models = FakeModels()

    class FakeClient:
        def __init__(self, *a, **k):
            self.models = models

        class _M:  # noqa
            pass

    FakeClient.models = models
    monkeypatch.setattr("google.genai.Client", FakeClient)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    import streamlit as st
    st.cache_data.clear(); st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=90).run()
    assert not at.exception, at.exception
    return at, models


def click(at, label):
    b = [x for x in at.button if x.label == label]
    assert b, f"{label!r} not in {[x.label for x in at.button]}"
    b[0].click()
    return at.run()


def analyzed(monkeypatch):
    at, models = start(monkeypatch)
    at = click(at, "Analyze Request")
    at.session_state["raw_request_input"] = REQUEST
    at = click(at, "Analyze original request")
    assert not at.exception, at.exception
    return at, models


def test_analysis_records_declined_and_future(monkeypatch):
    at, _ = analyzed(monkeypatch)
    items = {i["title"]: i for i in at.session_state["brief_items"]}
    assert items["Mobile app"]["is_future_possibility"] is True
    assert "Blog" not in items
    assert [d["title"] for d in at.session_state["declined_items"]] == ["Blog"]


def test_load_sample_project_selects_request_tab(monkeypatch):
    at, _ = start(monkeypatch)
    at = click(at, "Analyze Request")
    at = click(at, "Load sample project")

    assert not at.exception, at.exception
    assert at.session_state["workspace_tabs"] == ":material/folder_open: Documents & Request"
    assert at.session_state["raw_request_input"]


def test_sow_has_exclusions_signoff_and_no_stale_deliverables(monkeypatch):
    at, _ = analyzed(monkeypatch)
    at = click(at, "Generate / Refresh SOW")
    assert not at.exception, at.exception
    sow = at.session_state["sow_input"]
    assert "Excluded in the original request: Blog" in sow
    assert "Deferred / conditional, not committed: Mobile app" in sow
    assert "### Sign-off schedule" in sow and "Acceptance of: Booking website" in sow
    # the AI-written checklist said "Mobile app (assumed)"; it must not leak into the SoW
    assert "(assumed)" not in sow
    assert "Modern simple UI" in sow  # listed under items not included (unresolved)


def test_export_buttons_render(monkeypatch):
    at, _ = analyzed(monkeypatch)
    at = click(at, "Generate / Refresh SOW")
    labels = [e.proto.label for e in at.get("download_button")]
    assert "Download PDF" in labels and "Download Word (.docx)" in labels and "Download Markdown" in labels


def test_reopen_removes_item_from_sow(monkeypatch):
    at, _ = analyzed(monkeypatch)
    at = click(at, "Generate / Refresh SOW")
    assert "### Booking website" in at.session_state["sow_input"]
    reopen = [b for b in at.button if b.label == "Reopen item"]
    assert reopen, "no Reopen buttons on confirmed cards"
    # find the button belonging to 'Booking website'
    target_id = next(i["id"] for i in at.session_state["brief_items"] if i["title"] == "Booking website")
    btn = [b for b in reopen if b.key.startswith(f"reopen_{target_id}_")][0]
    btn.click(); at.run()
    assert not at.exception, at.exception
    item_ = next(i for i in at.session_state["brief_items"] if i["id"] == target_id)
    assert item_["status"] == "Unclear" and item_["manual_override"]["reason"]
    assert any("[Manual Reopen]" in h for h in item_["history"])
    at = click(at, "Generate / Refresh SOW")
    assert "### Booking website" not in at.session_state["sow_input"]


def test_override_requires_reason_then_applies(monkeypatch):
    at, _ = analyzed(monkeypatch)
    target = next(i for i in at.session_state["brief_items"] if i["title"] == "Modern simple UI")
    n = len(target["history"])
    key_apply = f"ovr_apply_{target['id']}_{n}"
    at.selectbox(key=f"ovr_status_{target['id']}_{n}").select("Confirmed")
    at.button(key=key_apply).click(); at.run()
    assert next(i for i in at.session_state["brief_items"] if i["id"] == target["id"])["status"] == "Unclear"  # no reason -> refused
    at.text_input(key=f"ovr_reason_{target['id']}_{n}").input("Agreed on a call with client")
    at.selectbox(key=f"ovr_status_{target['id']}_{n}").select("Confirmed")
    at.button(key=key_apply).click(); at.run()
    assert not at.exception, at.exception
    t = next(i for i in at.session_state["brief_items"] if i["id"] == target["id"])
    assert t["status"] == "Confirmed" and "call with client" in t["manual_override"]["reason"]
    at = click(at, "Generate / Refresh SOW")
    assert "Manually confirmed by the service provider" in at.session_state["sow_input"]


def test_snapshot_roundtrip_keeps_declined_and_overrides(monkeypatch):
    at, _ = analyzed(monkeypatch)
    snap = json.loads(at.session_state["json_snapshot_text"] or "{}") if at.session_state["json_snapshot_text"] else None
    assert snap is not None and snap["declined_items"][0]["title"] == "Blog"
