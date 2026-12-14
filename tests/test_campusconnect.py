"""Regression test reproducing the user's real CampusConnect run (approval synchronisation)."""
import json
import re
import types as pytypes

import test_ingestion_and_reliability as base
from briefready.services.followup import FOLLOWUP_DRAFT_PROMPT
from briefready.services.completeness import (
    assess_project_brief_completeness,
    completeness_followup_items,
)

ORIGINAL = """Initial Client Brief

Client: Northstar University
Project: CampusConnect
Target delivery date: August 31, 2027

1. Functional Requirements

Students should be able to log in using their university email addresses.

Students should be able to browse available events.

Organizers should be able to create events.

Administrators should be able to oversee events across all three campuses.

2. Technical Requirements

The platform should be a responsive web application.

3. Explicit Exclusions

The following features are not part of the initial project scope:

Native mobile applications.

Payment processing.

QR-code attendance tracking.
"""

REPLY = """We reviewed the initial brief and would like to discuss some changes.

We want email notifications for student registrations and event updates or cancellations.

Organizers should be able to export participant lists into Excel.

Students should be able to transfer their registrations to another student.

We have reconsidered the QR attendance exclusion. We now want QR-code attendance tracking included in the project.

We would prefer to move the project deadline from August 31, 2027, to September 25, 2027.

Our IT team will provide the email credentials and final organizer list after reviewing and approving the proposed changes.

We haven't decided what should happen if a student tries to register for two events scheduled at overlapping times. Please don't finalize this policy yet.
"""

QR_SENTENCE = "We now want QR-code attendance tracking included in the project."
QR_LONG = "We have reconsidered the QR attendance exclusion. " + QR_SENTENCE
DEADLINE_Q = "We would prefer to move the project deadline from August 31, 2027, to September 25, 2027."
OVERLAP_Q = "We haven't decided what should happen if a student tries to register for two events scheduled at overlapping times. Please don't finalize this policy yet."


def it(title, quote, status="Confirmed", **kw):
    return base.item(title, quote, status, **kw)


def initial():
    return {
        "project_summary": "Northstar University wants CampusConnect, a centralized events platform.",
        "items": [
            it("University Email Login", "Students should be able to log in using their university email addresses."),
            it("Browse Events", "Students should be able to browse available events."),
            it("Create Events", "Organizers should be able to create events."),
            it("Administrator Oversight", "Administrators should be able to oversee events across all three campuses."),
            it("Responsive Web Application", "The platform should be a responsive web application."),
            it("Native Mobile Applications Exclusion", "Native mobile applications.", is_rejected_suggestion=True),
            it("Payment Processing Exclusion", "Payment processing.", is_rejected_suggestion=True),
            it("QR-code Attendance Tracking Exclusion", "QR-code attendance tracking.", is_rejected_suggestion=True),
        ],
        "deliverables_checklist": ["Responsive web application"],
        "client_inputs_checklist": ["University branding and logos"],
        "client_followup_message": "hi",
    }


def reanalysis(contents):
    ids = [int(x) for x in re.findall(r'"id": (\d+)', contents)]
    return {
        "updated_project_summary": "CampusConnect with approved changes.",
        "existing_updates": [
            {"item_id": i, "contradicts_prior_confirmation": False,
             "evidence_quote_from_reply": "Not mentioned in latest reply",
             "has_pending_dependency": False, "self_audit_check": "ok",
             "new_status": "Confirmed", "updated_reason": "unchanged", "resolution_note": "n/a"}
            for i in ids
        ],
        "newly_introduced_items": [
            it("Email Notifications", "We want email notifications for student registrations and event updates or cancellations."),
            it("Excel Participant Export", "Organizers should be able to export participant lists into Excel."),
            it("Registration Transfer", "Students should be able to transfer their registrations to another student."),
            it("QR Attendance Tracking", QR_SENTENCE),
            it("QR-Code Attendance Tracking Inclusion", QR_LONG),
            it("Overlapping Event Registration Policy", OVERLAP_Q, "Unclear",
               question="What rule should the platform apply? Please confirm the intended behavior before implementation."),
        ],
        "updated_deliverables": [],
        "updated_client_inputs": ["SMS provider account details", "sender ID"],   # model hallucination
        "client_followup_message": "hi",
    }


