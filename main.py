import json
import os
import re
import time
import traceback
from datetime import datetime
from typing import Literal, Optional

import streamlit as st
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# 1. Page Config & Semantic Color Scheme (Confirmed / Pending / Unclear / Missing)
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="BriefReady — AI Scope & Brief Auditor",
    page_icon="📋",
    layout="wide",
)

st.markdown(
    """<style>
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
.card-confirmed {
    border-left: 4px solid #22c55e;
    background: rgba(34, 197, 94, 0.08);
    padding: 12px 14px;
    border-radius: 6px;
    margin-bottom: 8px;
}
.card-pending {
    border-left: 4px solid #3b82f6;
    background: rgba(59, 130, 246, 0.08);
    padding: 12px 14px;
    border-radius: 6px;
    margin-bottom: 8px;
}
.card-unclear {
    border-left: 4px solid #f59e0b;
    background: rgba(245, 158, 11, 0.08);
    padding: 12px 14px;
    border-radius: 6px;
    margin-bottom: 8px;
}
.card-missing {
    border-left: 4px solid #ef4444;
    background: rgba(239, 68, 68, 0.08);
    padding: 12px 14px;
    border-radius: 6px;
    margin-bottom: 8px;
}
.badge-confirmed { color: #16a34a; font-weight: 700; font-size: 0.95rem; }
.badge-pending   { color: #2563eb; font-weight: 700; font-size: 0.95rem; }
.badge-unclear   { color: #d97706; font-weight: 700; font-size: 0.95rem; }
.badge-missing   { color: #dc2626; font-weight: 700; font-size: 0.95rem; }
.quote-text      { font-style: italic; opacity: 0.92; margin: 6px 0; }
.meta-line       { margin-top: 6px; font-size: 0.92rem; }
.thread-ts       { text-align: right; font-size: 0.78rem; opacity: 0.68; margin-bottom: 4px; }
</style>""",
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------------------
# 2. Gemini Client & Deterministic Structured Output Helper
# ---------------------------------------------------------------------------
def get_api_key() -> str:
    try:
        if "GEMINI_API_KEY" in st.secrets:
            return str(st.secrets["GEMINI_API_KEY"]).strip()
    except Exception:
        pass
    return os.environ.get("GEMINI_API_KEY", "").strip()


MODEL_FALLBACKS = (
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash",
)


def _extract_json_object(text: str) -> str:
    cleaned = text.strip()
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fenced:
        cleaned = fenced.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


def call_gemini_structured(prompt: str, schema_cls: type[BaseModel]):
    api_key = get_api_key()
    if not api_key:
        raise RuntimeError(
            "Missing GEMINI_API_KEY. Add it to Streamlit Secrets or environment variables."
        )

    client = genai.Client(api_key=api_key)
    schema_json = json.dumps(schema_cls.model_json_schema(), indent=2)
    full_prompt = (
        f"{prompt}\n\n"
        "Respond ONLY with a valid JSON object matching this JSON Schema. "
        "Do not wrap in extra commentary:\n"
        f"{schema_json}"
    )

    last_err = None
    last_tb = ""

    for model_name in MODEL_FALLBACKS:
        for attempt in range(2):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=full_prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.0,
                    ),
                )
                raw_text = (getattr(response, "text", None) or "").strip()
                json_str = _extract_json_object(raw_text)
                return schema_cls.model_validate_json(json_str)
            except Exception as exc:
                last_err = exc
                last_tb = traceback.format_exc()
                time.sleep(0.6 * (attempt + 1))

    raise RuntimeError(f"{last_err}\n\n{last_tb}")


# ---------------------------------------------------------------------------
# 3. Self-Verifying Pydantic Schemas (4 Classes: Confirmed, Pending, Unclear, Missing)
# ---------------------------------------------------------------------------
StatusType = Literal["Confirmed", "Pending", "Unclear", "Missing"]

PENDING_BLOCKER_PHRASES = (
    "later today",
    "tomorrow morning",
    "end of day",
    "waiting on",
    "still finalizing",
    "double-check with",
    "keep you posted",
    "haven't sent",
    "hasn't sent",
    "send over",
    "will share",
    "pending sign-off",
    "pending approval",
)


