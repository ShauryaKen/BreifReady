"""Regression coverage for reply-analysis problems seen in the user's latest snapshot."""
import json
import re
import types as pytypes

import test_ingestion_and_reliability as base
from briefready.services.followup import FOLLOWUP_DRAFT_PROMPT


ORIGINAL = (
    "Revamp the main analytics dashboard. It should feel modern and snappy on mobile. "
    "We need backend optimization so data loads smoothly, plus basic analytics tracking."
)
REPLY = (
    "1. UI Design Aesthetic: Nothing formal yet, just think clean, minimal, and "
    "Apple-esque—lots of whitespace, smooth transitions, and easy-to-read typography.\n"
    "2. Performance Speed: Let's aim for under 1.5 seconds on initial load, and make "
    "sure interactions feel instant (under 200ms).\n"
    "3. Responsive Design Devices: Definitely prioritize iOS Safari and Android Chrome "
    "(375px–430px viewports) and tablets.\n"
    "4. Backend Optimization: The main culprit is the /api/dashboard-feed endpoint—it's "
    "making way too many redundant calls. Let's also make sure the real-time sync uses "
    "WebSockets instead of polling so we don't hammer the server.\n"
    "5. Analytics Integration: Let's go with PostHog (I'll have our ops person send over "
    "the API key and staging credentials later today). Track user_login, "
    "dashboard_filter_applied, data_sync_triggered, and export_clicked.\n"
    "6. Deadline: Wednesday, December 9th at 2:00 PM IST for our live walkthrough."
)
BACKEND_QUOTE = (
    "4. Backend Optimization: The main culprit is the /api/dashboard-feed endpoint—it's "
    "making way too many redundant calls. Let's also make sure the real-time sync uses "
    "WebSockets instead of polling so we don't hammer the server."
)


class SnapshotRegressionBehaviour(base.Behaviour):
    def generate_content(self, model, contents, config):
        self.calls.append(model)
        self.prompts.append(contents)
        schema = re.search(r'"title":\s*"(\w+Response|\w+Analysis)"', contents).group(1)
        if schema == "InitialBriefResponse":
            body = {
                "project_summary": "Analytics dashboard revamp.",
                "items": [
                    base.item(
                        "Dashboard UX Revamp",
                        "feel modern and snappy on mobile",
                        "Unclear",
                        question="What style and performance targets should we use?",
                    ),
                    base.item(
                        "Backend Optimization",
                        "backend optimization so data loads smoothly",
                        "Unclear",
                        question="Which endpoint needs optimization?",
                    ),
                    base.item(
                        "Basic Analytics Tracking",
                        "basic analytics tracking",
                        "Missing",
                        question="Which analytics platform and events should be used?",
                    ),
                ],
                "deliverables_checklist": ["Dashboard revamp", "Backend optimization", "Analytics tracking"],
                "client_inputs_checklist": [],
                "client_followup_message": "Please clarify the open items.",
            }
        elif schema == "ScopeImpactAnalysis":
            body = {
                "overall_summary": "The reply clarifies the requested work and proposes a WebSocket migration.",
                "proposals": [
                    {
                        "title": "Backend Optimization Endpoint and WebSockets",
                        "category": "New Scope",
                        "source_quote": BACKEND_QUOTE,
                        "affected_requirement": "Backend Optimization",
                        "change_description": "Optimize the endpoint and replace polling with WebSockets.",
                        "effort_delta_days": 3,
                        "timeline_delta_days": 1,
                        "impact_rationale": "A technical change.",
                        "assumptions_and_risks": [],
                        "change_order_clause": "Subject to approval, change backend synchronization.",
                        "requires_approval": True,
                    },
                    {
                        "title": "Project Deadline",
                        "category": "Timeline Change",
                        "source_quote": "6. Deadline: Wednesday, December 9th at 2:00 PM IST for our live walkthrough.",
                        "affected_requirement": "New requirement",
                        "change_description": "Set the walkthrough date.",
                        "effort_delta_days": 2,
                        "timeline_delta_days": 3,
                        "impact_rationale": "A date was specified.",
                        "assumptions_and_risks": [],
                        "change_order_clause": "Subject to approval, set the walkthrough date.",
                        "requires_approval": True,
                    },
                ],
            }
        elif schema == "ReanalysisResponse":
            payload_text = contents.split("Existing Brief Items:\n", 1)[1].split(
                "\n\nThe text inside <client_reply>", 1
            )[0]
            existing = json.loads(payload_text)
            evidence = {
                "Dashboard UX Revamp": REPLY.split("\n")[0],
                "Backend Optimization": BACKEND_QUOTE,
                "Basic Analytics Tracking": next(
                    line for line in REPLY.splitlines() if line.startswith("5. Analytics")
                ),
            }
            updates = []
            for item in existing:
                title = item["title"]
                updates.append(
                    {
                        "item_id": item["id"],
                        "contradicts_prior_confirmation": False,
                        "contradiction_evidence_quote": "Not mentioned in latest reply",
                        "evidence_quote_from_reply": evidence.get(title, "Not mentioned in latest reply"),
                        "has_pending_dependency": title == "Basic Analytics Tracking",
                        "is_future_possibility": None,
                        "decomposed_sub_items": [],
                        "self_audit_check": "Exact quote checked.",
                        "new_status": "Pending" if title == "Basic Analytics Tracking" else "Confirmed",
                        "updated_reason": "The client provided current details.",
                        "resolution_note": "Updated from the client's reply.",
                        "updated_question": "Confirm credentials delivery." if title == "Basic Analytics Tracking" else None,
                    }
                )
            body = {
                "updated_project_summary": "Dashboard revamp, backend optimization, and PostHog analytics.",
                "existing_updates": updates,
                "newly_introduced_items": [],
                "updated_deliverables": ["Dashboard revamp", "Backend optimization", "Analytics tracking"],
                "updated_client_inputs": [],
                "client_followup_message": "Please confirm the remaining details.",
            }
        else:
            raise AssertionError(f"Unexpected model schema: {schema}")
        return pytypes.SimpleNamespace(text=json.dumps(body))


def test_latest_snapshot_failure_modes_are_reconciled(monkeypatch):
    at = base.click(base.boot(monkeypatch, SnapshotRegressionBehaviour()), "Analyze Request")
    at.session_state["raw_request_input"] = ORIGINAL
    at = base.click(at, "Analyze original request")
    assert not at.exception, at.exception
    at.session_state["reply_text_input"] = REPLY
    at = base.click(at, "Analyze this reply")
    assert not at.exception, at.exception

    items = {item["title"]: item for item in at.session_state["brief_items"]}
    assert items["Dashboard UX Revamp"]["status"] == "Confirmed"
    assert items["Backend Optimization"]["status"] == "Confirmed"
    assert "/api/dashboard-feed" in items["Backend Optimization"]["resolution_quote"]
    assert "WebSockets" not in items["Backend Optimization"]["resolution_quote"]
    assert items["Basic Analytics Tracking"]["client_dependency"] == "API key, Staging credentials"

    proposals = at.session_state["scope_impact_proposals"]
    backend = [p for p in proposals if p["affected_requirement"] == "Backend Optimization"]
    assert [p["category"] for p in backend] == ["Clarification", "New Scope"]
    assert backend[1]["effort_delta_days"] is None
    assert backend[1]["timeline_delta_days"] is None
    deadline = next(p for p in proposals if p["category"] == "Timeline Change")
    assert deadline["effort_delta_days"] is None
    assert deadline["timeline_delta_days"] is None
    assert at.session_state["followup_msg_input"] == FOLLOWUP_DRAFT_PROMPT
