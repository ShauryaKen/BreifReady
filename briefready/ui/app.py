import html
import json
import re
import traceback
from typing import Optional

import streamlit as st

from briefready_core import (
    MEASURABLE_METRIC_RE,
    VAGUE_UX_TERMS_RE,
    build_followup_message,
    md_escape,
    now_ts as _core_now_ts,
    wrap_untrusted,
)
from briefready.ingestion.parsers import combine_uploaded_sources, extract_uploaded_source
from briefready.domain.scope import (
    dedupe_client_inputs,
    extract_client_dependency_records,
    is_client_dependency_statement,
    enforce_pending_proposal_language,
    normalize_dependency_key,
    proposal_matches_item,
    reply_quote_relevant_to_item,
    is_commercial_term,
)
from briefready.domain.evidence import (
    apply_deterministic_guardrails,
    classify_access_stage,
    find_evidence_location,
    is_conditional_or_future,
    is_placeholder_evidence,
    is_rejected_or_negated,
    source_for_item,
    verify_item_quote,
    verify_verbatim_quote,
)
from briefready.ui.exports import render_export_buttons
from briefready.ui.requirements import (
    render_analyzed_brief_board as _render_analyzed_brief_board,
    render_project_brief_completeness as _render_project_brief_completeness,
    render_scope_card as _render_scope_card,
)
from briefready.services.completeness import (
    assess_project_brief_completeness,
    completeness_followup_items,
)
from briefready.services.followup import FOLLOWUP_DRAFT_PROMPT
from briefready.services.analysis import (
    InitialAnalysisDependencies,
    run_initial_analysis as _run_initial_analysis,
)
from briefready.services.reply_analysis import (
    ReplyAnalysisDependencies,
    _normalize_decision_quote,
    analyze_scope_change_impact as _analyze_scope_change_impact,
    run_reply_reanalysis as _run_reply_reanalysis,
)
from briefready.services.scope import (
    ScopeDependencies,
    _approved_reason_text as _service_approved_reason_text,
    approved_scope_deliverables as _service_approved_scope_deliverables,
    current_schedule_note as _service_current_schedule_note,
    merge_duplicate_proposal_items as _service_merge_duplicate_proposal_items,
    rebuild_approved_scope_state as _service_rebuild_approved_scope_state,
    sync_item_deadlines as _service_sync_item_deadlines,
)
from briefready.services.snapshots import (
    SnapshotDependencies,
    build_json_snapshot as _build_json_snapshot,
    load_json_snapshot as _load_json_snapshot,
)
from briefready.services.sow import (
    _has_real_acceptance_criteria,
    _revised_deadline,
    _readiness_text,
    build_statement_of_work as _build_statement_of_work,
    extract_deadline,
)
from briefready.domain.requirements import (
    decompose_compound_item,
    ChangeCategory,
    ExistingItemUpdate,
    ExtractedItem,
    InitialBriefResponse,
    ReanalysisResponse,
    ScopeImpactAnalysis,
    ScopeImpactProposal,
    SimulatedSampleReplyResponse,
    StatusType,
    SubRequirementSpec,
    TargetedReplyResponse,
    recompute_project_summary,
)
from briefready.infrastructure.workspace import (
    autosave_workspace as _autosave_workspace,
    delete_autosave as _delete_autosave,
    try_restore_workspace as _try_restore_workspace,
)
from briefready.ai.client import (
    call_structured,
)

# ---------------------------------------------------------------------------
# 1. Page Config & Semantic Color Scheme (Confirmed / Pending / Unclear / Missing)
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="BriefReady — AI Scope & Brief Auditor",
    layout="wide",
)

st.markdown(
    """<style>
@import url('https://fonts.googleapis.com/css2?family=Material+Symbols+Rounded:opsz,wght,FILL,GRAD@20..48,500,0,0');
.material-symbols-rounded { font-family: 'Material Symbols Rounded'; font-weight: normal; font-style: normal; font-size: 1.05em; line-height: 1; vertical-align: -0.12em; display: inline-block; white-space: nowrap; }
.sec-confirmed {
    border-left: 5px solid #22c55e;
    background: rgba(34, 197, 94, 0.14);
    padding: 10px 14px;
    border-radius: 6px;
    margin-bottom: 10px;
}
.sec-pending {
    border-left: 5px solid #3b82f6;
    background: rgba(59, 130, 246, 0.14);
    padding: 10px 14px;
    border-radius: 6px;
    margin-bottom: 10px;
}
.sec-unclear {
    border-left: 5px solid #f59e0b;
    background: rgba(245, 158, 11, 0.14);
    padding: 10px 14px;
    border-radius: 6px;
    margin-bottom: 10px;
}
.sec-missing {
    border-left: 5px solid #ef4444;
    background: rgba(239, 68, 68, 0.14);
    padding: 10px 14px;
    border-radius: 6px;
    margin-bottom: 10px;
}
.sec-future {
    border-left: 5px solid #a855f7;
    background: rgba(168, 85, 247, 0.14);
    padding: 10px 14px;
    border-radius: 6px;
    margin-bottom: 10px;
}
.card-confirmed {
    border: 1px solid rgba(34, 197, 94, 0.25);
    border-left: 4px solid #22c55e;
    background: rgba(34, 197, 94, 0.06);
    padding: 10px 14px;
    border-radius: 6px;
    margin-bottom: 8px;
}
.card-pending {
    border: 1px solid rgba(59, 130, 246, 0.25);
    border-left: 4px solid #3b82f6;
    background: rgba(59, 130, 246, 0.06);
    padding: 10px 14px;
    border-radius: 6px;
    margin-bottom: 8px;
}
.card-unclear {
    border: 1px solid rgba(245, 158, 11, 0.25);
    border-left: 4px solid #f59e0b;
    background: rgba(245, 158, 11, 0.06);
    padding: 10px 14px;
    border-radius: 6px;
    margin-bottom: 8px;
}
.card-missing {
    border: 1px solid rgba(239, 68, 68, 0.25);
    border-left: 4px solid #ef4444;
    background: rgba(239, 68, 68, 0.06);
    padding: 10px 14px;
    border-radius: 6px;
    margin-bottom: 8px;
}
.card-future {
    border: 1px solid rgba(168, 85, 247, 0.25);
    border-left: 4px solid #a855f7;
    background: rgba(168, 85, 247, 0.06);
    padding: 10px 14px;
    border-radius: 6px;
    margin-bottom: 8px;
}
.badge-confirmed { color: #16a34a; font-weight: 700; font-size: 0.95rem; }
.badge-pending   { color: #2563eb; font-weight: 700; font-size: 0.95rem; }
.badge-unclear   { color: #d97706; font-weight: 700; font-size: 0.95rem; }
.badge-missing   { color: #dc2626; font-weight: 700; font-size: 0.95rem; }
.badge-future    { color: #9333ea; font-weight: 700; font-size: 0.95rem; }
.quote-text      { font-style: italic; opacity: 0.92; margin: 6px 0; }
.meta-line       { margin-top: 6px; font-size: 0.92rem; }
.reply-quote     { margin-top: 6px; font-size: 0.92rem; font-style: italic; opacity: 0.95; }
.thread-ts       { text-align: right; font-size: 0.78rem; opacity: 0.68; margin-bottom: 4px; }

.flow-box {
    border: 1px solid rgba(148, 163, 184, 0.35);
    background: rgba(148, 163, 184, 0.08);
    border-radius: 10px;
    padding: 16px;
    height: 100%;
}
.flow-step {
    font-size: 0.78rem;
    font-weight: 700;
    letter-spacing: 0.04em;
    text-transform: uppercase;
    color: #3b82f6;
    margin-bottom: 6px;
}
.flow-title {
    font-size: 1.05rem;
    font-weight: 700;
    margin-bottom: 8px;
}
.flow-desc {
    font-size: 0.9rem;
    opacity: 0.9;
    line-height: 1.45;
}
.flow-arrow {
    display: flex;
    align-items: center;
    justify-content: center;
    height: 100%;
    min-height: 110px;
    font-size: 1.8rem;
    font-weight: 700;
    color: #64748b;
}
.hero-sub {
    font-size: 1.02rem;
    opacity: 0.88;
    margin-top: -4px;
    margin-bottom: 14px;
}

/* Home page */
.home-hero{border:1px solid rgba(148,163,184,.28);border-radius:22px;padding:clamp(28px,5vw,58px);margin:18px 0 30px;background:radial-gradient(circle at 88% 12%,rgba(59,130,246,.15),transparent 28%),radial-gradient(circle at 8% 100%,rgba(16,185,129,.11),transparent 32%),linear-gradient(135deg,rgba(148,163,184,.10),rgba(148,163,184,.035));}
.home-eyebrow{display:inline-flex;align-items:center;gap:8px;padding:6px 11px;border:1px solid rgba(59,130,246,.28);border-radius:999px;color:#2563eb;background:rgba(59,130,246,.08);font-size:.78rem;font-weight:750;letter-spacing:.07em;text-transform:uppercase;margin-bottom:17px;}
.home-title{font-size:clamp(2.2rem,4.3vw,3.65rem);line-height:1.08;font-weight:820;letter-spacing:-.045em;max-width:900px;margin:0 0 18px;}
.home-title span{color:#2563eb}.home-lead{max-width:790px;font-size:1.12rem;line-height:1.65;opacity:.82;margin-bottom:24px}
.home-proof-row{display:flex;flex-wrap:wrap;gap:10px;margin-top:27px}.home-proof{display:inline-flex;gap:8px;align-items:center;padding:8px 12px;border-radius:10px;background:rgba(148,163,184,.10);border:1px solid rgba(148,163,184,.2);font-size:.86rem}
.home-section-kicker{color:#2563eb;font-size:.76rem;font-weight:800;letter-spacing:.1em;text-transform:uppercase;margin-bottom:7px}.home-section-title{font-size:1.75rem;font-weight:780;letter-spacing:-.025em;margin:0 0 7px}.home-section-copy{opacity:.76;max-width:760px;margin-bottom:20px;line-height:1.55}
.home-step{height:100%;min-height:230px;padding:21px;margin-bottom:32px;border:1px solid rgba(148,163,184,.28);border-radius:16px;background:rgba(148,163,184,.065)}.home-step-top{display:flex;justify-content:space-between;align-items:center;margin-bottom:20px}.home-step-num{font-size:.76rem;color:#2563eb;font-weight:800;letter-spacing:.08em}.home-step-icon{width:42px;height:42px;border-radius:12px;display:grid;place-items:center;color:#2563eb;background:rgba(59,130,246,.11);font-size:1.35rem}.home-step-title{font-size:1.08rem;font-weight:760;margin-bottom:8px}.home-step-desc{font-size:.91rem;line-height:1.55;opacity:.78}
.home-detail{height:100%;padding:19px;border:1px solid rgba(148,163,184,.25);border-radius:14px;background:rgba(148,163,184,.045)}.home-detail-title{font-weight:760;margin:8px 0 5px}.home-detail-copy{font-size:.9rem;line-height:1.5;opacity:.78}.home-icon{color:#2563eb;font-size:1.35rem;vertical-align:-.2em}.home-bottom{margin:28px 0 8px;padding:24px 26px;border-radius:16px;background:linear-gradient(110deg,rgba(37,99,235,.10),rgba(16,185,129,.07));border:1px solid rgba(59,130,246,.18)}
@media(max-width:800px){.home-step{min-height:0}.home-hero{padding:26px 22px}}
</style>""",
    unsafe_allow_html=True,
)