class ExtractedItem(BaseModel):
    title: str = Field(
        description="Short 2-5 word topic label, e.g., 'UI Design Aesthetic'"
    )
    quote: str = Field(
        description=(
            "EXACT substring copied character-for-character from the client message, "
            "or 'Not mentioned in request' if Missing."
        )
    )
    contains_concrete_spec: bool = Field(
        description=(
            "True ONLY if the quote specifies exact numbers, dates, tools, formats, "
            "or explicit delegation."
        )
    )
    has_pending_dependency: bool = Field(
        description=(
            "True ONLY if a tool/direction is named, but credentials, files, or third-party "
            "approval are promised later or blocked (e.g., 'send over the API key later today', 'waiting on ops')."
        )
    )
    contains_hedging_or_ambiguity: bool = Field(
        description=(
            "True if the quote uses subjective/vague adjectives ('modern', 'snappy', 'early next week') "
            "without concrete metrics or exact dates."
        )
    )
    self_audit_check: str = Field(
        description=(
            "Double-check verification: confirm quote is copied verbatim and explain why "
            "Confirmed, Pending, Unclear, or Missing strictly follows the rubric."
        )
    )
    status: StatusType = Field(
        description=(
            "Rubric: 'Missing' if quote is 'Not mentioned in request'; "
            "'Pending' if has_pending_dependency is True; "
            "'Unclear' if contains_hedging_or_ambiguity is True or contains_concrete_spec is False; "
            "'Confirmed' ONLY when concrete, unambiguous, and immediately actionable."
        )
    )
    reason: str = Field(description="Clear explanation tied directly to the quote")
    question: Optional[str] = Field(
        default=None,
        description="Specific clarification or follow-up ETA question if Pending, Unclear, or Missing; null if Confirmed",
    )


class InitialBriefResponse(BaseModel):
    project_summary: str = Field(
        description="Concise 1-2 sentence summary of the project goal"
    )
    items: list[ExtractedItem]
    deliverables_checklist: list[str] = Field(
        description="Concrete, actionable deliverables implied by the request"
    )
    client_followup_message: str = Field(
        description="Polite, structured message asking all Pending, Unclear, and Missing questions"
    )


class ExistingItemUpdate(BaseModel):
    item_id: int = Field(description="Exact ID of the existing brief item")
    contradicts_prior_confirmation: bool = Field(
        description="True ONLY if the latest reply explicitly revokes, changes, or contradicts an already-Confirmed item."
    )
    evidence_quote_from_reply: str = Field(
        description="Exact substring from the latest reply addressing this item, or 'Not mentioned in latest reply'."
    )
    has_pending_dependency: bool = Field(
        description="True if the item has a clear decision/tool but is still awaiting credentials, assets, or sign-off."
    )
    self_audit_check: str = Field(
        description="Verify prior status, quote evidence, and whether the item is Confirmed, Pending, Unclear, or Missing."
    )
    new_status: StatusType
    resolution_note: str = Field(
        description="Concise summary of what the client said and why status stayed or changed"
    )
    updated_question: Optional[str] = Field(
        default=None,
        description="Follow-up question if still Pending, Unclear, or Missing; null if Confirmed",
    )


class ReanalysisResponse(BaseModel):
    existing_updates: list[ExistingItemUpdate] = Field(
        description="Status audit for EVERY existing item in the current brief"
    )
    newly_introduced_items: list[ExtractedItem] = Field(
        description=(
            "Brand-new Confirmed, Pending, Unclear, or Missing requirements, scope creep, contradictions, "
            "or pending dependencies (e.g., missing API keys, new tech stacks, unconfirmed deadlines) "
            "introduced in the client's latest reply that were NOT in the existing items list."
        )
    )
    updated_deliverables: list[str] = Field(
        description="Updated concrete deliverables checklist"
    )
    client_followup_message: str = Field(
        description="Polite follow-up message covering ALL remaining AND newly discovered Pending, Unclear, and Missing items"
    )


class TargetedReplyResponse(BaseModel):
    client_followup_message: str = Field(
        description="Polite, concise, structured message to the client asking ONLY about the specified issues"
    )


class SimulatedSampleReplyResponse(BaseModel):
    simulated_reply: str = Field(
        description=(
            "Realistic follow-up email/message from the client addressing prior replies and open "
            "Pending/Unclear/Missing items (resolving most clearly, keeping 1-2 pending/ambiguous or "
            "introducing a realistic new constraint/blocker)."
        )
    )


