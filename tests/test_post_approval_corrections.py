"""
Regression tests for the post-approval corrections, using the REAL CampusConnect snapshots saved
before and after approval:

  1. no stale 'awaiting approval' wording on approved changes
  2. reversed exclusions listed once
  3. a sign-off row for every approved addition
  4. the active deadline (Sep 25, 2027) is used everywhere; the baseline (Aug 31, 2027) is preserved
  5. everything that already worked still works, and the BEFORE-approval state is unchanged
"""
import os
import re
import shutil
import tempfile
import uuid
from collections import Counter
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

HERE = os.path.dirname(__file__)
APP = os.path.join(HERE, "..", "main.py")
BEFORE = os.path.join(HERE, "fixtures", "campusconnect_before_approval.json")
AFTER = os.path.join(HERE, "fixtures", "campusconnect_after_approval.json")

ADDITIONS = [
    "Email Notifications",
    "Export Participant Lists to Excel",
    "Registration Transfer Between Students",
    "QR-Based Attendance Tracking",
]
BASELINE_DATE, ACTIVE_DATE = "August 31, 2027", "September 25, 2027"
STALE = re.compile(r"(?i)\b(pending|awaiting|awaits)\b[^.]*\bapproval\b")


def load(monkeypatch, fixture):
    ws = uuid.uuid4().hex
    d = Path(tempfile.gettempdir()) / "briefready_workspaces"
    d.mkdir(exist_ok=True)
    shutil.copy(fixture, d / f"{ws}.json")
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    at = AppTest.from_file(APP, default_timeout=90)
    at.query_params["ws"] = ws
    at.run()
    assert not at.exception, at.exception
    return at


def sow(at):
    [b for b in at.button if b.label == "Generate / Refresh SOW"][0].click()
    at.run()
    assert not at.exception, at.exception
    return at.session_state["sow_input"]


def section(text, start, end):
    return text.split(start)[1].split(end)[0]


def items(at):
    return {i["title"]: i for i in at.session_state["brief_items"]}


def proposal_id(at, fragment):
    return next(p["proposal_id"] for p in at.session_state["scope_impact_proposals"] if fragment in p["title"])


@pytest.fixture
def after(monkeypatch):
    return load(monkeypatch, AFTER)


@pytest.fixture
def before(monkeypatch):
    return load(monkeypatch, BEFORE)


# ---------------------------------------------------------------- 1. stale approval wording
def test_approved_additions_have_no_approval_pending_wording(after):
    for title in ADDITIONS:
        it = items(after)[title]
        assert not STALE.search(it["reason"]), (title, it["reason"])
        assert it["status"] == "Confirmed" and it["question"] is None
    text = sow(after)
    scope = section(text, "## 3.", "## 4.")
    for title in ADDITIONS:
        block = section(scope, f"### {title}", "### ") if scope.count("### ") and title != ADDITIONS[-1] else scope.split(f"### {title}")[1]
        assert not STALE.search(block), (title, block)
    assert not STALE.search(after.session_state["draft_brief_input"].split("## Pending")[0] + "")


def test_email_description_keeps_its_real_dependency_but_not_the_approval_text(after):
    assert items(after)["Email Notifications"]["reason"].endswith(
        "Requires provision of email credentials by IT."
    )


def test_original_pre_approval_text_is_retained_for_revoke(after):
    assert "Awaits formal scope approval" in items(after)["Email Notifications"]["reason_pre_approval"]


# ---------------------------------------------------------------- 2. reversed exclusions
def test_reversed_exclusion_appears_exactly_once(after):
    excl = section(sow(after), "## 5.", "## 6.")
    active, _, reversed_part = excl.partition("**Original exclusions reversed")
    qr_lines = [l for l in reversed_part.splitlines() if l.startswith("- ") and "QR" in l]
    assert len(qr_lines) == 1 and "QR-Based Attendance Tracking" in qr_lines[0]
    assert "QR" not in active                       # not an active exclusion


def test_active_exclusions_are_listed_once_each(after):
    active = section(sow(after), "## 5.", "## 6.").split("**Original exclusions reversed")[0]
    entries = [l for l in active.splitlines() if l.startswith("- ")]
    assert len(entries) == 4
    for phrase in ("Native mobile applications", "Payment processing", "Livestreaming", "ERP integration"):
        assert sum(phrase.lower() in e.lower() for e in entries) == 1, phrase