# Verify these names against the models your API key can use. At runtime the app intersects
# this list with client.models.list() and skips unavailable names; override without code
# changes via the GEMINI_MODELS secret / env var (comma-separated, in priority order).



















# ---------------------------------------------------------------------------
# 3. Deterministic Verification, Access State Machine & Decomposition Layer
# ---------------------------------------------------------------------------

PENDING_BLOCKER_PATTERNS = (
    r"\blater today\b",
    r"\btomorrow\b",
    r"\bend of day\b",
    r"\bwaiting on\b",
    r"\bstill finalizing\b",
    r"\bdouble[- ]check\b",
    r"\bkeep you posted\b",
    r"\bhaven'?t sent\b",
    r"\bhasn'?t sent\b",
    r"\bsend (it |them |that )?over\b",
    r"\bwill share\b",
    r"\bpending sign[- ]?off\b",
    r"\bpending approval\b",
    r"\bbeing prepared\b",
    r"\bin progress\b",
    r"\bneed(s)? access\b",
    r"\bnot (yet )?(provided|shared|sent|received)\b",
)

ACCESS_INVITE_ONLY_PATTERNS = (
    r"\binvited you\b",
    r"\binvitation (has been |was )?sent\b",
    r"\bsent (you )?(an |the )?invite\b",
    r"\bcheck whether you can access\b",
    r"\bconfirm (if|whether) you (can |have )?access\b",
    r"\bawaiting access\b",
)

ACCESS_VERIFIED_PATTERNS = (
    r"\baccess (is )?(verified|confirmed|working|granted)\b",
    r"\blogged in successfully\b",
    r"\bcan access the admin\b",
)

REJECTION_PATTERNS = (
    r"\bdon'?t need\b",
    r"\bdo not need\b",
    r"\bskip (this|that|it)\b",
    r"\bnot in scope\b",
    r"\bout of scope\b",
    r"\bdecided against\b",
    r"\bno longer needed\b",
    r"\bdrop (this|that|it)\b",
)
















































SAMPLE_INITIAL_REQUEST = """Subject: Quick updates & next steps for the platform

Hi Shaurya,

Hope you're having a good week.

We just wrapped up an internal sync with the stakeholders and wanted to get the ball rolling on revamping our main analytics dashboard ahead of next week's investor demo. Right now the team feels the current flow needs to feel a bit more "modern" and intuitive, and it has to be super snappy even when folks check it on the go.

We also need some backend optimization done so data loads smoothly, plus basic analytics tracking hooked up so we know how people use it. Let's try to wrap this up early next week if possible—let me know what you need to kick things off!"""

SAMPLE_CLIENT_REPLY = """Subject: Re: Quick updates & next steps for the platform

Hey Shaurya,

Thanks for the fast turnaround! Here are the answers so you can get moving:
1. UI Design Aesthetic: Nothing formal yet, just think clean, minimal, and Apple-esque—lots of whitespace, smooth transitions, and easy-to-read typography. We trust your creative judgment here!
2. Performance Speed: Let's aim for under 1.5 seconds on initial load, and make sure interactions feel instant (under 200ms).
3. Responsive Design Devices: Definitely prioritize iOS Safari and Android Chrome (375px–430px viewports) and tablets.
4. Backend Optimization: The main culprit is the /api/dashboard-feed endpoint—it's making way too many redundant calls. Let's also make sure the real-time sync uses WebSockets instead of polling so we don't hammer the server.
5. Analytics Integration: Let's go with PostHog (I'll have our ops person send over the API key and staging credentials later today). Track user_login, dashboard_filter_applied, data_sync_triggered, and export_clicked.
6. Deadline: Wednesday, December 9th at 2:00 PM IST for our live walkthrough.
7. Project Budget: Fixed budget of ₹65,000 (or $800 USD) for this sprint. Let me know if that aligns with your scope estimate.
8. Revisions Policy: Two rounds of revisions after Wednesday's review before we freeze the build for the investors.

Best,
Alex Mercer"""

PREANALYZED_EXAMPLE_REQUEST = """Subject: Revamp our client portal & billing status view

Hi Shaurya,

We want to refresh our client portal before next month's rollout so clients can check invoice status, download receipts, and message their account manager in one place. Right now the portal feels dated and clunky, and mobile users complain it's slow.

We'd also like automated payment reminders if possible, though we can hold off on custom reporting exports until Phase 2 if budget gets tight. Let me know what's unclear or missing before we start!"""


def build_preanalyzed_example_bundle() -> dict:
    ts = "2026-12-12 09:00"
    items = [
        {
            "id": 1,
            "title": "Invoice Status & Receipts",
            "status": "Confirmed",
            "access_stage": "not_applicable",
            "quote": "check invoice status, download receipts",
            "initial_quote": "check invoice status, download receipts",
            "quote_verified": True,
            "reason": "Client explicitly requested viewing invoice statuses and downloading receipts inside the portal.",
            "question": None,
            "is_future_possibility": False,
            "resolution": "",
            "resolution_source": "",
            "resolution_quote": "",
            "history": [
                f"[{ts}] Initial extraction as Confirmed (Explicit feature scope stated in request)."
            ],
        },
        {
            "id": 2,
            "title": "Staging & Billing API Access",
            "status": "Pending",
            "access_stage": "invitation_sent",
            "quote": "check invoice status, download receipts",
            "initial_quote": "check invoice status, download receipts",
            "quote_verified": True,
            "reason": "Staging environment, test billing data, and account manager inbox details have not been shared yet.",
            "question": "Can you share staging access, sample invoice/receipt records, and confirm which inbox handles account manager messages?",
            "is_future_possibility": False,
            "resolution": "",
            "resolution_source": "",
            "resolution_quote": "",
            "history": [
                f"[{ts}] Initial extraction as Pending (Awaiting staging credentials and sample data)."
            ],
        },
        {
            "id": 3,
            "title": "Dated & Clunky UI + Slow Mobile",
            "status": "Unclear",
            "access_stage": "not_applicable",
            "quote": "feels dated and clunky, and mobile users complain it's slow.",
            "initial_quote": "feels dated and clunky, and mobile users complain it's slow.",
            "quote_verified": True,
            "reason": "Subjective complaints ('dated', 'clunky', 'slow') lack concrete target viewports, design references, or page-load benchmarks.",
            "question": "What target load time (e.g., <2s) and key screens/devices should we prioritize first?",
            "is_future_possibility": False,
            "resolution": "",
            "resolution_source": "",
            "resolution_quote": "",
            "history": [
                f"[{ts}] Initial extraction as Unclear (Vague UX and performance phrasing without measurable targets)."
            ],
        },
        {
            "id": 4,
            "title": "Rollout Deadline & Budget",
            "status": "Missing",
            "access_stage": "not_applicable",
            "quote": "",
            "initial_quote": "",
            "quote_verified": False,
            "reason": "The request mentions 'next month's rollout' but specifies no exact launch date, milestone dates, or sprint budget.",
            "question": "What is the exact target rollout date, and do you have a fixed budget or rate cap for this sprint?",
            "is_future_possibility": False,
            "resolution": "",
            "resolution_source": "",
            "resolution_quote": "",
            "history": [
                f"[{ts}] Initial extraction as Missing (Exact deadline and budget not stated in request)."
            ],
        },
        {
            "id": 5,
            "title": "Custom Reporting Exports",
            "status": "Unclear",
            "access_stage": "not_applicable",
            "quote": "hold off on custom reporting exports until Phase 2 if budget gets tight.",
            "initial_quote": "hold off on custom reporting exports until Phase 2 if budget gets tight.",
            "quote_verified": True,
            "reason": "Marked as conditional/Phase 2 depending on budget—excluded from core Round/Sprint 1 scope until approved.",
            "question": None,
            "is_future_possibility": True,
            "resolution": "",
            "resolution_source": "",
            "resolution_quote": "",
            "history": [
                f"[{ts}] Initial extraction as Future / Conditional Scope (Conditional Phase 2 item)."
            ],
        },
    ]
    for item in items:
        item["quote_source_id"] = "original"
        item["initial_quote_source_id"] = "original"
        item["initial_quote_verified"] = item["quote_verified"]

    summary = (
        "Refresh the client portal so users can view invoice statuses, download receipts, "
        "and message their account manager ahead of rollout. "
        "(Confirmed: Invoice Status & Receipts. Pending: Staging & Billing API Access.)"
    )
    deliverables = [
        "Updated client portal UI with invoice status view and receipt download",
        "Account manager messaging panel in portal",
        "Mobile layout and performance improvements",
    ]
    client_inputs = [
        "Staging environment access and test billing/receipt records",
        "Account manager routing rules / support inbox details",
        "Exact rollout target date and approved budget",
    ]
    followup = (
        "Hi there,\n\n"
        "Thanks for sharing the portal goals! Before we lock scope and start building, could you clarify:\n"
        "1. Timeline & Budget: What is your exact target launch date next month, and what budget range are we working with?\n"
        "2. Speed & UI Priorities: What load-time target (e.g., under 2s) and top screens matter most for mobile users?\n"
        "3. Access & Routing: Can you share staging access, sample receipts, and where account manager messages should go?\n\n"
        "Best,\nShaurya"
    )
    return {
        "project_summary": summary,
        "original_request_record": {
            "id": "original",
            "label": "Example Client Request",
            "timestamp": ts,
            "content": PREANALYZED_EXAMPLE_REQUEST,
        },
        "reply_records": [],
        "brief_items": items,
        "deliverables": deliverables,
        "client_inputs": client_inputs,
        "followup_msg_input": followup,
    }