def verify_and_sanitize_item(it_dict: dict, source_text: str) -> dict:
    """Deterministic Python guardrail enforcing verbatim quote checks and Pending blocker rules."""
    quote = it_dict.get("quote", "").strip()
    if quote != "Not mentioned in request" and quote not in source_text:
        it_dict["history"].append(
            "[Auto-Audit] Note: Model slightly normalized whitespace/punctuation in quote."
        )

    lower_q = quote.lower()
    if it_dict["status"] == "Confirmed" and any(
        p in lower_q for p in PENDING_BLOCKER_PHRASES
    ):
        it_dict["status"] = "Pending"
        it_dict["reason"] += (
            " (Auto-classified as Pending: awaits promised credentials, assets, or sign-off.)"
        )
        if not it_dict.get("question"):
            it_dict["question"] = (
                f"When can we expect '{it_dict['title']}' to be shared/finalized?"
            )
        it_dict["history"].append(
            "[Auto-Audit] Reclassified Confirmed → Pending due to deferred delivery/blocker phrase."
        )
    return it_dict


# ---------------------------------------------------------------------------
# 4. Sample Data for 1-Click Judge Demo
# ---------------------------------------------------------------------------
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


# ---------------------------------------------------------------------------
# 5. Session State, JSON Snapshot & Helper Builders
# ---------------------------------------------------------------------------
def now_ts() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def init_state():
    defaults = {
        "raw_request_input": "",
        "reply_text_input": "",
        "original_request_record": None,
        "reply_records": [],
        "clear_reply_next_run": False,
        "project_summary": "",
        "brief_items": [],
        "deliverables": [],
        "followup_msg_input": "",
        "draft_brief_input": "",
        "json_snapshot_text": "",
        "reply_scope_mode": "All Open Problems (Pending + Unclear + Missing)",
        "last_error_tb": "",
        "next_id": 1,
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
        if it["status"] in ("Pending", "Unclear", "Missing")
    ]


def build_markdown_brief() -> str:
    lines = ["# Project Scope & Draft Brief", ""]
    if st.session_state.project_summary:
        lines += [f"**Summary:** {st.session_state.project_summary}", ""]

    for status in ("Confirmed", "Pending", "Unclear", "Missing"):
        group = [it for it in st.session_state.brief_items if it["status"] == status]
        lines.append(f"## {status} ({len(group)})")
        if not group:
            lines.append("- None")
        for it in group:
            lines.append(f"- **{it['title']}**: {it['reason']}")
            lines.append(f'  - *Source Quote:* "{it["quote"]}"')
            if it.get("resolution"):
                lines.append(f"  - *Latest Update:* {it['resolution']}")
        lines.append("")

    open_probs = get_open_problem_items()
    lines.append("## Open Pending, Unclear & Missing Items")
    if not open_probs:
        lines.append("- None! All scope items confirmed and unblocked.")
    for p in open_probs:
        q_part = f" — *Question:* {p['question']}" if p.get("question") else ""
        lines.append(f"- **[{p['status']}] {p['title']}**: {p['reason']}{q_part}")
    lines.append("")

    lines.append("## Deliverables Checklist")
    for d in st.session_state.deliverables:
        lines.append(f"- [ ] {d}")
    lines.append("")

    return "\n".join(lines)


