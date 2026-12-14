from briefready.domain.scope import (
    extract_client_dependency_records,
    filter_explicit_client_inputs,
    is_commercial_term,
    is_intake_invitation,
    reply_quote_relevant_to_item,
    enforce_pending_proposal_language,
)
from briefready.services.reply_analysis import _split_backend_optimization_proposal
from briefready.services.completeness import completeness_followup_items
from briefready.services.completeness import assess_project_brief_completeness


def test_intake_invitation_is_not_a_specific_input_or_requirement():
    assert is_intake_invitation("Let me know what you need to kick things off!")
    assert filter_explicit_client_inputs(
        ["Repository access", "Design mockups", "PostHog API key"],
        "Let me know what you need to kick things off!",
    ) == []


def test_client_inputs_require_direct_source_support():
    source = "Analytics Integration: Use PostHog; I'll have our ops person send over the API key and staging credentials later today."
    records = extract_client_dependency_records(source, "Client Reply #1")

    assert [record["title"] for record in records] == [
        "API key",
        "Staging credentials",
    ]
    assert all(record["related_to"] == "Basic Analytics Tracking" for record in records)
    assert all(record["source_quote"] == source for record in records)


def test_technical_reply_quotes_match_existing_requirement_topics():
    assert reply_quote_relevant_to_item(
        "Backend Data Optimization",
        "The /api/dashboard-feed endpoint makes redundant calls; replace polling with WebSockets.",
    )
    assert reply_quote_relevant_to_item(
        "Basic Analytics Tracking",
        "Use PostHog to track user_login and export_clicked.",
    )
    assert reply_quote_relevant_to_item(
        "Dashboard UX Revamp",
        "Performance Speed: under 1.5 seconds on initial load and under 200ms interactions.",
    )
    assert reply_quote_relevant_to_item(
        "Backend Optimization",
        "The /api/dashboard-feed endpoint makes redundant calls.",
    )


def test_backend_endpoint_clarification_and_websocket_change_are_split():
    quote = (
        "4. Backend Optimization: The main culprit is the /api/dashboard-feed "
        "endpoint—it's making way too many redundant calls. Let's also make sure "
        "the real-time sync uses WebSockets instead of polling so we don't hammer the server."
    )
    proposals = _split_backend_optimization_proposal(
        {
            "title": "Backend Optimization Endpoint and WebSockets",
            "category": "New Scope",
            "source_quote": quote,
            "effort_delta_days": 3,
            "timeline_delta_days": 1,
        },
        quote,
    )

    assert [p["category"] for p in proposals] == ["Clarification", "New Scope"]
    assert "/api/dashboard-feed" in proposals[0]["source_quote"]
    assert "WebSockets" not in proposals[0]["source_quote"]
    assert "WebSockets" in proposals[1]["source_quote"]
    assert proposals[0]["effort_delta_days"] is None
    assert proposals[1]["effort_delta_days"] is None


def test_commercial_terms_are_distinguished_from_product_requirements():
    assert is_commercial_term("Fixed budget of ₹65,000 for the sprint")
    assert is_commercial_term("Two rounds of revisions after review")
    assert is_commercial_term("Revisions Policy: Two rounds after Wednesday's review")
    assert not is_commercial_term("Track dashboard_filter_applied in PostHog")


def test_brief_completeness_gaps_become_followup_candidates():
    items = completeness_followup_items(
        [
            {"name": "Budget", "status": "Missing", "detail": "Set a budget."},
            {"name": "Brand", "status": "Client dependency", "detail": "Assets are owed."},
            {"name": "Ownership", "status": "Partially specified", "detail": "Owner unclear."},
            {"name": "Deliverables", "status": "Specified", "detail": "Complete."},
        ]
    )

    assert [item["title"] for item in items] == ["Budget", "Brand", "Ownership"]
    assert [item["status"] for item in items] == ["Missing", "Pending", "Unclear"]
    assert "budget range" in items[0]["question"]
    assert "When can you share" in items[1]["question"]


def test_brief_completeness_updates_from_reply_deliverables_content_and_acceptance():
    original = {
        "label": "Original Client Request",
        "content": "Key Deliverables: High-fidelity Figma mockups and an interactive prototype. Budget: $1,200 fixed.",
    }
    reply = {
        "label": "Client Reply #1",
        "content": """Our product marketing manager will supply all finalized microcopy, pricing tier descriptions, and trust-badge text in a Notion doc tomorrow.

Deliverables & Handover:
One organized Figma file separated into design tokens, desktop screens, and mobile screens.
A clickable Figma prototype linking the full flow.
Exportable SVG icons and a brief walkthrough for the development team.

Acceptance Criteria & Sign-off: Completion requires:
Full responsive parity at 1440px desktop and 375px mobile without horizontal overflow.
All interactive states designed, including validation errors.
WCAG AA color contrast compliance.
Sign-off happens once the engineer confirms the file is dev-ready and I approve the final prototype.""",
    }

    records = assess_project_brief_completeness(original, [reply])
    statuses = {record["name"]: record["status"] for record in records}
    sources = {record["name"]: record["source"] for record in records}

    assert statuses["Deliverables"] == "Specified"
    assert sources["Deliverables"] == "Client Reply #1"
    assert statuses["Content"] == "Client dependency"
    assert statuses["Definition of Done"] == "Specified"
    assert statuses["Budget"] == "Specified"  # Retained from original source.

    followups = completeness_followup_items(records)
    assert "Deliverables" not in {item["title"] for item in followups}
    assert "Definition of Done" not in {item["title"] for item in followups}
    assert "Content" in {item["title"] for item in followups}


def test_clarification_language_does_not_claim_approval_is_required():
    proposal = enforce_pending_proposal_language(
        {
            "category": "Clarification",
            "change_description": "The dashboard style is clean and minimal.",
            "change_order_clause": "Subject to approval, the style is clean and minimal.",
            "effort_delta_days": 1,
            "timeline_delta_days": 2,
        }
    )

    assert proposal["approval_status"] == "Not Required"
    assert not proposal["requires_approval"]
    assert "Subject to approval" not in proposal["change_order_clause"]
    assert proposal["effort_delta_days"] is None
