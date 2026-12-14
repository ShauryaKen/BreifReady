"""Improvement 2 (scope-change impact) + its interaction with the SoW (Improvement 3)."""
import json
import re
import types as pytypes

import pytest

import test_ingestion_and_reliability as base  # noqa: E402  (same folder)

REPLY = "Thanks! One more thing: please add SMS notifications for every booking. Also the booking website stays as discussed."


class Beh(base.Behaviour):
    def generate_content(self, model, contents, config):
        self.calls.append(model); self.prompts.append(contents)
        schema = re.search(r'"title":\s*"(\w+Response|\w+Analysis)"', contents).group(1)
        if schema == "InitialBriefResponse":
            body = base.payload()
        elif schema == "ReanalysisResponse":
            ids = [int(x) for x in re.findall(r'"id": (\d+)', contents)]
            body = {
                "updated_project_summary": "Booking site with SMS.",
                "existing_updates": [
                    {"item_id": i, "contradicts_prior_confirmation": False,
                     "evidence_quote_from_reply": "Not mentioned in latest reply",
                     "has_pending_dependency": False, "self_audit_check": "ok",
                     "new_status": "Unclear", "updated_reason": "same", "resolution_note": "n/a"}
                    for i in ids
                ],
                "newly_introduced_items": [base.item("SMS notifications", "add SMS notifications for every booking", "Confirmed")],
                "updated_deliverables": [], "client_followup_message": "hi",
            }
        elif schema == "ScopeImpactAnalysis":
            body = {
                "overall_summary": "One new feature.",
                "proposals": [{
                    "title": "SMS notifications", "category": "New Scope",
                    "source_quote": "add SMS notifications for every booking",
                    "affected_requirement": "New requirement",
                    "change_description": "Send an SMS per booking.",
                    "effort_delta_days": 2.5, "timeline_delta_days": 3,
                    "impact_rationale": "New integration.", "assumptions_and_risks": ["SMS provider TBD"],
                    "change_order_clause": "Subject to approval, SMS notifications will add about 2.5 person-days.",
                    "requires_approval": True,
                }],
            }
        else:
            raise RuntimeError(schema)
        return pytypes.SimpleNamespace(text=json.dumps(body))


def run_reply(monkeypatch):
    at = base.go(base.boot(monkeypatch, Beh()))
    at.session_state["reply_text_input"] = REPLY
    at = base.click(at, "Analyze this reply")
    assert not at.exception, at.exception
    return at


def test_new_feature_is_flagged_as_pending_change_not_scope(monkeypatch):
    at = run_reply(monkeypatch)
    props = at.session_state["scope_impact_proposals"]
    assert len(props) == 1
    p = props[0]
    assert p["category"] == "New Scope" and p["approval_status"] == "Pending Approval"
    assert p["effort_delta_days"] == 2.5 and p["timeline_delta_days"] == 3
    assert "Subject to approval" in p["change_order_clause"]
    assert p["source_quote"] in REPLY                       # evidence is verbatim
    at = base.click(at, "Generate / Refresh SOW")
    sow = at.session_state["sow_input"]
    assert "SMS notifications" in sow.split("## 8.")[1]       # listed as NOT included
    assert "### SMS notifications" not in sow


def test_fabricated_proposal_quote_is_dropped(monkeypatch):
    class Bad(Beh):
        def generate_content(self, model, contents, config):
            r = super().generate_content(model, contents, config)
            body = json.loads(r.text)
            if "proposals" in body:
                body["proposals"][0]["source_quote"] = "a sentence the client never wrote"
            return pytypes.SimpleNamespace(text=json.dumps(body))

    at = base.go(base.boot(monkeypatch, Bad()))
    at.session_state["reply_text_input"] = REPLY
    at = base.click(at, "Analyze this reply")
    assert at.session_state["scope_impact_proposals"] == []


def test_approval_moves_change_into_sow_and_revoke_removes_it(monkeypatch):
    at = run_reply(monkeypatch)
    pid = at.session_state["scope_impact_proposals"][0]["proposal_id"]
    at.button(key=f"approve_change_{pid}").click(); at.run()
    assert not at.exception, at.exception
    assert at.session_state["scope_impact_proposals"][0]["approval_status"] == "Approved"
    at = base.click(at, "Generate / Refresh SOW")
    assert "SMS notifications" in at.session_state["sow_input"].split("## 4.")[1].split("## 5.")[0]
    at.button(key=f"revoke_change_{pid}").click(); at.run()
    at = base.click(at, "Generate / Refresh SOW")
    assert "SMS notifications" not in at.session_state["sow_input"].split("## 4.")[1].split("## 5.")[0]


def test_reject_proposed_change_records_decision(monkeypatch):
    at = run_reply(monkeypatch)
    proposal = at.session_state["scope_impact_proposals"][0]
    at.button(key=f"reject_change_{proposal['proposal_id']}").click()
    at.run()

    assert not at.exception, at.exception
    assert at.session_state["scope_impact_proposals"][0]["approval_status"] == "Rejected"
    assert any(
        decision["proposal_id"] == proposal["proposal_id"]
        and decision["decision"] == "Rejected"
        for decision in at.session_state["approval_decisions"]
    )