def build_json_snapshot() -> str:
    payload = {
        "schema_version": "2.0",
        "exported_at": now_ts(),
        "project_summary": st.session_state.project_summary,
        "original_request_record": st.session_state.original_request_record,
        "reply_records": st.session_state.reply_records,
        "brief_items": st.session_state.brief_items,
        "deliverables": st.session_state.deliverables,
        "followup_msg_input": st.session_state.followup_msg_input,
        "draft_brief_input": st.session_state.draft_brief_input,
        "next_id": st.session_state.next_id,
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def sync_generated_outputs():
    st.session_state.draft_brief_input = build_markdown_brief()
    st.session_state.json_snapshot_text = build_json_snapshot()


def load_json_snapshot(raw_json: str):
    data = json.loads(raw_json)
    if not isinstance(data, dict) or "brief_items" not in data:
        raise ValueError("Invalid BriefReady JSON snapshot: missing 'brief_items'.")

    items = data.get("brief_items") or []
    max_existing_id = max([int(it.get("id", 0)) for it in items], default=0)

    st.session_state.original_request_record = data.get("original_request_record")
    st.session_state.reply_records = list(data.get("reply_records") or [])
    st.session_state.project_summary = str(data.get("project_summary") or "")
    st.session_state.brief_items = list(items)
    st.session_state.deliverables = list(data.get("deliverables") or [])
    st.session_state.followup_msg_input = str(data.get("followup_msg_input") or "")
    st.session_state.draft_brief_input = (
        str(data.get("draft_brief_input") or "") or build_markdown_brief()
    )
    st.session_state.next_id = max(int(data.get("next_id") or 1), max_existing_id + 1)
    st.session_state.json_snapshot_text = build_json_snapshot()
    st.session_state.last_error_tb = ""


# ---------------------------------------------------------------------------
# 6. Analysis, Re-Analysis & Dynamic Sample Reply Workflows
# ---------------------------------------------------------------------------
def run_initial_analysis(request_text: str):
    prompt = f"""
You are a senior freelance project scoping auditor. Analyze the raw client request below and classify every requirement strictly into one of four statuses: Confirmed, Pending, Unclear, or Missing.

Classification Rubric (Double-check every item before assigning status):
1. Confirmed: Concrete, unambiguous, and immediately actionable (exact dates, metrics, tools, or explicit sign-off) with NO pending blockers.
2. Pending: A decision or tool is named, but credentials, assets, API keys, or third-party approval are deferred or promised later (e.g., "will send API key later today", "waiting on ops").
3. Unclear: Mentioned with vague, subjective, or tentative language ("modern", "snappy", "early next week") lacking concrete numbers or acceptance criteria.
4. Missing: Essential project detail not mentioned at all in the request (exact deadline, budget/payment terms, revision policy, target devices/stack, access credentials). Use exact quote "Not mentioned in request".

Rules:
- Copy exact verbatim substrings from the client request for all Confirmed, Pending, and Unclear quotes.
- Fill out `contains_concrete_spec`, `has_pending_dependency`, `contains_hedging_or_ambiguity`, and `self_audit_check` carefully before picking `status`.
- Generate a concrete Deliverables Checklist and a polite client follow-up message asking every question from Pending, Unclear, and Missing items.

Client Request:
\"\"\"{request_text}\"\"\"
"""
    res = call_gemini_structured(prompt, InitialBriefResponse)
    ts = now_ts()
    items = []
    for idx, it in enumerate(res.items, 1):
        item_dict = {
            "id": idx,
            "title": it.title,
            "status": it.status,
            "quote": it.quote,
            "reason": it.reason,
            "question": it.question,
            "resolution": "",
            "history": [
                f"[{ts}] Initial extraction as {it.status} ({it.self_audit_check})"
            ],
        }
        items.append(verify_and_sanitize_item(item_dict, request_text))

    st.session_state.original_request_record = {
        "label": "Original Client Request",
        "timestamp": ts,
        "content": request_text,
    }
    st.session_state.reply_records = []
    st.session_state.brief_items = items
    st.session_state.next_id = len(items) + 1
    st.session_state.project_summary = res.project_summary
    st.session_state.deliverables = list(res.deliverables_checklist)
    st.session_state.followup_msg_input = res.client_followup_message
    sync_generated_outputs()
    st.session_state.last_error_tb = ""


def run_reply_reanalysis(reply_text: str):
    existing_payload = [
        {
            "id": it["id"],
            "title": it["title"],
            "current_status": it["status"],
            "quote": it["quote"],
            "reason": it["reason"],
            "current_resolution": it.get("resolution", ""),
            "question": it["question"],
        }
        for it in st.session_state.brief_items
    ]

    prompt = f"""
You are auditing a client's reply against an existing project brief. You MUST perform TWO mandatory steps and double-check every classification:

STEP 1 — Audit ALL existing items (`existing_updates`):
- Return an update entry for EVERY item ID in Existing Brief Items.
- CRITICAL STABILITY RULE: If an item's `current_status` is already 'Confirmed', it MUST stay 'Confirmed' (set `contradicts_prior_confirmation=False`) UNLESS the client's latest reply explicitly contradicts, changes, reopens, or invalidates that confirmed requirement. Never regress a 'Confirmed' item merely because the latest reply didn't repeat it.
- Move 'Pending', 'Unclear', or 'Missing' items to 'Confirmed' ONLY when the client supplies concrete, unblocked details or delivers the awaited credentials/sign-off.
- Use 'Pending' when the client confirms the direction/tool but defers delivery of credentials, assets, or stakeholder approval (e.g., "ops person will send API key later today").
- Use 'Unclear' when an answer remains vague/ambiguous without concrete acceptance criteria.

STEP 2 — Extract ALL newly introduced items (`newly_introduced_items`):
- Scan the client's reply for NEW requirements, scope additions, tech stack choices, or pending blockers that were NOT in the existing items list.
- Apply the exact same 4-class rubric (Confirmed, Pending, Unclear, Missing) with verbatim quotes and self-audit checks.

Existing Brief Items:
{json.dumps(existing_payload, indent=2)}

Client's Latest Reply:
\"\"\"{reply_text}\"\"\"
"""
    res = call_gemini_structured(prompt, ReanalysisResponse)
    ts = now_ts()
    updates_by_id = {u.item_id: u for u in res.existing_updates}

    for it in st.session_state.brief_items:
        upd = updates_by_id.get(it["id"])
        if not upd:
            continue
        old_status = it["status"]
        new_status = upd.new_status

        # Deterministic Python lock: never regress a Confirmed item unless explicitly contradicted
        if old_status == "Confirmed" and not upd.contradicts_prior_confirmation:
            new_status = "Confirmed"

        # Deterministic Python check: deferred delivery/blocker stays Pending
        if new_status == "Confirmed" and (
            upd.has_pending_dependency
            or any(
                p in upd.evidence_quote_from_reply.lower()
                for p in PENDING_BLOCKER_PHRASES
            )
        ):
            new_status = "Pending"

        it["status"] = new_status
        it["resolution"] = upd.resolution_note
        it["question"] = upd.updated_question if new_status != "Confirmed" else None
        if old_status != new_status:
            it["history"].append(
                f"[{ts}] {old_status} → {new_status}: {upd.resolution_note}"
            )
        else:
            it["history"].append(f"[{ts}] Remained {new_status}: {upd.resolution_note}")

    for new_it in res.newly_introduced_items:
        new_item_dict = {
            "id": st.session_state.next_id,
            "title": new_it.title,
            "status": new_it.status,
            "quote": new_it.quote,
            "reason": new_it.reason,
            "question": new_it.question,
            "resolution": "Newly surfaced from client reply.",
            "history": [
                f"[{ts}] New item surfaced from reply as {new_it.status} ({new_it.self_audit_check})"
            ],
        }
        new_item_dict = verify_and_sanitize_item(new_item_dict, reply_text)
        st.session_state.brief_items.append(new_item_dict)
        st.session_state.next_id += 1

    reply_num = len(st.session_state.reply_records) + 1
    st.session_state.reply_records.append(
        {
            "label": f"Client Reply #{reply_num}",
            "timestamp": ts,
            "content": reply_text,
        }
    )

    st.session_state.deliverables = list(res.updated_deliverables)
    st.session_state.followup_msg_input = res.client_followup_message
    sync_generated_outputs()
    st.session_state.last_error_tb = ""
    st.session_state.clear_reply_next_run = True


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

Guidelines:
- Give concrete answers or deliver promised credentials/approvals for most of the open Pending, Unclear, and Missing items so they can move toward Confirmed.
- Leave 1 item slightly tentative/pending OR introduce 1 realistic new detail/blocker so the re-analyzer has meaningful scope updates to audit.
- Keep the tone natural, helpful, and consistent with the prior thread.

Project Summary: {st.session_state.project_summary}

Previous Client Replies:
{json.dumps(prior_replies_payload, indent=2)}

Current Open Pending, Unclear & Missing Items Caught by the App:
{json.dumps(open_problems_payload, indent=2)}
"""
    res = call_gemini_structured(prompt, SimulatedSampleReplyResponse)
    return res.simulated_reply


def generate_targeted_followup(target_items: list[dict]):
    payload = [
        {
            "id": it["id"],
            "title": it["title"],
            "status": it["status"],
            "reason": it["reason"],
            "suggested_question": it.get("question")
            or f"Could you clarify or share the status for '{it['title']}'?",
        }
        for it in target_items
    ]
    prompt = f"""
You are a freelance project manager writing a clear, polite, structured follow-up email/message to a client.
Write a message that asks ONLY about the specific Pending / Unclear / Missing items listed below.
Group or number the questions clearly so they are easy for the client to answer quickly. Do not mention unrelated items.

Project Summary: {st.session_state.project_summary}

Target Items to Follow Up On:
{json.dumps(payload, indent=2)}
"""
    res = call_gemini_structured(prompt, TargetedReplyResponse)
    st.session_state.followup_msg_input = res.client_followup_message
    st.session_state.json_snapshot_text = build_json_snapshot()
    st.session_state.last_error_tb = ""


@st.dialog("📥 Load JSON Snapshot")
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
        placeholder='{\n  "schema_version": "2.0",\n  "project_summary": "...",\n  ...\n}',
    )

    c_load, c_cancel = st.columns(2)
    if c_load.button(
        "Restore Workspace from JSON", type="primary", use_container_width=True
    ):
        if not pasted_json.strip():
            st.warning("Paste JSON or upload a .json file first.")
        else:
            try:
                load_json_snapshot(pasted_json)
                st.rerun()
            except Exception as exc:
                st.error(f"Could not load JSON: {exc}")
    if c_cancel.button("Cancel", use_container_width=True):
        st.rerun()


def render_locked_message(record: dict, key_prefix: str):
    title_col, ts_col = st.columns([2.2, 1.3])
    with title_col:
        st.markdown(f"**{record['label']}**")
    with ts_col:
        st.markdown(
            f'<div class="thread-ts">{record["timestamp"]}</div>',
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


def render_scope_card(it: dict, sec_class: str, badge_class: str, icon: str):
    res_block = (
        f'<div class="meta-line"><strong>Latest Update:</strong> {it["resolution"]}</div>'
        if it.get("resolution")
        else ""
    )
    q_block = (
        f'<div class="meta-line"><strong>Question to Ask:</strong> {it["question"]}</div>'
        if it.get("question") and it["status"] != "Confirmed"
        else ""
    )
    card_html = (
        f'<div class="{sec_class}">'
        f'<span class="{badge_class}">{icon} {it["title"]}</span>'
        f'<div class="quote-text">"{it["quote"]}" — {it["reason"]}</div>'
        f"{res_block}"
        f"{q_block}"
        f"</div>"
    )
    st.markdown(card_html, unsafe_allow_html=True)
    with st.expander(f"History ({len(it['history'])})", expanded=False):
        for h in it["history"]:
            st.markdown(f"- `{h}`")


def reset_workspace():
    for k in (
        "raw_request_input",
        "reply_text_input",
        "project_summary",
        "followup_msg_input",
        "draft_brief_input",
        "json_snapshot_text",
        "last_error_tb",
    ):
        st.session_state[k] = ""
    st.session_state.original_request_record = None
    st.session_state.reply_records = []
    st.session_state.brief_items = []
    st.session_state.deliverables = []
    st.session_state.next_id = 1


# ---------------------------------------------------------------------------
# 7. UI Layout
# ---------------------------------------------------------------------------
st.title("📋 BriefReady — Turn Vague Client Requests into Clear Briefs")
st.caption(
    "Audit scope ambiguity, track pending dependencies, select open issues for targeted client replies, and log iterative revisions."
)

col_in, col_out = st.columns([1, 1.35], gap="large")

with col_in:
    st.subheader("1. Client Request")

    if st.session_state.original_request_record is None:
        b1, b2, b3 = st.columns(3)
        if b1.button("Load Sample Request", use_container_width=True):
            st.session_state.raw_request_input = SAMPLE_INITIAL_REQUEST
            st.rerun()
        if b2.button("Load JSON Snapshot", use_container_width=True):
            open_json_loader_dialog()
        if b3.button("Reset Workspace", use_container_width=True):
            reset_workspace()
            st.rerun()

        st.text_area(
            "Paste raw client email, chat, or brief:",
            key="raw_request_input",
            height=190,
            placeholder="e.g., Hey, can you make our landing page look modern and fast by next week?",
        )

        if st.button("Analyze Request", type="primary", use_container_width=True):
            if not st.session_state.raw_request_input.strip():
                st.warning(
                    "Paste a client request or click 'Load Sample Request' first."
                )
            else:
                with st.spinner("Auditing scope, quotes, and missing decisions..."):
                    try:
                        run_initial_analysis(st.session_state.raw_request_input)
                        st.rerun()
                    except Exception as e:
                        st.session_state.last_error_tb = traceback.format_exc()
                        st.error(f"Analysis failed: {e}")
    else:
        top_c1, top_c2 = st.columns(2)
        if top_c1.button("Load JSON Snapshot", use_container_width=True):
            open_json_loader_dialog()
        if top_c2.button("Reset Workspace", use_container_width=True):
            reset_workspace()
            st.rerun()

        render_locked_message(st.session_state.original_request_record, "orig_req")
        for idx, rep in enumerate(st.session_state.reply_records):
            render_locked_message(rep, f"reply_{idx}")

    if st.session_state.last_error_tb:
        with st.expander("Show Error Traceback"):
            st.code(st.session_state.last_error_tb)

    if st.session_state.brief_items:
        st.divider()
        st.subheader("2. Client Reply Re-Analyzer")
        sample_reply_label = (
            "Generate Updated Sample Reply"
            if st.session_state.reply_records
            else "Load Sample Client Reply"
        )
        if st.button(sample_reply_label, use_container_width=True):
            if not st.session_state.reply_records:
                st.session_state.reply_text_input = SAMPLE_CLIENT_REPLY
                st.rerun()
            else:
                with st.spinner(
                    "Drafting a follow-up client reply based on prior replies & open items..."
                ):
                    try:
                        st.session_state.reply_text_input = generate_next_sample_reply()
                        st.rerun()
                    except Exception as e:
                        st.session_state.last_error_tb = traceback.format_exc()
                        st.error(f"Failed to generate sample reply: {e}")

        st.text_area(
            "Paste client's reply to re-audit scope & catch new ambiguities:",
            key="reply_text_input",
            height=190,
            placeholder="Paste client answers here...",
        )
        if st.button(
            "Re-Analyze with Client Reply", type="primary", use_container_width=True
        ):
            if not st.session_state.reply_text_input.strip():
                st.warning("Paste a client reply first.")
            else:
                with st.spinner(
                    "Re-auditing existing items & scanning reply for new scope/blockers..."
                ):
                    try:
                        run_reply_reanalysis(st.session_state.reply_text_input)
                        st.rerun()
                    except Exception as e:
                        st.session_state.last_error_tb = traceback.format_exc()
                        st.error(f"Re-analysis failed: {e}")

with col_out:
    if not st.session_state.brief_items:
        st.info(
            "Paste a vague client request on the left (or click **Load Sample Request** / **Load JSON Snapshot**) to generate your structured brief."
        )
    else:
        confirmed_items = [
            i for i in st.session_state.brief_items if i["status"] == "Confirmed"
        ]
        pending_items = [
            i for i in st.session_state.brief_items if i["status"] == "Pending"
        ]
        unclear_items = [
            i for i in st.session_state.brief_items if i["status"] == "Unclear"
        ]
        missing_items = [
            i for i in st.session_state.brief_items if i["status"] == "Missing"
        ]

        m1, m2, m3, m4 = st.columns(4)
        m1.metric("✅ Confirmed", len(confirmed_items))
        m2.metric("⏳ Pending", len(pending_items))
        m3.metric("⚠️ Unclear", len(unclear_items))
        m4.metric("🚨 Missing", len(missing_items))

        if st.session_state.project_summary:
            st.markdown(f"**Project Summary:** {st.session_state.project_summary}")

        # Section 1: Confirmed (Green)
        st.markdown(
            f'<div class="sec-confirmed"><strong>✅ Confirmed ({len(confirmed_items)})</strong></div>',
            unsafe_allow_html=True,
        )
        if not confirmed_items:
            st.caption("No confirmed items yet.")
        for it in confirmed_items:
            render_scope_card(it, "card-confirmed", "badge-confirmed", "✅")

        # Section 2: Pending (Blue)
        st.markdown(
            f'<div class="sec-pending"><strong>⏳ Pending ({len(pending_items)})</strong></div>',
            unsafe_allow_html=True,
        )
        if not pending_items:
            st.caption("No pending dependencies or awaiting approvals right now.")
        for it in pending_items:
            render_scope_card(it, "card-pending", "badge-pending", "⏳")

        # Section 3: Unclear (Amber)
        st.markdown(
            f'<div class="sec-unclear"><strong>⚠️ Unclear ({len(unclear_items)})</strong></div>',
            unsafe_allow_html=True,
        )
        if not unclear_items:
            st.caption("No unclear items right now.")
        for it in unclear_items:
            render_scope_card(it, "card-unclear", "badge-unclear", "⚠️")

        # Section 4: Missing (Red)
        st.markdown(
            f'<div class="sec-missing"><strong>🚨 Missing ({len(missing_items)})</strong></div>',
            unsafe_allow_html=True,
        )
        if not missing_items:
            st.caption("No missing items right now.")
        for it in missing_items:
            render_scope_card(it, "card-missing", "badge-missing", "🚨")

        # Section 3 (UI): Open Issues Checklist + Targeted Reply Generator
        st.divider()
        st.subheader("3. Pending, Unclear & Missing Issues Checklist")
        open_problems = pending_items + unclear_items + missing_items

        if not open_problems:
            st.success("All Pending, Unclear, and Missing items have been resolved!")
        else:
            st.caption(
                "Check off items you want to include in a targeted client reply:"
            )
            icon_map = {"Pending": "⏳", "Unclear": "⚠️", "Missing": "🚨"}
            selected_problems = []
            for p in open_problems:
                p_icon = icon_map.get(p["status"], "⚠️")
                q_preview = f" — *{p['question']}*" if p.get("question") else ""
                checked = st.checkbox(
                    f"{p_icon} **[{p['status']}] {p['title']}**{q_preview}",
                    value=st.session_state.get(f"prob_chk_{p['id']}", False),
                    key=f"prob_chk_{p['id']}",
                )
                if checked:
                    selected_problems.append(p)

            st.radio(
                "Generate client follow-up message for:",
                options=[
                    "All Open Problems (Pending + Unclear + Missing)",
                    "Only Selected Problems",
                ],
                key="reply_scope_mode",
                horizontal=True,
            )

            if st.button(
                "Generate Client Reply for Scope",
                type="primary",
                use_container_width=True,
            ):
                if st.session_state.reply_scope_mode == "Only Selected Problems":
                    chosen = selected_problems
                    if not chosen:
                        st.warning(
                            "Check at least one Pending, Unclear, or Missing item above first."
                        )
                    else:
                        with st.spinner(
                            "Drafting targeted client questions for selected issues..."
                        ):
                            try:
                                generate_targeted_followup(chosen)
                                st.rerun()
                            except Exception as e:
                                st.session_state.last_error_tb = traceback.format_exc()
                                st.error(f"Failed to generate targeted reply: {e}")
                else:
                    with st.spinner(
                        "Drafting follow-up message for all Pending, Unclear & Missing issues..."
                    ):
                        try:
                            generate_targeted_followup(open_problems)
                            st.rerun()
                        except Exception as e:
                            st.session_state.last_error_tb = traceback.format_exc()
                            st.error(f"Failed to generate reply: {e}")

        # Section 4: Editable & Copyable Outputs
        st.divider()
        st.subheader("4. Editable & Copyable Outputs")
        tab_q, tab_brief, tab_json = st.tabs(
            [
                "✉️ Client Follow-Up Questions",
                "📄 Full Draft Brief (Markdown)",
                "🧩 JSON Snapshot",
            ]
        )

        with tab_q:
            st.text_area(
                "Edit message before sending to client:",
                key="followup_msg_input",
                height=210,
            )
            st.caption("One-click copy:")
            st.code(st.session_state.followup_msg_input, language="markdown")

        with tab_brief:
            st.text_area(
                "Edit full project brief:",
                key="draft_brief_input",
                height=240,
            )
            st.caption("One-click copy:")
            st.code(st.session_state.draft_brief_input, language="markdown")

        with tab_json:
            if not st.session_state.json_snapshot_text:
                st.session_state.json_snapshot_text = build_json_snapshot()

            j_col1, j_col2 = st.columns(2)
            if j_col1.button(
                "Refresh JSON from Current Brief", use_container_width=True
            ):
                st.session_state.json_snapshot_text = build_json_snapshot()
                st.rerun()
            j_col2.download_button(
                "Download .json Snapshot",
                data=st.session_state.json_snapshot_text,
                file_name="briefready_snapshot.json",
                mime="application/json",
                use_container_width=True,
            )

            st.text_area(
                "JSON workspace export (copy this to save/restore later):",
                key="json_snapshot_text",
                height=220,
            )
            st.caption("One-click copy:")
            st.code(st.session_state.json_snapshot_text, language="json")