def proposal(title, cat, quote, **kw):
    d = {"title": title, "category": cat, "source_quote": quote, "affected_requirement": "New requirement",
         "change_description": f"Add {title}.", "effort_delta_days": 2.0, "timeline_delta_days": None,
         "impact_rationale": "r", "assumptions_and_risks": [],
         "change_order_clause": "Subject to approval, this change is proposed.", "requires_approval": True}
    d.update(kw)
    return d


def impact():
    return {
        "overall_summary": "Several changes.",
        "proposals": [
            proposal("Email Notifications for Registrations and Updates", "New Scope",
                     "We want email notifications for student registrations and event updates or cancellations."),
            proposal("Participant List Export to Excel", "New Scope",
                     "Organizers should be able to export participant lists into Excel."),
            proposal("Student Registration Transfer", "New Scope",
                     "Students should be able to transfer their registrations to another student."),
            proposal("QR-Code Attendance Tracking Inclusion", "New Scope", QR_LONG,
                     change_description="Reversal of explicit exclusion to include QR-code attendance tracking."),
            proposal("Project Timeline Extension", "Timeline Change", DEADLINE_Q, timeline_delta_days=25,
                     change_description="Proposed extension of the target project completion deadline by 25 calendar days.",
                     effort_delta_days=0.0),
            proposal("Overlapping Event Registration Policy", "Ambiguous", OVERLAP_Q, requires_approval=False,
                     effort_delta_days=None),
        ],
    }


class Beh(base.Behaviour):
    def generate_content(self, model, contents, config):
        self.calls.append(model); self.prompts.append(contents)
        schema = re.search(r'"title":\s*"(\w+Response|\w+Analysis)"', contents).group(1)
        body = {"InitialBriefResponse": lambda: initial(), "ReanalysisResponse": lambda: reanalysis(contents),
                "ScopeImpactAnalysis": lambda: impact()}[schema]()
        return pytypes.SimpleNamespace(text=json.dumps(body))


def run_all(monkeypatch):
    at = base.boot(monkeypatch, Beh())
    at = base.click(at, "Analyze Request")
    at.session_state["raw_request_input"] = ORIGINAL
    at = base.click(at, "Analyze original request")
    assert not at.exception, at.exception
    at.session_state["reply_text_input"] = REPLY
    at = base.click(at, "Analyze this reply")
    assert not at.exception, at.exception
    for p in at.session_state["scope_impact_proposals"]:
        if p["approval_status"] == "Pending Approval":
            at.button(key=f"approve_change_{p['proposal_id']}").click()
            at.run()
            assert not at.exception, at.exception
    return at


def states(at):
    return {i["title"]: i for i in at.session_state["brief_items"]}


def test_approval_updates_requirement_state_everywhere(monkeypatch):
    at = run_all(monkeypatch)
    items = at.session_state["brief_items"]
    by_status = {}
    for i in items:
        by_status.setdefault(i["status"], []).append(i["title"])
    # 5 baseline + 4 approved features = 9 Confirmed; 1 unresolved decision; nothing pending
    assert len(by_status.get("Confirmed", [])) == 9, by_status
    assert not by_status.get("Pending"), by_status
    assert by_status.get("Unclear") == ["Overlapping Event Registration Policy"]
    for title in ("Email Notifications", "Excel Participant Export", "Registration Transfer"):
        it_ = states(at)[title]
        assert it_["status"] == "Confirmed" and it_["question"] is None
        assert "Approved change request" in it_["resolution"]


def test_duplicate_qr_records_are_merged(monkeypatch):
    at = run_all(monkeypatch)
    qr = [i for i in at.session_state["brief_items"] if "QR" in i["title"]]
    assert len(qr) == 1
    assert qr[0].get("merged_sources")      # both source references preserved


def test_brief_has_no_stale_pending_text_or_invented_inputs(monkeypatch):
    at = run_all(monkeypatch)
    brief = at.session_state["draft_brief_input"]
    assert "not part of the approved scope until" not in brief
    assert "Confirmed: 9" in brief and "Pending: 0" in brief
    assert not any("SMS" in x or "sender" in x.lower() for x in at.session_state["client_inputs"])
    assert "SMS" not in brief


def test_followup_does_not_ask_for_approvals(monkeypatch):
    at = run_all(monkeypatch)
    assert at.session_state["followup_msg_input"] == FOLLOWUP_DRAFT_PROMPT

    overlap = next(
        item for item in at.session_state["brief_items"]
        if item["title"] == "Overlapping Event Registration Policy"
    )
    at.checkbox(key=f"workspace_prob_{overlap['id']}").check()
    at.run()
    at = base.click(at, "Draft client follow-up")
    msg = at.session_state["followup_msg_input"]
    assert "not part of the approved scope" not in msg
    assert "overlapping" in msg.lower() or "What rule should the platform apply" in msg