# ---------------------------------------------------------------- 3. sign-off schedule
def test_every_approved_addition_has_its_own_signoff_row_with_placeholders(after):
    text = sow(after)
    table = section(text, "### Sign-off schedule", "### Signatures")
    rows = [l for l in table.splitlines() if l.startswith("| Acceptance of:")]
    assert len(rows) == 17
    for title in ADDITIONS:
        row = next(r for r in rows if f"Acceptance of: {title} " in r)
        assert row.endswith("| [to be agreed] | [name / role] | [to be agreed] |"), row


# ---------------------------------------------------------------- 4. deadline synchronisation
def test_baseline_is_immutable_and_active_deadline_is_september(after):
    assert after.session_state["original_baseline"]["deadline"] == BASELINE_DATE
    assert BASELINE_DATE in after.session_state["original_request_record"]["content"]
    baseline_items = [i for i in after.session_state["brief_items"] if i.get("initial_quote_source_id") == "original"]
    dated = [i for i in baseline_items if i.get("baseline_target_date")]
    assert len(dated) == 13
    for it in dated:
        assert it["baseline_target_date"] == BASELINE_DATE and it["target_date"] == ACTIVE_DATE
    for title in ADDITIONS:
        assert not items(after)[title].get("target_date")          # no invented dates
    prop = next(p for p in after.session_state["scope_impact_proposals"] if p["category"] == "Timeline Change")
    assert BASELINE_DATE in prop["source_quote"] and ACTIVE_DATE in prop["source_quote"]   # evidence untouched


def test_every_schedule_display_uses_the_active_deadline(after):
    text = sow(after)
    sched = section(text, "## 7.", "## 8.")
    assert f"Original baseline target date:** {BASELINE_DATE}" in sched
    assert f"Approved revised target date:** {ACTIVE_DATE}" in sched
    assert re.search(rf"\| Final acceptance of all deliverables \|[^\n]*\| {ACTIVE_DATE} \|", text)
    # the baseline date appears in the SoW only inside the schedule section (as history)
    assert BASELINE_DATE not in text.replace(sched, "")
    brief = after.session_state["draft_brief_input"]
    assert f"**Active deadline:** {ACTIVE_DATE} (approved change; original baseline: {BASELINE_DATE})" in brief
    assert brief.count(f"*Target Date:* {ACTIVE_DATE} (original baseline: {BASELINE_DATE})") == 13


def test_deadline_sync_is_idempotent(after):
    sow(after); sow(after)
    for it in after.session_state["brief_items"]:
        if it.get("baseline_target_date"):
            assert sum("[Auto] Target date" in h for h in it["history"]) == 1


def test_revoking_the_timeline_restores_the_baseline_everywhere(after):
    pid = proposal_id(after, "Completion Target Extension")
    after.button(key=f"revoke_change_{pid}").click(); after.run()
    assert not after.exception, after.exception
    for it in after.session_state["brief_items"]:
        if it.get("baseline_target_date"):
            assert it["target_date"] == BASELINE_DATE
    text = sow(after)
    assert "Approved revised target date" not in text
    assert re.search(rf"\| Final acceptance of all deliverables \|[^\n]*\| {BASELINE_DATE} \|", text)
    assert after.session_state["original_baseline"]["deadline"] == BASELINE_DATE


# ---------------------------------------------------------------- 5. preserved behaviour
def test_after_approval_state_is_preserved(after):
    its = after.session_state["brief_items"]
    assert Counter(i["status"] for i in its) == {"Confirmed": 17, "Unclear": 1}
    assert [i["title"] for i in its if i["status"] == "Unclear"] == ["Overlapping Event Registration Policy"]
    props = after.session_state["scope_impact_proposals"]
    assert sum(p["approval_status"] == "Approved" for p in props) == 5
    assert not any(p["approval_status"] == "Pending Approval" for p in props)
    assert [d["title"] for d in after.session_state["client_dependencies"]] == ["Email credentials", "Final organizer list"]


def test_no_invented_content_in_the_sow(after):
    text = sow(after)
    scope = section(text, "## 3.", "## 4.")
    for title in ADDITIONS:
        block = scope.split(f"### {title}")[1].split("###")[0]
        assert "Not specified in the source; must be agreed before sign-off." in block
        assert "Source-backed acceptance criteria" not in block
    assert text.count("[Not provided — agree and insert]") == 8
    assert text.count("Needed by: [date to be agreed]") == 2
    section8 = section(text, "## 8.", "## 9.")
    assert "No change requests are currently pending approval." in section8
    assert "Overlapping Event Registration Policy (Unclear)" in section8