# ---------------------------------------------------------------------------
# 5. Session State, JSON Snapshot & Helper Builders
# ---------------------------------------------------------------------------
def now_ts() -> str:
    """Timestamp with an explicit timezone (default IST; override with BRIEFREADY_TZ)."""
    return _core_now_ts()
















def init_state():
    defaults = {
        "active_view": "home",  # "home" | "analyze" | "example"
        "raw_request_input": "",
        "reply_text_input": "",
        "original_request_record": None,
        "reply_records": [],
        "clear_reply_next_run": False,
        "initial_analysis_error": "",
        "reply_analysis_error": "",
        "upload_epoch": 0,
        "project_summary": "",
        "brief_items": [],
        "deliverables": [],
        "client_inputs": [],
        "client_dependencies": [],
        "followup_msg_input": "",
        "draft_brief_input": "",
        "sow_input": "",
        "sow_autogen": "",
        "json_snapshot_text": "",
        "last_error_tb": "",
        "next_id": 1,
        "scope_impact_proposals": [],
        "scope_impact_summary": "",
        "original_baseline": None,
        "approval_decisions": [],
        "declined_items": [],
        "last_model_used": "",
        "followup_autogen": "",
        "ws_checked": False,
        "restored_notice": False,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v

    if st.session_state.clear_reply_next_run:
        st.session_state.reply_text_input = ""
        st.session_state.clear_reply_next_run = False


init_state()


def get_open_problem_items() -> list[dict]:
    return [
        it
        for it in st.session_state.brief_items
        if not it.get("is_future_possibility")
        and it["status"] in ("Pending", "Unclear", "Missing")
    ]


def get_completeness_followup_items() -> list[dict]:
    records = assess_project_brief_completeness(
        st.session_state.get("original_request_record"),
        st.session_state.get("reply_records", []),
    )
    return completeness_followup_items(records)


def select_followup_items(keys: list[str]) -> None:
    """Select every requirement and brief-completeness follow-up candidate."""
    for key in keys:
        st.session_state[key] = True


def get_future_possibility_items() -> list[dict]:
    return [
        it for it in st.session_state.brief_items if it.get("is_future_possibility")
    ]


def build_markdown_brief_from_data(
    summary: str,
    items: list[dict],
    deliverables: list[str],
    client_inputs: list[str],
    client_dependencies: Optional[list[dict]] = None,
    schedule_note: str = "",
) -> str:
    lines = ["# Project Scope & Draft Brief", ""]
    if summary:
        lines += [f"**Summary:** {summary}", ""]
    if schedule_note:
        lines += [schedule_note, ""]

    for status in ("Confirmed", "Pending", "Unclear", "Missing"):
        group = [
            it
            for it in items
            if not it.get("is_future_possibility") and it["status"] == status
        ]
        lines.append(f"## {status} ({len(group)})")
        if not group:
            lines.append("- None")
        for it in group:
            lines.append(f"- **{it['title']}**: {it['reason']}")
            lines.append(f'  - *Requirement Evidence:* "{it["quote"]}"')
            if it.get("acceptance_criteria"):
                lines.append(f"  - *Acceptance Criteria:* {it['acceptance_criteria']}")
            if it.get("client_dependency"):
                lines.append(f"  - *Client Dependency:* {it['client_dependency']}")
            if it.get("priority"):
                lines.append(f"  - *Priority:* {it['priority']}")
            if it.get("target_date"):
                base_td = it.get("baseline_target_date")
                shown = (
                    f" (original baseline: {base_td})"
                    if base_td and base_td != it["target_date"]
                    else ""
                )
                lines.append(f"  - *Target Date:* {it['target_date']}{shown}")
            if it.get("initial_quote") and it["initial_quote"] != it["quote"]:
                lines.append(f'  - *Initial Quote:* "{it["initial_quote"]}"')
            if it.get("resolution"):
                lines.append(f"  - *Latest Update:* {it['resolution']}")
        lines.append("")

    future_items = [it for it in items if it.get("is_future_possibility")]
    lines.append(f"## Future / Conditional Possibilities ({len(future_items)})")
    if not future_items:
        lines.append("- None")
    for f_it in future_items:
        lines.append(f"- **{f_it['title']}**: {f_it['reason']}")
        lines.append(f'  - *Quote:* "{f_it["quote"]}"')
    lines.append("")

    open_probs = [
        it
        for it in items
        if not it.get("is_future_possibility")
        and it["status"] in ("Pending", "Unclear", "Missing")
    ]
    lines.append("## Open Pending, Unclear & Missing Items")
    if not open_probs:
        lines.append("- None! All active scope items confirmed and unblocked.")
    for p in open_probs:
        q_part = f" — *Question:* {p['question']}" if p.get("question") else ""
        lines.append(f"- **[{p['status']}] {p['title']}**: {p['reason']}{q_part}")
    lines.append("")

    lines.append(
        "## Developer Deliverables Checklist (approved scope; boxes track implementation, not approval)"
    )
    if not deliverables:
        lines.append("- None")
    for d in deliverables:
        lines.append(f"- [ ] {d}")
    lines.append("")

    proposals = st.session_state.get("scope_impact_proposals", [])
    if proposals:
        lines.append("## Change Requests (not automatically part of approved scope)")
        for proposal in proposals:
            lines.append(
                f"- **[{proposal.get('approval_status', 'Pending Approval')}] {proposal.get('title', 'Proposed change')}** — {proposal.get('change_description', '')}"
            )
        lines.append("")

    lines.append("## Client-Provided Inputs & Dependencies")
    if not client_inputs:
        lines.append("- None")
    for c_in in client_inputs:
        lines.append(f"- [ ] {c_in}")
    if client_dependencies:
        lines.append("\n## Conditional Client Dependencies")
        for dep in client_dependencies:
            lines.append(
                f"- **{dep.get('status', 'Pending Client Input')}:** {dep.get('title', 'Client dependency')} — {dep.get('description', '')}"
            )
            if dep.get("condition"):
                lines.append(f"  - *Condition:* {dep['condition']}")
            if dep.get("source_quote"):
                lines.append(
                    f'  - *Evidence ({dep.get("source_reply", "client")}):* "{dep["source_quote"]}"'
                )
    lines.append("")

    return "\n".join(lines)


def build_markdown_brief() -> str:
    return build_markdown_brief_from_data(
        st.session_state.project_summary,
        st.session_state.brief_items,
        st.session_state.deliverables,
        st.session_state.client_inputs,
        st.session_state.get("client_dependencies", []),
        schedule_note=current_schedule_note(),
    )






















def build_statement_of_work() -> str:
    return _build_statement_of_work(st.session_state)




def build_json_snapshot() -> str:
    return _build_json_snapshot(st.session_state, now_ts)


def _snapshot_dependencies():
    return SnapshotDependencies(
        apply_deterministic_guardrails=apply_deterministic_guardrails,
        build_markdown_brief_from_data=build_markdown_brief_from_data,
        derive_legacy_baseline=derive_legacy_baseline,
        ensure_original_baseline_deadline=ensure_original_baseline_deadline,
        now_ts=now_ts,
        rebuild_approved_scope_state=rebuild_approved_scope_state,
        source_for_item=source_for_item,
        sync_generated_outputs=sync_generated_outputs,
        validate_original_baseline=validate_original_baseline,
        verify_item_quote=verify_item_quote,
    )


def load_json_snapshot(raw_json: str):
    return _load_json_snapshot(raw_json, st.session_state, _snapshot_dependencies())


def sync_generated_outputs():
    st.session_state.draft_brief_input = build_markdown_brief()

    # Keep an automatically generated SOW synchronized with approval, revocation,
    # reply, and snapshot-rebuild events. Do not silently overwrite a SOW the user
    # has edited manually: compare it with the last generated version first.
    current_sow = st.session_state.get("sow_input", "")
    last_generated_sow = st.session_state.get("sow_autogen", "")
    if current_sow and current_sow == last_generated_sow:
        refreshed_sow = build_statement_of_work()
        st.session_state.sow_input = refreshed_sow
        st.session_state.sow_autogen = refreshed_sow

    st.session_state.json_snapshot_text = build_json_snapshot()
    autosave_workspace()


def record_declined_item(title: str, quote: str, source_label: str, source_text: str):
    """Keep client-declined items on record (they become SoW exclusions) instead of dropping them."""
    _, canonical = verify_verbatim_quote(quote or "", source_text or "")
    records = st.session_state.setdefault("declined_items", [])
    if any(r.get("title") == title and r.get("quote") == canonical for r in records):
        return
    records.append(
        {
            "title": title,
            "quote": canonical,
            "source": source_label,
            "timestamp": now_ts(),
        }
    )


MANUAL_STATUS_CHOICES = ("Confirmed", "Pending", "Unclear", "Missing")


def manual_set_status(
    item_id: int, new_status: str, reason: str, label: str = "Override"
):
    """Freelancer-driven reopen/override. Always logged with a reason; flows into the SoW."""
    ts = now_ts()
    for it in st.session_state.brief_items:
        if it.get("id") != item_id:
            continue
        old = it.get("status")
        it["status"] = new_status
        it["manual_override"] = {
            "from": old,
            "to": new_status,
            "reason": reason.strip(),
            "timestamp": ts,
        }
        if new_status == "Confirmed":
            it["question"] = None
        elif not it.get("question"):
            it["question"] = (
                f"Could you confirm or clarify '{it.get('title', 'this item')}'?"
            )
        it.setdefault("history", []).append(
            f"[{ts}] [Manual {label}] {old} → {new_status}. Reason: {reason.strip()}"
        )
        break
    rebuild_approved_scope_state()
    sync_generated_outputs()


def render_manual_controls(it: dict):
    """One-click Reopen for confirmed items, plus a reasoned status override for any item."""
    iid = it.get("id")
    if iid is None:
        return
    n = len(it.get("history", []))
    if it.get("status") == "Confirmed":
        if st.button(
            "Reopen item",
            key=f"reopen_{iid}_{n}",
            help="Moves this item back to Unclear so it drops out of the SoW until it is confirmed again.",
        ):
            manual_set_status(
                iid, "Unclear", "Reopened by the service provider.", "Reopen"
            )
            st.rerun()
    with st.expander("Override status", expanded=False):
        choices = list(MANUAL_STATUS_CHOICES)
        new_status = st.selectbox(
            "New status",
            choices,
            index=choices.index(it.get("status")) if it.get("status") in choices else 0,
            key=f"ovr_status_{iid}_{n}",
        )
        reason = st.text_input(
            "Reason (required; recorded in the history and shown in the SoW)",
            key=f"ovr_reason_{iid}_{n}",
        )
        if st.button("Apply override", key=f"ovr_apply_{iid}_{n}"):
            if not reason.strip():
                st.warning("Please give a reason so the change is auditable.")
            elif new_status == it.get("status"):
                st.info("The item already has that status.")
            else:
                manual_set_status(iid, new_status, reason, "Override")
                st.rerun()


@st.cache_data(show_spinner=False, max_entries=16)




def validate_original_baseline(
    original_record: dict | None,
    reply_records: list[dict],
    baseline: dict | None = None,
) -> None:
    """Reject snapshots where the alleged original request is actually a later reply.

    We cannot reconstruct a missing original request from a reply; failing loudly is
    safer than silently treating the changed scope as the immutable baseline.
    """
    if not original_record or not isinstance(original_record.get("content"), str):
        raise ValueError(
            "This project has no recoverable original client request. Start a new project from the initial request before adding client replies."
        )
    original_text = original_record["content"].strip()
    for reply in reply_records:
        if isinstance(reply, dict) and isinstance(reply.get("content"), str):
            if original_text and original_text == reply["content"].strip():
                raise ValueError(
                    "Baseline integrity check failed: the original request is identical to a later client reply. The original request was overwritten or the reply was submitted as the initial request. Start a fresh project with the original client request, then add this text under Client Replies. The missing original scope cannot be safely reconstructed from this snapshot."
                )
    if baseline is not None and not isinstance(baseline, dict):
        raise ValueError("Invalid original baseline: expected an object.")


def normalize_requirement_title(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", " ", str(value).lower()).strip()
    for prefix in ("the ", "a ", "an "):
        if value.startswith(prefix):
            value = value[len(prefix) :]
    return value


def is_existing_requirement_restatement(
    candidate: str, existing_items: list[dict]
) -> bool:
    """Avoid spawning new requirements when a reply merely reaffirms existing scope."""
    c = normalize_requirement_title(candidate)
    if not c:
        return False
    aliases = {
        "backend data optimization": {
            "backend",
            "data",
            "api",
            "endpoint",
            "dashboard feed",
            "redundant calls",
            "websocket",
            "polling",
            "real time sync",
            "load",
        },
        "basic analytics tracking": {
            "analytics",
            "posthog",
            "tracking",
            "track",
            "event",
            "user login",
            "dashboard filter",
            "data sync",
            "export clicked",
        },
        "dashboard ui revamp": {
            "dashboard",
            "ui",
            "design",
            "aesthetic",
            "typography",
            "responsive",
            "performance",
            "mobile",
        },
        "product catalogue": ("product", "catalogue"),
        "customer registration": ("customer", "registration"),
        "shopping cart": ("shopping", "cart"),
        "order management": ("order", "management"),
        "admin dashboard": ("admin", "dashboard"),
    }
    for item in existing_items:
        title = normalize_requirement_title(item.get("title", ""))
        if c == title or c in title or title in c:
            return True
        for label, tokens in aliases.items():
            if c == label and all(token in title for token in tokens):
                return True
    return False


def _scope_dependencies():
    return ScopeDependencies(
        extract_client_dependency_records=extract_client_dependency_records,
        derive_legacy_baseline=derive_legacy_baseline,
        now_ts=now_ts,
        _revised_deadline=_revised_deadline,
        _normalize_decision_quote=_normalize_decision_quote,
        extract_deadline=extract_deadline,
        _has_real_acceptance_criteria=_has_real_acceptance_criteria,
        _readiness_text=_readiness_text,
    )


def rebuild_approved_scope_state() -> None:
    return _service_rebuild_approved_scope_state(st.session_state, _scope_dependencies())


def sync_item_deadlines() -> None:
    return _service_sync_item_deadlines(st.session_state, _scope_dependencies())


def current_schedule_note() -> str:
    return _service_current_schedule_note(st.session_state, _scope_dependencies())


def merge_duplicate_proposal_items() -> None:
    return _service_merge_duplicate_proposal_items(st.session_state, _scope_dependencies())


def approved_scope_deliverables() -> list[str]:
    return _service_approved_scope_deliverables(st.session_state)


def _approved_reason_text(reason: str) -> str:
    return _service_approved_reason_text(reason)


def autosave_workspace():
    """Persist the current session using the filesystem workspace adapter."""
    return _autosave_workspace(st.session_state, st.query_params, build_json_snapshot)


def delete_autosave():
    return _delete_autosave(st.query_params)


def try_restore_workspace():
    """Restore a browser workspace through the filesystem adapter."""
    return _try_restore_workspace(
        st.session_state, st.query_params, load_json_snapshot
    )




def load_preanalyzed_example_into_workspace():
    bundle = build_preanalyzed_example_bundle()
    st.session_state.original_request_record = bundle["original_request_record"]
    st.session_state.reply_records = []
    st.session_state.project_summary = bundle["project_summary"]
    st.session_state.brief_items = bundle["brief_items"]
    st.session_state.deliverables = bundle["deliverables"]
    st.session_state.client_inputs = bundle["client_inputs"]
    st.session_state.followup_msg_input = bundle["followup_msg_input"]
    st.session_state.next_id = len(bundle["brief_items"]) + 1
    sync_generated_outputs()
    st.session_state.last_error_tb = ""
    st.session_state.active_view = "analyze"


# ---------------------------------------------------------------------------
# 6. Analysis, Re-Analysis & Dynamic Sample Reply Workflows
# ---------------------------------------------------------------------------


def ensure_original_baseline_deadline(
    baseline: dict | None, original_record: dict | None
) -> dict:
    """Backfill a missing baseline date from the immutable original source, never from replies."""
    result = dict(baseline or {})
    if not result.get("deadline") and isinstance(original_record, dict):
        original_text = str(original_record.get("content") or "")
        result["deadline"] = extract_deadline(original_text)
    return result


def derive_legacy_baseline(data: dict) -> dict:
    """Recover the original approved baseline from legacy snapshots without trusting contaminated outputs."""
    items = data.get("brief_items", [])
    deliverables = []
    for entry in data.get("deliverables", []):
        clean = re.sub(
            r"\s+with\s+(?:online\s+)?(?:Razorpay|payment gateway).*?$",
            "",
            str(entry),
            flags=re.I,
        ).strip()
        clean = re.sub(r"\s+and\s+waitlist.*?$", "", clean, flags=re.I).strip()
        if re.search(
            r"razorpay|waitlist|seat notification|online payment", clean, re.I
        ):
            continue
        if clean and clean not in deliverables:
            deliverables.append(clean)
    # Older exports may have overwritten the booking deliverable with a payment-enhanced label.
    if not any(re.search(r"class booking", d, re.I) for d in deliverables):
        booking_item = next(
            (
                it
                for it in items
                if re.search(r"class booking", str(it.get("title", "")), re.I)
                and it.get("initial_quote_source_id") == "original"
            ),
            None,
        )
        if booking_item:
            deliverables.append("Class Booking Feature module")
    dependencies = []
    for item in items:
        if item.get("initial_quote_source_id") != "original" or item.get(
            "is_future_possibility"
        ):
            continue
        dep = item.get("client_dependency")
        if dep and str(dep).lower() not in ("none", "n/a") and dep not in dependencies:
            dependencies.append(dep)
    original_text = (data.get("original_request_record") or {}).get("content", "")
    original_summary = data.get("original_baseline", {}).get(
        "project_summary"
    ) or data.get("project_summary", "")
    # Strip generated current-state suffixes from legacy summaries where possible.
    original_summary = re.split(
        r"\n\n(?:Change requests awaiting approval|Approved schedule change):",
        original_summary,
    )[0]
    original_summary = re.sub(
        r"\s+with online Razorpay payments", "", original_summary, flags=re.I
    )
    original_summary = re.sub(
        r",?\s+and a waitlist with email notifications",
        "",
        original_summary,
        flags=re.I,
    )
    baseline_deadline = extract_deadline(original_text)
    if baseline_deadline:
        original_summary = re.sub(
            r"The delivery deadline is updated to [^.]+\.",
            f"The original target delivery date is {baseline_deadline}.",
            original_summary,
            flags=re.I,
        )
    return {
        "project_summary": original_summary,
        "deliverables": deliverables,
        "client_inputs": dependencies or list(data.get("client_inputs", [])),
        "deadline": extract_deadline(original_text),
    }




































def run_initial_analysis(request_text: str):
    """Run the analysis service against the active Streamlit workspace."""
    dependencies = InitialAnalysisDependencies(
        apply_deterministic_guardrails=apply_deterministic_guardrails,
        decompose_compound_item=decompose_compound_item,
        extract_deadline=extract_deadline,
        now_ts=now_ts,
        is_rejected_or_negated=is_rejected_or_negated,
        is_client_dependency_statement=is_client_dependency_statement,
        recompute_project_summary=recompute_project_summary,
        source_for_item=source_for_item,
        sync_generated_outputs=sync_generated_outputs,
        verify_verbatim_quote=verify_verbatim_quote,
    )
    return _run_initial_analysis(request_text, st.session_state, dependencies)








def _reply_analysis_dependencies():
    return ReplyAnalysisDependencies(
        verify_verbatim_quote=verify_verbatim_quote,
        apply_deterministic_guardrails=apply_deterministic_guardrails,
        classify_access_stage=classify_access_stage,
        decompose_compound_item=decompose_compound_item,
        extract_client_dependency_records=extract_client_dependency_records,
        extract_deadline=extract_deadline,
        find_evidence_location=find_evidence_location,
        is_client_dependency_statement=is_client_dependency_statement,
        is_existing_requirement_restatement=is_existing_requirement_restatement,
        is_placeholder_evidence=is_placeholder_evidence,
        is_rejected_or_negated=is_rejected_or_negated,
        now_ts=now_ts,
        proposal_matches_item=proposal_matches_item,
        is_commercial_term=is_commercial_term,
        rebuild_approved_scope_state=rebuild_approved_scope_state,
        record_declined_item=record_declined_item,
        reply_quote_relevant_to_item=reply_quote_relevant_to_item,
        source_for_item=source_for_item,
        sync_generated_outputs=sync_generated_outputs,
        validate_original_baseline=validate_original_baseline,
        verify_item_quote=verify_item_quote,
    )


def analyze_scope_change_impact(reply_text: str, reply_label: str):
    return _analyze_scope_change_impact(
        reply_text, reply_label, st.session_state, _reply_analysis_dependencies()
    )


def run_reply_reanalysis(reply_text: str):
    return _run_reply_reanalysis(
        reply_text, st.session_state, _reply_analysis_dependencies()
    )


def generate_next_sample_reply() -> str:
    if not st.session_state.reply_records:
        return SAMPLE_CLIENT_REPLY

    open_problems_payload = [
        {
            "id": it["id"],
            "title": it["title"],
            "status": it["status"],
            "reason": it["reason"],
            "question": it.get("question"),
        }
        for it in get_open_problem_items()
    ]
    prior_replies_payload = [
        {
            "label": r["label"],
            "timestamp": r["timestamp"],
            "content": r["content"],
        }
        for r in st.session_state.reply_records
    ]

    prompt = f"""
You are roleplaying as the client ("Alex Mercer") writing a follow-up reply to freelancer "Shaurya" on an ongoing project.
Generate a realistic next client reply that builds directly on what was already said in previous replies and addresses the current Pending, Unclear, and Missing items caught by the app.

Project Summary: {st.session_state.project_summary}

Previous Client Replies:
{json.dumps(prior_replies_payload, indent=2)}

Current Open Pending, Unclear & Missing Items Caught by the App:
{json.dumps(open_problems_payload, indent=2)}
"""
    res = call_structured(prompt, SimulatedSampleReplyResponse)
    return res.simulated_reply


def generate_targeted_followup(target_items: list[dict], limit=None):
    """Draft a client message only from questions the user selected."""
    st.session_state.followup_msg_input = build_followup_message(
        target_items, limit=limit
    )
    st.session_state.followup_autogen = st.session_state.followup_msg_input
    st.session_state.json_snapshot_text = build_json_snapshot()
    st.session_state.last_error_tb = ""


@st.dialog("Load JSON Snapshot")
def open_json_loader_dialog():
    st.write(
        "Paste a previously exported BriefReady JSON snapshot below (or upload a `.json` file) to restore the full workspace state."
    )
    uploaded_json = st.file_uploader("Or upload a .json snapshot file:", type=["json"])
    default_paste = ""
    if uploaded_json is not None:
        default_paste = uploaded_json.getvalue().decode("utf-8", errors="replace")

    pasted_json = st.text_area(
        "Paste JSON snapshot:",
        value=default_paste,
        height=240,
        placeholder='{\n  "schema_version": "3.0",\n  "project_summary": "...",\n  ...\n}',
    )

    c_load, c_cancel = st.columns(2)
    if c_load.button("Restore Workspace from JSON", type="primary", width="stretch"):
        if not pasted_json.strip():
            st.warning("Paste JSON or upload a .json file first.")
        else:
            try:
                load_json_snapshot(pasted_json)
                st.session_state.active_view = "analyze"
                st.rerun()
            except Exception as exc:
                st.error(f"Could not load JSON: {exc}")
    if c_cancel.button("Cancel", width="stretch"):
        st.rerun()


def render_locked_message(record: dict, key_prefix: str):
    title_col, ts_col = st.columns([2.2, 1.3])
    with title_col:
        st.markdown(f"**{record['label']}**")
    with ts_col:
        safe_ts = html.escape(str(record["timestamp"]), quote=True)
        st.markdown(
            f'<div class="thread-ts">{safe_ts}</div>',
            unsafe_allow_html=True,
        )

    with st.expander(f"{record['label']}  •  {record['timestamp']}", expanded=False):
        st.text_area(
            f"{record['label']} (read-only)",
            value=record["content"],
            height=170,
            disabled=True,
            key=f"{key_prefix}_view",
            label_visibility="collapsed",
        )






def render_scope_impact_analyzer():
    proposals = st.session_state.get("scope_impact_proposals", [])
    st.divider()
    st.subheader("4. Scope Change Impact Analyzer")
    st.caption(
        "Changes are proposals only. Review and approve each one before treating it as accepted scope."
    )
    if st.session_state.get("scope_impact_summary"):
        st.info(st.session_state.scope_impact_summary)
    if not proposals:
        st.caption(
            "No client-reply impact analysis yet. Submit a client reply to compare it with the immutable original brief."
        )
        return
    for idx, proposal in enumerate(proposals):
        pid = proposal.get("proposal_id", str(idx))
        approved = proposal.get("approval_status") == "Approved"
        with st.container(border=True):
            st.markdown(
                f"**{proposal.get('title', 'Proposed change')}** · `{proposal.get('category', 'Ambiguous')}` · **{proposal.get('approval_status', 'Pending Approval')}**"
            )
            st.markdown(
                f"**Affected requirement:** {proposal.get('affected_requirement', 'Not specified')}"
            )
            st.markdown(
                f"**Client evidence ({proposal.get('source_reply', 'Reply')}):** “{proposal.get('source_quote', '')}”"
            )
            st.write(proposal.get("change_description", ""))
            c1, c2 = st.columns(2)
            effort = proposal.get("effort_delta_days")
            timeline = proposal.get("timeline_delta_days")
            st.caption(
                proposal.get(
                    "estimate_status", "Preliminary AI Estimate — Not a Commitment"
                )
            )
            st.caption(
                proposal.get(
                    "estimate_disclaimer",
                    "Indicative planning estimate only; validate before commitment.",
                )
            )
            c1.metric(
                "Indicative effort delta",
                f"{effort:g} person-days"
                if isinstance(effort, (int, float))
                else "Not estimable",
            )
            c2.metric(
                "Indicative timeline delta",
                f"{timeline:+g} calendar days"
                if isinstance(timeline, (int, float))
                else "Not estimable",
            )
            st.caption(proposal.get("impact_rationale", ""))
            if proposal.get("assumptions_and_risks"):
                st.markdown("**Assumptions & risks**")
                for risk in proposal["assumptions_and_risks"]:
                    st.markdown(f"- {risk}")
            st.markdown("**Draft change-order clause**")
            st.text_area(
                "Draft change-order clause",
                value=proposal.get("change_order_clause", ""),
                height=110,
                key=f"co_clause_{pid}",
                label_visibility="collapsed",
            )
            requires_approval = proposal.get("requires_approval", True)
            if not requires_approval:
                st.info(
                    "Recorded for clarification only. No approval is required until the client makes a definite decision."
                )
            elif not approved and proposal.get("approval_status") != "Rejected":
                if st.button(
                    "Approve proposed change",
                    key=f"approve_change_{pid}",
                    type="primary",
                ):
                    proposal["approval_status"] = "Approved"
                    proposal["approved_at"] = now_ts()
                    decision = {
                        "proposal_id": pid,
                        "decision": "Approved",
                        "timestamp": proposal["approved_at"],
                        "title": proposal.get("title", ""),
                    }
                    st.session_state.setdefault("approval_decisions", []).append(
                        decision
                    )
                    proposal.setdefault("approval_history", []).append(
                        f"Approved at {proposal['approved_at']}"
                    )
                    rebuild_approved_scope_state()
                    sync_generated_outputs()
                    st.rerun()
                if st.button("Reject proposed change", key=f"reject_change_{pid}"):
                    rejected_at = now_ts()
                    proposal["approval_status"] = "Rejected"
                    proposal["approved_at"] = None
                    proposal.setdefault("approval_history", []).append(
                        f"Rejected at {rejected_at}"
                    )
                    st.session_state.setdefault("approval_decisions", []).append(
                        {
                            "proposal_id": pid,
                            "decision": "Rejected",
                            "timestamp": rejected_at,
                            "title": proposal.get("title", ""),
                        }
                    )
                    rebuild_approved_scope_state()
                    sync_generated_outputs()
                    st.rerun()
            else:
                st.success(
                    f"Approved on {proposal.get('approved_at') or 'date not recorded'}. Approved changes are now incorporated into the approved deliverables. Review their detailed acceptance criteria before issuing the SOW."
                )
            if approved and st.button("Revoke approval", key=f"revoke_change_{pid}"):
                revoked_at = now_ts()
                proposal["approval_status"] = "Pending Approval"
                proposal["approved_at"] = None
                proposal.setdefault("approval_history", []).append(
                    f"Approval revoked at {revoked_at}"
                )
                st.session_state.setdefault("approval_decisions", []).append(
                    {
                        "proposal_id": pid,
                        "decision": "Approval Revoked",
                        "timestamp": revoked_at,
                        "title": proposal.get("title", ""),
                    }
                )
                rebuild_approved_scope_state()
                sync_generated_outputs()
                st.rerun()


REQUEST_TAB_LABEL = ":material/folder_open: Documents & Request"


def load_sample_initial_request():
    """Populate the request widget safely before Streamlit instantiates it."""
    st.session_state.raw_request_input = SAMPLE_INITIAL_REQUEST
    # The sample action is also available from Overview. Switch to the request
    # form so the user can analyze the text they just loaded.
    st.session_state["workspace_tabs"] = REQUEST_TAB_LABEL


def load_sample_client_reply():
    """Populate the reply widget safely before Streamlit instantiates it."""
    if not st.session_state.reply_records:
        st.session_state.reply_text_input = SAMPLE_CLIENT_REPLY
        st.session_state.last_error_tb = ""
        return
    try:
        st.session_state.reply_text_input = generate_next_sample_reply()
        st.session_state.last_error_tb = ""
    except Exception:
        st.session_state.last_error_tb = traceback.format_exc()


def reset_workspace():
    for k in (
        "raw_request_input",
        "reply_text_input",
        "project_summary",
        "followup_msg_input",
        "draft_brief_input",
        "sow_input",
        "json_snapshot_text",
        "last_error_tb",
        "initial_analysis_error",
        "reply_analysis_error",
    ):
        st.session_state[k] = ""
    st.session_state.original_request_record = None
    st.session_state.reply_records = []
    st.session_state.brief_items = []
    st.session_state.deliverables = []
    st.session_state.client_inputs = []
    st.session_state.client_dependencies = []
    st.session_state.followup_autogen = ""
    st.session_state.sow_autogen = ""
    st.session_state.clear_reply_next_run = False
    st.session_state.upload_epoch = st.session_state.get("upload_epoch", 0) + 1
    st.session_state.next_id = 1
    st.session_state.scope_impact_proposals = []
    st.session_state.scope_impact_summary = ""
    st.session_state.original_baseline = None
    st.session_state.approval_decisions = []
    st.session_state.declined_items = []
    st.session_state.last_model_used = ""
    delete_autosave()






# ---------------------------------------------------------------------------
def render_scope_card(it, sec_class, badge_class, icon, key_suffix=""):
    return _render_scope_card(
        it, sec_class, badge_class, icon, key_suffix, render_manual_controls
    )


def render_analyzed_brief_board(summary, items, key_prefix="live"):
    return _render_analyzed_brief_board(
        summary, items, key_prefix, render_scope_card
    )


def render_project_brief_completeness():
    return _render_project_brief_completeness(st.session_state)


# 7. Top Navigation Bar (Home / Analyze Request / Example Brief)
# ---------------------------------------------------------------------------
try_restore_workspace()

nav_home, nav_analyze, nav_example, nav_spacer = st.columns([1.1, 1.5, 1.5, 4.9])

if nav_home.button(
    "Home",
    icon=":material/home:",
    type="primary" if st.session_state.active_view == "home" else "secondary",
    width="stretch",
):
    st.session_state.active_view = "home"
    st.rerun()

if nav_analyze.button(
    "Analyze Request",
    icon=":material/search:",
    type="primary" if st.session_state.active_view == "analyze" else "secondary",
    width="stretch",
):
    st.session_state.active_view = "analyze"
    st.rerun()

if nav_example.button(
    "Example Brief",
    icon=":material/push_pin:",
    type="primary" if st.session_state.active_view == "example" else "secondary",
    width="stretch",
):
    st.session_state.active_view = "example"
    st.rerun()

st.divider()


# ---------------------------------------------------------------------------
# 8. Views: Home | Analyze Request | Example Brief
# ---------------------------------------------------------------------------
if st.session_state.active_view == "home":
    st.markdown(
        """<section class=\"home-hero\">
            <div class=\"home-eyebrow\"><span class=\"material-symbols-rounded\">fact_check</span> AI-assisted scope clarity</div>
            <div class=\"home-title\">Turn messy client requests into <span>workable project briefs.</span></div>
            <div class=\"home-lead\">BriefReady helps you separate what the client actually asked for from what is still undecided, missing, dependent on input, or proposed as a change.</div>
            <div class=\"home-proof-row\">
                <div class=\"home-proof\"><span class=\"material-symbols-rounded home-icon\">format_quote</span> Evidence-linked requirements</div>
                <div class=\"home-proof\"><span class=\"material-symbols-rounded home-icon\">rule</span> Clear scope status</div>
                <div class=\"home-proof\"><span class=\"material-symbols-rounded home-icon\">history</span> Reply history preserved</div>
            </div>
        </section>""",
        unsafe_allow_html=True,
    )

    cta1, cta2, cta_pad = st.columns([1.45, 1.7, 4.0])
    if cta1.button(
        "Analyze a Request",
        icon=":material/rocket_launch:",
        type="primary",
        width="stretch",
    ):
        st.session_state.active_view = "analyze"
        st.rerun()
    if cta2.button(
        "Explore Example Brief", icon=":material/visibility:", width="stretch"
    ):
        st.session_state.active_view = "example"
        st.rerun()

    st.markdown(
        """<div class=\"home-section-kicker\">The workflow</div>
        <div class=\"home-section-title\">How BriefReady works</div>
        <div class=\"home-section-copy\">Move from an unstructured request to a traceable brief in a repeatable process. You stay in control of decisions and approvals at every step.</div>""",
        unsafe_allow_html=True,
    )

    steps = [
        (
            "01",
            "upload_file",
            "Bring the request together",
            "Paste a client email or message, or load supported project documents. Keep the original request as the reference point.",
        ),
        (
            "02",
            "manage_search",
            "Extract requirements with evidence",
            "Turn the request into individual requirements and retain the source quote and location behind each item.",
        ),
        (
            "03",
            "fact_check",
            "Classify the scope",
            "Separate Confirmed, Pending, Unclear, Missing, and Future / Conditional items so uncertainty is visible.",
        ),
        (
            "04",
            "forum",
            "Ask focused questions",
            "Generate targeted questions for gaps and unresolved decisions instead of guessing what the client meant.",
        ),
        (
            "05",
            "difference",
            "Re-audit every reply",
            "Compare new replies against the original baseline, track proposed changes, and preserve the conversation history.",
        ),
        (
            "06",
            "description",
            "Prepare the project brief",
            "Review the structured scope, dependencies, deliverables, and change requests, then export the updated brief or snapshot.",
        ),
    ]
    step_cols = st.columns(3, gap="large")
    for i, (num, icon, title, desc) in enumerate(steps):
        with step_cols[i % 3]:
            card_html = f'<div class="home-step"><div class="home-step-top"><div class="home-step-num">STEP {num}</div><div class="home-step-icon"><span class="material-symbols-rounded">{icon}</span></div></div><div class="home-step-title">{title}</div><div class="home-step-desc">{desc}</div></div>'
            st.markdown(card_html, unsafe_allow_html=True)

    st.markdown("<div style='height:26px'></div>", unsafe_allow_html=True)
    st.markdown(
        """<div class=\"home-section-kicker\">Built for clarity, not guesswork</div>
        <div class=\"home-section-title\">What you can take away</div>
        <div class=\"home-section-copy\">A useful starting point for project discussions—with evidence and unresolved decisions kept visible.</div>""",
        unsafe_allow_html=True,
    )
    detail_cols = st.columns(3, gap="medium")
    details = [
        (
            "inventory_2",
            "A structured scope register",
            "A readable list of requirements with status, evidence, dependencies, and open questions.",
        ),
        (
            "shield",
            "A visible change boundary",
            "New requests and timeline proposals stay separate from the approved baseline until they are explicitly approved.",
        ),
        (
            "ios_share",
            "A shareable working record",
            "Export the current brief and JSON snapshot so the team can review, continue, and audit the work.",
        ),
    ]
    for col, (icon, title, desc) in zip(detail_cols, details):
        with col:
            detail_html = f'<div class="home-detail"><span class="material-symbols-rounded home-icon">{icon}</span><div class="home-detail-title">{title}</div><div class="home-detail-copy">{desc}</div></div>'
            st.markdown(detail_html, unsafe_allow_html=True)

    st.markdown(
        """<div class=\"home-bottom\"><div style=\"font-size:1.12rem;font-weight:780;margin-bottom:5px\">Start with the request. Keep the decisions traceable.</div>
        <div style=\"opacity:.78;line-height:1.5\">BriefReady organizes the conversation; the project team and client remain responsible for confirming requirements, estimates, and approvals.</div></div>""",
        unsafe_allow_html=True,
    )


elif st.session_state.active_view == "example":
    ex_bundle = build_preanalyzed_example_bundle()

    st.title("Analyzed Example Brief")
    st.caption(
        "Explore this pre-analyzed sample to see how BriefReady breaks down a client request into structured scope buckets."
    )

    ex_left, ex_right = st.columns([1, 1.35], gap="large")

    with ex_left:
        st.subheader("Sample Client Request")
        st.text_area(
            "Example client message",
            value=ex_bundle["original_request_record"]["content"],
            height=220,
            disabled=True,
            label_visibility="collapsed",
        )

        st.subheader("Draft Follow-Up Questions")
        st.code(ex_bundle["followup_msg_input"], language="markdown")

        st.subheader("Draft Markdown Brief")
        st.code(
            build_markdown_brief_from_data(
                ex_bundle["project_summary"],
                ex_bundle["brief_items"],
                ex_bundle["deliverables"],
                ex_bundle["client_inputs"],
            ),
            language="markdown",
        )

    with ex_right:
        st.subheader("Analyzed Scope Breakdown")
        render_analyzed_brief_board(
            ex_bundle["project_summary"],
            ex_bundle["brief_items"],
            key_prefix="example",
        )


else:
    # Active View: project workspace
    st.title("BriefReady")
    st.caption(
        "Your project workspace — understand the brief, resolve questions, review changes, and prepare the SOW."
    )

    has_project = bool(st.session_state.brief_items)
    proposals = st.session_state.get("scope_impact_proposals", [])
    pending_changes = sum(
        1
        for p in proposals
        if p.get("approval_status", "Pending Approval") == "Pending Approval"
    )
    open_problems = get_open_problem_items() if has_project else []
    confirmed_count = sum(
        1 for item in st.session_state.brief_items if item.get("status") == "Confirmed"
    )

    if has_project:
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Requirements", len(st.session_state.brief_items))
        m2.metric("Confirmed", confirmed_count)
        m3.metric("Open questions", len(open_problems))
        m4.metric("Changes to review", pending_changes)
        st.caption(
            "Workspace status: Project analyzed"
            + (
                " · Action needed"
                if open_problems or pending_changes
                else " · No pending review items"
            )
        )
    else:
        st.info(
            "Start by adding the client's original request or loading a saved workspace. Your project sections will appear here once analyzed."
        )

    (
        tab_overview,
        tab_documents,
        tab_requirements,
        tab_completeness,
        tab_changes,
        tab_outputs,
    ) = st.tabs(
        [
            ":material/home: Overview",
            REQUEST_TAB_LABEL,
            ":material/checklist: Requirements",
            ":material/fact_check: Brief Completeness",
            ":material/sync_alt: Change Requests",
            ":material/file_download: Outputs & Export",
        ],
        key="workspace_tabs",
        on_change="rerun",
    )

    with tab_overview:
        if not has_project:
            st.subheader("Get started")
            st.markdown(
                "1. Add the original client request in **Documents & Request**.\n2. Review the extracted scope in **Requirements**.\n3. Submit later client replies in **Documents & Request** and review detected changes in **Change Requests**."
            )
            a, b, c = st.columns(3)
            a.button(
                "Load sample project",
                type="primary",
                width="stretch",
                on_click=load_sample_initial_request,
            )
            if b.button("Load saved JSON snapshot", width="stretch"):
                open_json_loader_dialog()
            if c.button("View analyzed example", width="stretch"):
                st.session_state.active_view = "example"
                st.rerun()
        else:
            st.subheader("Project summary")
            st.write(st.session_state.project_summary or "No summary available.")
            left, right = st.columns(2)
            with left:
                st.markdown("#### Needs attention")
                if open_problems:
                    for item in open_problems[:6]:
                        st.markdown(
                            f"- **{item.get('status', 'Open')}:** {item.get('title', 'Untitled requirement')}"
                        )
                    if len(open_problems) > 6:
                        st.caption(
                            f"And {len(open_problems) - 6} more open items — see Requirements."
                        )
                else:
                    st.success("No open requirement questions detected.")
            with right:
                st.markdown("#### Change requests")
                if proposals:
                    for proposal in proposals[:6]:
                        st.markdown(
                            f"- **{proposal.get('approval_status', 'Pending Approval')}:** {proposal.get('title', 'Proposed change')}"
                        )
                else:
                    st.caption("No client-reply changes have been analyzed yet.")
            st.markdown("#### Recommended next step")
            if pending_changes:
                st.warning(
                    f"Review {pending_changes} proposed change(s) in the Change Requests tab. They remain outside approved scope until approved."
                )
            elif open_problems:
                st.info(
                    "Select the requirement questions and Brief Completeness gaps in Requirements, then draft the client follow-up."
                )
            else:
                st.success(
                    "Your current analysis has no open questions or pending change approvals."
                )

        st.divider()
        c1, c2 = st.columns(2)
        if c1.button("Load JSON snapshot", width="stretch"):
            open_json_loader_dialog()
        if c2.button("Reset workspace", width="stretch"):
            reset_workspace()
            st.rerun()

    with tab_documents:
        st.subheader("Original client request")
        st.caption(
            "This is the baseline. Later replies are analyzed against it and should not silently rewrite it."
        )
        st.caption(
            "Privacy: the text and files you add are sent to Google Gemini for analysis. "
            "If GEMINI_API_KEY_2 is configured, failures may retry with that separate Google account. "
            "OpenAI is used only when explicitly configured as the fallback. "
            "Do not add confidential, NDA-covered or personal data you are not allowed to share. "
            "Your workspace autosaves on this server for 6 hours so a page refresh keeps your work; "
            "Reset workspace deletes it."
        )
        if st.session_state.original_request_record is None:
            st.text_area(
                "Paste the client's original email, chat, or project brief",
                key="raw_request_input",
                height=190,
                placeholder="Describe what the client wants, their goals, constraints, and deadline...",
            )
            initial_uploads = st.file_uploader(
                "Add supporting files",
                type=["pdf", "docx", "xlsx", "xlsm", "csv", "eml", "txt", "vtt", "srt"],
                accept_multiple_files=True,
                key=f"initial_source_uploads_{st.session_state.upload_epoch}",
                help="Supported: PDF, DOCX, XLSX, XLSM, CSV, EML, TXT, VTT, SRT. Scanned PDFs require OCR, which is not enabled.",
            )
            c1, c2 = st.columns(2)
            c1.button(
                "Load sample request",
                width="stretch",
                on_click=load_sample_initial_request,
            )
            if c2.button("Analyze original request", type="primary", width="stretch"):
                st.session_state.initial_analysis_error = ""
                combined_request, notes, warnings = combine_uploaded_sources(
                    st.session_state.raw_request_input,
                    initial_uploads,
                    "Client Request",
                )
                for note in notes:
                    st.caption(f":material/check_circle: {note}")
                for warning in warnings:
                    st.warning(warning)
                if not combined_request.strip():
                    st.warning(
                        "Paste a client request or upload at least one supported file."
                    )
                else:
                    with st.spinner(
                        "Analyzing the original request and its supporting documents..."
                    ):
                        try:
                            run_initial_analysis(combined_request)
                            st.session_state.initial_analysis_error = ""
                            st.rerun()
                        except Exception as exc:
                            st.session_state.last_error_tb = traceback.format_exc()
                            st.session_state.initial_analysis_error = str(exc)
            if st.session_state.initial_analysis_error:
                st.error(
                    f"Analysis failed: {st.session_state.initial_analysis_error}"
                )
                st.caption(
                    "Your request is still in the form. Retry analysis when the AI service is available, or open the built-in analyzed example to continue the walkthrough without an API call."
                )
                if st.button(
                    "Open analyzed example",
                    key="open_example_after_initial_analysis_error",
                ):
                    st.session_state.active_view = "example"
                    st.rerun()
        else:
            render_locked_message(
                st.session_state.original_request_record, "workspace_original"
            )
            with st.expander("Earlier client replies", expanded=False):
                if st.session_state.reply_records:
                    for idx, reply in enumerate(st.session_state.reply_records):
                        render_locked_message(reply, f"workspace_reply_{idx}")
                else:
                    st.caption("No client replies have been added yet.")

        st.divider()
        st.subheader("Add a client reply or revised source")
        if not has_project:
            st.info(
                "Analyze the original request first. Then you can compare client replies against that baseline."
            )
        else:
            st.text_area(
                "Paste the client's latest reply",
                key="reply_text_input",
                height=150,
                placeholder="Paste the client's answers, requested changes, or updated instructions...",
            )
            reply_uploads = st.file_uploader(
                "Or attach reply documents",
                type=["pdf", "docx", "xlsx", "xlsm", "csv", "eml", "txt", "vtt", "srt"],
                accept_multiple_files=True,
                key=f"reply_source_uploads_{st.session_state.upload_epoch}",
            )
            x1, x2 = st.columns(2)
            sample_label = (
                "Generate another sample reply"
                if st.session_state.reply_records
                else "Load sample client reply"
            )
            x1.button(
                sample_label,
                width="stretch",
                on_click=load_sample_client_reply,
            )
            if x2.button("Analyze this reply", type="primary", width="stretch"):
                st.session_state.reply_analysis_error = ""
                combined_reply, notes, warnings = combine_uploaded_sources(
                    st.session_state.reply_text_input, reply_uploads, "Client Reply"
                )
                for note in notes:
                    st.caption(f":material/check_circle: {note}")
                for warning in warnings:
                    st.warning(warning)
                if not combined_reply.strip():
                    st.warning("Paste a reply or attach at least one supported file.")
                else:
                    with st.spinner(
                        "Comparing the reply with the original baseline..."
                    ):
                        try:
                            run_reply_reanalysis(combined_reply)
                            st.session_state.reply_analysis_error = ""
                            st.rerun()
                        except Exception as exc:
                            st.session_state.last_error_tb = traceback.format_exc()
                            st.session_state.reply_analysis_error = str(exc)
            if st.session_state.reply_analysis_error:
                st.error(
                    f"Reply analysis failed: {st.session_state.reply_analysis_error}"
                )
                st.caption(
                    "Your reply is still in the form. Retry after the AI service recovers, or open the built-in analyzed example to keep exploring."
                )
                if st.button(
                    "Open analyzed example",
                    key="open_example_after_reply_analysis_error",
                ):
                    st.session_state.active_view = "example"
                    st.rerun()
        if st.session_state.last_error_tb:
            with st.expander("Technical error details"):
                st.code(st.session_state.last_error_tb)

    with tab_requirements:
        st.subheader("Current requirement analysis")
        if st.session_state.get("last_model_used"):
            st.caption(f"Analyzed with {st.session_state.last_model_used}")
        if st.session_state.get("restored_notice"):
            st.info("Restored your workspace after the page refresh.")
            st.session_state.restored_notice = False
        if not has_project:
            st.info(
                "Your requirement breakdown will appear here after you analyze the original request."
            )
        else:
            render_analyzed_brief_board(
                st.session_state.project_summary,
                st.session_state.brief_items,
                key_prefix="workspace",
            )
            st.divider()
            st.subheader("Choose questions for the client follow-up")
            completeness_items = get_completeness_followup_items()
            selected = []
            all_checkbox_keys = [
                *(f"workspace_prob_{item['id']}" for item in open_problems),
                *(
                    f"workspace_completeness_{item['id']}"
                    for item in completeness_items
                ),
            ]
            if all_checkbox_keys:
                st.button(
                    "Select everything",
                    key="select_everything_for_followup",
                    on_click=select_followup_items,
                    args=(all_checkbox_keys,),
                )
            if open_problems:
                st.markdown("**Requirement questions**")
                icons = {
                    "Pending": ":material/schedule:",
                    "Unclear": ":material/warning:",
                    "Missing": ":material/help:",
                }
                for item in open_problems:
                    label = f"{icons.get(item.get('status'), '')} {item.get('title', 'Untitled')} — {item.get('status')}"
                    if st.checkbox(label, key=f"workspace_prob_{item['id']}"):
                        selected.append(item)

            if completeness_items:
                st.markdown("**Brief completeness gaps**")
                for item in completeness_items:
                    status = item.get("completeness_status", item.get("status"))
                    label = f"{item['title']} — {status}"
                    if st.checkbox(
                        label,
                        key=f"workspace_completeness_{item['id']}",
                    ):
                        selected.append(item)
                    st.caption(item.get("question", ""))

            if not open_problems and not completeness_items:
                st.success(
                    "No open requirement questions or brief-completeness gaps need follow-up."
                )
            else:
                if selected:
                    st.caption(f"{len(selected)} question(s) selected.")
                else:
                    st.info("Select at least one item above before drafting the follow-up.")
                if st.button(
                    "Draft client follow-up",
                    type="primary",
                    width="stretch",
                    disabled=not selected,
                ):
                    with st.spinner("Drafting a focused client follow-up..."):
                        try:
                            generate_targeted_followup(selected, limit=None)
                            st.success(
                                "Draft created. Review it in Outputs & Export before sending."
                            )
                        except Exception as exc:
                            st.error(f"Could not draft follow-up: {exc}")

    with tab_completeness:
        render_project_brief_completeness()

    with tab_changes:
        st.subheader("Change request review")
        st.caption(
            "Each proposal is an estimate for human review. Approval records your decision; it does not automatically rewrite the original baseline."
        )
        if not has_project:
            st.info("Analyze a client request before reviewing changes.")
        else:
            render_scope_impact_analyzer()

    with tab_outputs:
        st.subheader("Client communication and project exports")
        if not has_project:
            st.info("Your outputs will be available after the first analysis.")
        else:
            out_q, out_brief, out_sow, out_json = st.tabs(
                [
                    ":material/mail: Follow-up message",
                    ":material/description: Project brief",
                    ":material/contract: Statement of Work",
                    ":material/data_object: JSON snapshot",
                ]
            )
            with out_q:
                st.caption(
                    "Review and edit the message before sending it to the client."
                )
                st.text_area("Client follow-up", key="followup_msg_input", height=220)
                st.download_button(
                    "Download follow-up (.md)",
                    data=st.session_state.followup_msg_input,
                    file_name="briefready_client_followup.md",
                    mime="text/markdown",
                    width="stretch",
                    disabled=(
                        st.session_state.followup_msg_input
                        == FOLLOWUP_DRAFT_PROMPT
                    ),
                )
            with out_brief:
                st.caption(
                    "Review the generated brief. Verify scope and approvals before sharing it as a contractual document."
                )
                st.text_area(
                    "Editable project brief", key="draft_brief_input", height=300
                )
                render_export_buttons(
                    st.session_state.draft_brief_input,
                    "briefready_project_brief",
                    "Project Brief",
                    "brief",
                )
            with out_sow:
                st.caption(
                    "Build a client-facing SOW from confirmed baseline scope and explicitly approved changes only. Pending changes and unresolved items are shown separately."
                )
                if st.button("Generate / Refresh SOW", type="primary", width="stretch"):
                    st.session_state.sow_input = build_statement_of_work()
                    st.session_state.sow_autogen = st.session_state.sow_input
                    st.success(
                        "Draft SOW generated. Review every section and complete the placeholders before sharing."
                    )
                if not st.session_state.get("sow_input"):
                    st.info(
                        "Generate the SOW after reviewing the requirements and change approvals."
                    )
                st.text_area("Editable Statement of Work", key="sow_input", height=520)
                if st.session_state.get("sow_input"):
                    render_export_buttons(
                        st.session_state.sow_input,
                        "briefready_statement_of_work",
                        "Statement of Work",
                        "sow",
                    )
            with out_json:
                if not st.session_state.json_snapshot_text:
                    st.session_state.json_snapshot_text = build_json_snapshot()
                c1, c2 = st.columns(2)
                if c1.button("Refresh snapshot", width="stretch"):
                    st.session_state.json_snapshot_text = build_json_snapshot()
                    st.rerun()
                c2.download_button(
                    "Download JSON snapshot",
                    data=st.session_state.json_snapshot_text,
                    file_name="briefready_snapshot.json",
                    mime="application/json",
                    width="stretch",
                )
                st.text_area(
                    "Workspace backup / restore data",
                    key="json_snapshot_text",
                    height=280,
                )