def test_followup_can_include_brief_completeness_gaps(monkeypatch):
    at = run_all(monkeypatch)
    budget_key = "workspace_completeness_brief_completeness_budget"
    at.checkbox(key=budget_key).check()
    at.run()
    at = base.click(at, "Draft client follow-up")

    msg = at.session_state["followup_msg_input"].lower()
    assert "budget range and currency" in msg
    assert "not specified" not in msg


def test_select_everything_checks_requirements_and_completeness(monkeypatch):
    at = run_all(monkeypatch)
    requirement_keys = [
        f"workspace_prob_{item['id']}"
        for item in at.session_state["brief_items"]
        if item.get("status") in ("Pending", "Unclear", "Missing")
        and not item.get("is_future_possibility")
    ]
    completeness_records = assess_project_brief_completeness(
        at.session_state["original_request_record"],
        at.session_state["reply_records"],
    )
    completeness_keys = [
        f"workspace_completeness_{item['id']}"
        for item in completeness_followup_items(completeness_records)
    ]

    at = base.click(at, "Select everything")

    assert all(at.session_state[key] for key in requirement_keys)
    assert all(at.session_state[key] for key in completeness_keys)
    at = base.click(at, "Draft client follow-up")
    msg = at.session_state["followup_msg_input"]
    assert "Before I start" in msg
    assert "budget range and currency" in msg.lower()
    assert not any("Could not draft follow-up" in alert.value for alert in at.error)


def test_dependencies_are_separate_and_specific(monkeypatch):
    at = run_all(monkeypatch)
    titles = [d["title"] for d in at.session_state["client_dependencies"]]
    assert "Email credentials" in titles and "Final organizer list" in titles
    assert len(titles) == 2


def test_sow_is_consistent_after_approval(monkeypatch):
    at = run_all(monkeypatch)
    at = base.click(at, "Generate / Refresh SOW")
    sow = at.session_state["sow_input"]
    scope = sow.split("## 3.")[1].split("## 4.")[0]
    for title in ("Email Notifications", "Excel Participant Export", "Registration Transfer", "QR Attendance Tracking"):
        assert f"### {title}" in scope, title
    # nothing approved may reappear as pending/unresolved
    section8 = sow.split("## 8.")[1].split("## 9.")[0]
    assert "No change requests are currently pending approval." in section8
    assert "Email Notifications" not in section8 and "QR" not in section8
    assert "Overlapping Event Registration Policy (Unclear)" in section8
    # exclusions: native mobile + payments stay; QR exclusion is reversed, not active
    excl = sow.split("## 5.")[1].split("## 6.")[0]
    active = excl.split("**Original exclusions reversed")[0]
    assert "Native mobile applications" in active and "Payment processing" in active
    assert "QR" not in active and "qr-code attendance tracking" in excl.split("**Original exclusions reversed")[1].lower()
    # deadline propagated everywhere
    sched = sow.split("## 7.")[1].split("## 8.")[0]
    assert "Approved revised target date:** September 25, 2027" in sched
    assert "Original baseline target date:** August 31, 2027" in sched
    assert re.search(r"Final acceptance of all deliverables \|.*\| September 25, 2027 \|", sow)
    assert "Proposed extension" not in sched
    # approved-but-not-ready is distinguished, and placeholder criteria are not "source-backed"
    assert "Implementation readiness:** Approved scope, not yet ready to start" in scope
    assert "Source-backed acceptance criteria:** To be defined" not in scope
    # dependencies kept separate in the SoW
    assert "Email credentials" in sow and "Final organizer list" in sow


def test_revoking_an_approval_returns_the_item_to_pending(monkeypatch):
    at = run_all(monkeypatch)
    pid = next(p["proposal_id"] for p in at.session_state["scope_impact_proposals"] if "Excel" in p["title"])
    at.button(key=f"revoke_change_{pid}").click(); at.run()
    assert not at.exception, at.exception
    it_ = states(at)["Excel Participant Export"]
    assert it_["status"] == "Pending" and "not part of the approved scope" in it_["question"]
    at = base.click(at, "Generate / Refresh SOW")
    assert "### Excel Participant Export" not in at.session_state["sow_input"].split("## 3.")[1].split("## 4.")[0]