def test_dependencies_are_not_falsely_attached_to_baseline_requirements(after):
    its = items(after)
    assert its["Email Notifications"]["client_dependency"] == "Email credentials"
    for title in ("Student Email Login", "Organizer Create Events", "Browse Events"):
        assert not its[title].get("client_dependency") or its[title]["client_dependency"] == "Campus details provided"
    text = sow(after)
    assert "Needs client input: Final organizer list" not in text
    block = section(text, "### Student Email Login", "### Browse Events")
    assert "Implementation readiness:** Ready to start." in block
    assert "Email credentials" in section(text, "## 6.", "## 7.") and "Final organizer list" in section(text, "## 6.", "## 7.")


def test_sow_has_no_stray_markdown_artifacts(after):
    text = sow(after)
    assert not re.search(r"^\*\*$", text, flags=re.M)
    assert "Current scope:** 13 baseline requirement(s) + 4 approved scope addition(s); 1 approved schedule change(s); 1 unresolved decision(s)." in text


def test_revoke_then_reapprove_a_feature_round_trips_the_wording(after):
    pid = proposal_id(after, "Export Participant Lists")
    after.button(key=f"revoke_change_{pid}").click(); after.run()
    it = items(after)["Export Participant Lists to Excel"]
    assert it["status"] == "Pending" and STALE.search(it["reason"])        # pre-approval wording is back
    assert "### Export Participant Lists to Excel" not in section(sow(after), "## 3.", "## 4.")
    after.button(key=f"approve_change_{pid}").click(); after.run()
    it = items(after)["Export Participant Lists to Excel"]
    assert it["status"] == "Confirmed" and not STALE.search(it["reason"])


# ---------------------------------------------------------------- BEFORE approval stays exactly as it was
def test_before_approval_state_is_unchanged(before):
    its = before.session_state["brief_items"]
    assert Counter(i["status"] for i in its) == {"Confirmed": 13, "Pending": 4, "Unclear": 1}
    props = before.session_state["scope_impact_proposals"]
    assert sum(p["approval_status"] == "Pending Approval" for p in props) == 5
    assert not any(p["approval_status"] == "Approved" for p in props)
    for title in ADDITIONS:
        it = items(before)[title]
        assert it["status"] == "Pending" and it["scope_approval_status"] == "Pending Approval"
        assert STALE.search(it["reason"])                       # honest pre-approval wording kept
        assert "not part of the approved scope until the change request is approved" in it["question"]
        assert it["acceptance_criteria"].startswith("To be defined after approval")
    assert not any("reason_pre_approval" in i for i in its)


def test_before_approval_deadline_stays_august_31_everywhere(before):
    for it in before.session_state["brief_items"]:
        if it.get("baseline_target_date"):
            assert it["target_date"] == BASELINE_DATE == it["baseline_target_date"]
            assert not any("[Auto] Target date" in h for h in it["history"])
    text = sow(before)
    assert "Approved revised target date" not in text
    assert re.search(rf"\| Final acceptance of all deliverables \|[^\n]*\| {BASELINE_DATE} \|", text)
    assert f"**Deadline:** {BASELINE_DATE}" in before.session_state["draft_brief_input"]
    assert "Active deadline" not in before.session_state["draft_brief_input"]


def test_before_approval_sow_excludes_unapproved_work(before):
    text = sow(before)
    scope = section(text, "## 3.", "## 4.")
    for title in ADDITIONS:
        assert f"### {title}" not in scope
    table = section(text, "### Sign-off schedule", "### Signatures")
    assert len([l for l in table.splitlines() if l.startswith("| Acceptance of:")]) == 13
    excl = section(text, "## 5.", "## 6.")
    assert "Original exclusions reversed" not in excl and "QR" in excl     # still an ACTIVE exclusion
    assert len([l for l in excl.splitlines() if l.startswith("- ") and "QR" in l]) == 1
    assert "pending approval" in section(text, "## 8.", "## 9.").lower() or "awaiting" in section(text, "## 8.", "## 9.").lower()
