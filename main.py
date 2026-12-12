import html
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
/* Trim top padding & make Streamlit header compact/transparent */
.block-container {
    padding-top: 2.6rem !important;
}
[data-testid="stHeader"] {
    height: 2.2rem !important;
    min-height: 2.2rem !important;
    background: transparent !important;
}

/* Sticky thin top navigation bar */
.st-key-sticky_topbar {
    position: sticky !important;
    top: 2.2rem !important;
    z-index: 999 !important;
    background: rgba(255, 255, 255, 0.94) !important;
    backdrop-filter: blur(8px);
    border-bottom: 1px solid rgba(148, 163, 184, 0.28);
    padding: 4px 10px !important;
    margin-bottom: 10px !important;
}

@media (prefers-color-scheme: dark) {
    .st-key-sticky_topbar {
        background: rgba(14, 17, 23, 0.94) !important;
        border-bottom-color: rgba(148, 163, 184, 0.2);
    }
}

.st-key-sticky_topbar [data-testid="stHorizontalBlock"] {
    align-items: center !important;
    gap: 0.4rem !important;
}

.st-key-sticky_topbar button {
    padding-top: 0.2rem !important;
    padding-bottom: 0.2rem !important;
    min-height: 1.95rem !important;
    font-size: 0.85rem !important;
}

.topbar-brand-right {
    text-align: right;
    font-size: 0.88rem;
    font-weight: 700;
    letter-spacing: 0.02em;
    opacity: 0.85;
    white-space: nowrap;
}

/* Ensure pointer cursor over buttons and inner elements */
button,
[data-testid="stBaseButton-primary"],
[data-testid="stBaseButton-secondary"],
.stButton > button {
    cursor: pointer !important;
}
button > div,
button > span,
button > p,
.stButton > button > div {
    cursor: pointer !important;
    pointer-events: none;
}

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
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.1-flash-lite",
    "gemini-4-hydrogen",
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
# 3. Deterministic Verification, Access State Machine & Decomposition Layer
# ---------------------------------------------------------------------------
StatusType = Literal["Confirmed", "Pending", "Unclear", "Missing"]
AccessStageType = Literal[
    "not_applicable",
    "platform_selected",
    "invitation_sent",
    "invitation_received",
    "access_verified",
]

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

CONDITIONAL_DEFERRED_PATTERNS = (
    r"\bphase\s*2\b",
    r"\bmight consider\b",
    r"\bmaybe later\b",
    r"\bif budget allows\b",
    r"\bdepending on budget\b",
    r"\bnice[- ]to[- ]have\b",
    r"\bfuture (release|phase|version|update)\b",
    r"\bdown the road\b",
)

MEASURABLE_METRIC_RE = re.compile(
    r"(\bunder\s+\d+(\.\d+)?\s*(s|sec|seconds|ms|milliseconds|mb|kb)\b"
    r"|\bwithin\s+\d+(\.\d+)?\s*(s|sec|seconds|ms|milliseconds)\b"
    r"|\b<\s*\d+(\.\d+)?\s*(s|sec|ms)\b"
    r"|\b\d+(\.\d+)?%\s*(uptime|sla)\b"
    r"|\b\d+px\b)",
    re.IGNORECASE,
)

VAGUE_UX_TERMS_RE = re.compile(
    r"\b(smooth(ly)?|user[- ]friendly|intuitive|modern|snappy|seamless|clean|minimal|apple[- ]esque)\b",
    re.IGNORECASE,
)


def _normalize_for_match(text: str) -> str:
    return (
        text.replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2013", "-")
        .replace("\u2014", "-")
    )


def verify_verbatim_quote(quote: str, source_text: str) -> tuple[bool, str]:
    """
    Returns (is_verified, canonical_quote).
    Snaps minor whitespace/smart-quote differences back to the exact source substring.
    """
    q = (quote or "").strip()
    if not q or q.lower() == "not mentioned in request":
        return True, "Not mentioned in request"
    if q.lower() == "not mentioned in latest reply":
        return True, "Not mentioned in latest reply"

    if q in source_text:
        return True, q

    norm_q = _normalize_for_match(q)
    tokens = [re.escape(tok) for tok in norm_q.split()]
    if tokens:
        pattern = r"\s+".join(tokens)
        norm_src = _normalize_for_match(source_text)
        m = re.search(pattern, norm_src, flags=re.IGNORECASE)
        if m:
            exact_slice = source_text[m.start() : m.end()]
            return True, exact_slice

    return False, q


def classify_access_stage(text: str, title: str = "") -> AccessStageType:
    combined = f"{title} {text}".lower()
    is_access_topic = any(
        k in combined
        for k in (
            "access",
            "admin",
            "invite",
            "invitation",
            "login",
            "credentials",
            "account",
        )
    )
    if not is_access_topic:
        return "not_applicable"
    if any(re.search(p, combined) for p in ACCESS_VERIFIED_PATTERNS):
        return "access_verified"
    if any(re.search(p, combined) for p in ACCESS_INVITE_ONLY_PATTERNS):
        return "invitation_sent"
    if any(
        k in combined
        for k in ("shopify", "github", "aws", "stripe", "razorpay", "posthog")
    ):
        return "platform_selected"
    return "not_applicable"


def is_rejected_or_negated(text: str) -> bool:
    low = text.lower()
    return any(re.search(p, low) for p in REJECTION_PATTERNS)


def is_conditional_or_future(text: str) -> bool:
    low = text.lower()
    return any(re.search(p, low) for p in CONDITIONAL_DEFERRED_PATTERNS)


class SubRequirementSpec(BaseModel):
    label: str = Field(description="Short 2-5 word sub-requirement label")
    quote: str = Field(
        description="EXACT verbatim substring from the message, or 'Not mentioned in request'"
    )
    is_measurable_or_concrete: bool = Field(
        description="True ONLY if concrete/measurable (e.g. '<2s load', 'within 5s', 'Shopify', 'Razorpay'); False if vague ('smooth', 'user-friendly', 'modern') or omitted."
    )
    is_missing_detail: bool = Field(
        description="True if this is an unstated implementation detail or missing dependency."
    )
    reason: str
    question: Optional[str] = None


class ExtractedItem(BaseModel):
    title: str = Field(description="Short 2-5 word topic label")
    quote: str = Field(
        description=(
            "EXACT substring copied character-for-character from the client message, "
            "or 'Not mentioned in request' if Missing."
        )
    )
    is_rejected_suggestion: bool = Field(
        default=False,
        description="True ONLY if the client explicitly rejected, declined, or excluded this item.",
    )
    is_future_possibility: bool = Field(
        default=False,
        description=(
            "True ONLY when the client mentions a tentative/conditional/Phase 2 idea "
            "('might consider', 'maybe later', 'Phase 2', 'if budget allows')."
        ),
    )
    access_stage: AccessStageType = Field(
        default="not_applicable",
        description="For access/account items: platform_selected | invitation_sent | invitation_received | access_verified; otherwise not_applicable.",
    )
    contains_concrete_spec: bool = Field(
        description="True ONLY if the quote specifies concrete details, measurable targets, tools, or explicit feature inclusion."
    )
    has_pending_dependency: bool = Field(
        description="True ONLY if access/invite/export/credentials/approval are still pending or unverified."
    )
    contains_hedging_or_ambiguity: bool = Field(
        description="True if the quote uses vague/subjective wording ('smooth', 'user-friendly', 'modern', 'fast') without metrics."
    )
    sub_requirements: list[SubRequirementSpec] = Field(
        default_factory=list,
        description=(
            "Atomic decomposition of this requirement into independent sub-specs: "
            "(1) requested feature or measurable SLA, (2) vague UX expectations, (3) missing implementation details."
        ),
    )
    self_audit_check: str = Field(
        description="Verify verbatim quote, check if rejected/conditional, check access stage, and verify atomic splitting."
    )
    status: StatusType
    reason: str = Field(
        description="Up-to-date explanation tied directly to the verified quote"
    )
    question: Optional[str] = Field(
        default=None,
        description="Follow-up question if Pending, Unclear, or Missing and NOT a future possibility; null otherwise",
    )


class InitialBriefResponse(BaseModel):
    project_summary: str = Field(
        description="Concise 1-2 sentence summary of the confirmed/active project goal"
    )
    items: list[ExtractedItem]
    deliverables_checklist: list[str] = Field(
        description="Concrete deliverables the DEVELOPER builds/delivers (exclude client-provided access, raw exports, or API keys)."
    )
    client_inputs_checklist: list[str] = Field(
        default_factory=list,
        description="Inputs, access, exports, assets, or credentials the CLIENT must provide.",
    )
    client_followup_message: str = Field(
        description="Polite, structured message asking only active Pending, Unclear, and Missing questions"
    )


class ExistingItemUpdate(BaseModel):
    item_id: int = Field(description="Exact ID of the existing brief item")
    contradicts_prior_confirmation: bool = Field(
        description="True ONLY if the latest reply explicitly revokes, changes, or contradicts an already-Confirmed item."
    )
    evidence_quote_from_reply: str = Field(
        description=(
            "EXACT substring copied character-for-character from the latest reply that clarifies, "
            "updates, or addresses this item, or 'Not mentioned in latest reply'."
        )
    )
    access_stage: AccessStageType = Field(
        default="not_applicable",
        description="Updated access stage if this item involves account/admin access.",
    )
    has_pending_dependency: bool = Field(
        description="True if the item still awaits access verification, file/export delivery, credentials, or approval."
    )
    is_future_possibility: Optional[bool] = Field(
        default=None,
        description="Set to True if clarified as conditional/Phase 2, False if committed to current scope, or null to keep.",
    )
    decomposed_sub_items: list[SubRequirementSpec] = Field(
        default_factory=list,
        description=(
            "If the reply answers part of this item concretely (e.g., '<2s load' or '<5s checkout') "
            "while leaving another part vague ('smooth browsing') or missing, list the atomic sub-items here so they are tracked separately."
        ),
    )
    self_audit_check: str = Field(
        description="Verify verbatim quote from reply, access stage, and ensure reason/quote are updated without stale text."
    )
    new_status: StatusType
    updated_reason: str = Field(
        description="Up-to-date current reason reflecting the item's latest state (never leave stale 'not provided yet' text if now provided)."
    )
    resolution_note: str = Field(
        description="Concise summary of what the client said and why status stayed or changed"
    )
    updated_question: Optional[str] = Field(
        default=None,
        description="Follow-up question if still active Pending, Unclear, or Missing; null if Confirmed or future possibility",
    )


class ReanalysisResponse(BaseModel):
    updated_project_summary: str = Field(
        description="Synchronized 1-2 sentence summary reflecting the LATEST approved scope, budget, deadline, and stack."
    )
    existing_updates: list[ExistingItemUpdate] = Field(
        description="Status audit for EVERY existing item in the current brief"
    )
    newly_introduced_items: list[ExtractedItem] = Field(
        description="Brand-new items introduced in the client's latest reply that were NOT in existing items."
    )
    updated_deliverables: list[str] = Field(
        description="Updated developer deliverables checklist (only developer-built deliverables, reflecting latest approved values)."
    )
    updated_client_inputs: list[str] = Field(
        default_factory=list,
        description="Updated checklist of client-provided inputs (access, exports, assets, credentials).",
    )
    client_followup_message: str = Field(
        description="Polite follow-up message covering active Pending, Unclear, and Missing items"
    )


class TargetedReplyResponse(BaseModel):
    client_followup_message: str


class SimulatedSampleReplyResponse(BaseModel):
    simulated_reply: str


def apply_deterministic_guardrails(it_dict: dict, source_text: str) -> dict:
    """
    Deterministic Python enforcement layer for:
    1. Verbatim quote verification & exact substring snapping
    2. Access stage verification (invitation_sent != access_verified)
    3. Pending blocker detection
    4. Conditional/future isolation
    """
    raw_quote = it_dict.get("quote", "").strip()
    verified, canonical_quote = verify_verbatim_quote(raw_quote, source_text)
    it_dict["quote"] = canonical_quote
    it_dict["quote_verified"] = verified

    if not verified:
        it_dict["history"].append(
            f"[Auto-Audit] Warning: Quote could not be verified verbatim in source text: '{raw_quote}'"
        )
        if it_dict["status"] == "Confirmed":
            it_dict["status"] = "Unclear"
            it_dict["reason"] = (
                f"{it_dict['reason']} [Auto-Audit: Downgraded from Confirmed because evidence quote was not verbatim in message.]"
            )

    if it_dict.get("is_future_possibility") or is_conditional_or_future(
        canonical_quote
    ):
        it_dict["is_future_possibility"] = True
        it_dict["question"] = None
        return it_dict

    detected_stage = classify_access_stage(canonical_quote, it_dict.get("title", ""))
    model_stage = it_dict.get("access_stage", "not_applicable")
    effective_stage = (
        detected_stage if detected_stage != "not_applicable" else model_stage
    )
    it_dict["access_stage"] = effective_stage

    if effective_stage in (
        "platform_selected",
        "invitation_sent",
        "invitation_received",
    ):
        if it_dict["status"] == "Confirmed":
            it_dict["status"] = "Pending"
            it_dict["reason"] = (
                f"Access stage is '{effective_stage}' — actual access has not been verified yet."
            )
            if not it_dict.get("question"):
                it_dict["question"] = (
                    f"Could you confirm once '{it_dict['title']}' access is active and verified?"
                )
            it_dict["history"].append(
                f"[Auto-Audit] Locked status to Pending (access_stage={effective_stage}; invitation/selection is not verified access)."
            )
        return it_dict

    if it_dict["status"] == "Confirmed" and any(
        re.search(p, canonical_quote, flags=re.IGNORECASE)
        for p in PENDING_BLOCKER_PATTERNS
    ):
        it_dict["status"] = "Pending"
        it_dict["reason"] = (
            f"{it_dict['reason']} (Auto-classified as Pending: awaits delivery or verification.)"
        )
        if not it_dict.get("question"):
            it_dict["question"] = (
                f"When can we expect '{it_dict['title']}' to be delivered or verified?"
            )
        it_dict["history"].append(
            "[Auto-Audit] Reclassified Confirmed → Pending due to pending delivery/blocker phrase."
        )

    return it_dict


def decompose_compound_item(
    base_item: dict,
    sub_specs: list[SubRequirementSpec],
    source_text: str,
    source_label: str,
    ts: str,
) -> list[dict]:
    if base_item.get("is_future_possibility"):
        return [base_item]

    if len(sub_specs) >= 2:
        has_concrete = any(
            s.is_measurable_or_concrete and not s.is_missing_detail for s in sub_specs
        )
        has_non_concrete = any(
            (not s.is_measurable_or_concrete) or s.is_missing_detail for s in sub_specs
        )
        if has_concrete and has_non_concrete:
            atomic_items = []
            for idx, sub in enumerate(sub_specs):
                _, clean_q = verify_verbatim_quote(sub.quote, source_text)
                if sub.is_missing_detail or clean_q == "Not mentioned in request":
                    sub_status: StatusType = "Missing"
                elif sub.is_measurable_or_concrete:
                    sub_status = "Confirmed"
                else:
                    sub_status = "Unclear"

                child = {
                    "id": base_item["id"] if idx == 0 else -1,
                    "title": sub.label,
                    "status": sub_status,
                    "access_stage": "not_applicable",
                    "quote": clean_q,
                    "initial_quote": base_item.get("initial_quote", clean_q),
                    "quote_verified": True,
                    "reason": sub.reason,
                    "question": None
                    if sub_status == "Confirmed"
                    else (
                        sub.question
                        or f"Could you clarify the specific acceptance criteria for '{sub.label}'?"
                    ),
                    "is_future_possibility": False,
                    "resolution": f"Decomposed from '{base_item['title']}' in {source_label}."
                    if source_label != "Original Client Request"
                    else "",
                    "resolution_source": source_label
                    if source_label != "Original Client Request"
                    else "",
                    "resolution_quote": clean_q
                    if source_label != "Original Client Request"
                    else "",
                    "history": list(base_item["history"])
                    + [
                        f"[{ts}] Decomposed atomic sub-requirement '{sub.label}' as {sub_status} ({source_label})."
                    ],
                }
                atomic_items.append(apply_deterministic_guardrails(child, source_text))
            return atomic_items

    q_text = base_item.get("quote", "")
    if (
        base_item["status"] == "Confirmed"
        and MEASURABLE_METRIC_RE.search(q_text)
        and VAGUE_UX_TERMS_RE.search(q_text)
    ):
        vague_matches = sorted(
            {m.group(0).lower() for m in VAGUE_UX_TERMS_RE.finditer(q_text)}
        )
        vague_label = ", ".join(vague_matches)
        ux_item = {
            "id": -1,
            "title": f"UX Expectation ({vague_label})",
            "status": "Unclear",
            "access_stage": "not_applicable",
            "quote": q_text,
            "initial_quote": base_item.get("initial_quote", q_text),
            "quote_verified": base_item.get("quote_verified", True),
            "reason": (
                f"Subjective usability descriptor(s) ({vague_label}) lack measurable acceptance criteria "
                f"and were split from measurable performance targets."
            ),
            "question": f"What specific criteria or benchmarks define '{vague_label}' for you?",
            "is_future_possibility": False,
            "resolution": f"Split from '{base_item['title']}' in {source_label}.",
            "resolution_source": source_label,
            "resolution_quote": q_text,
            "history": [
                f"[{ts}] [Auto-Audit] Split vague UX expectation ({vague_label}) as Unclear from measurable target in '{base_item['title']}'."
            ],
        }
        base_item["history"].append(
            f"[{ts}] [Auto-Audit] Retained measurable target as Confirmed; split vague UX ({vague_label}) into separate Unclear item."
        )
        return [base_item, ux_item]

    return [base_item]


def recompute_project_summary(model_summary: str, items: list[dict]) -> str:
    base = (model_summary or "").strip()
    confirmed = [
        it
        for it in items
        if not it.get("is_future_possibility") and it["status"] == "Confirmed"
    ]
    pending = [
        it
        for it in items
        if not it.get("is_future_possibility") and it["status"] == "Pending"
    ]
    if not confirmed and not pending:
        return base

    confirmed_titles = ", ".join(it["title"] for it in confirmed[:6])
    pending_titles = ", ".join(it["title"] for it in pending[:4])
    audit_tail = []
    if confirmed_titles:
        audit_tail.append(f"Confirmed: {confirmed_titles}.")
    if pending_titles:
        audit_tail.append(f"Pending: {pending_titles}.")
    tail_str = " ".join(audit_tail)
    return f"{base} ({tail_str})" if base else tail_str


# ---------------------------------------------------------------------------
# 4. Sample & Pre-Analyzed Example Data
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
            "quote": "Not mentioned in request",
            "initial_quote": "Not mentioned in request",
            "quote_verified": True,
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
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def init_state():
    defaults = {
        "active_view": "home",  # "home" | "analyze" | "example"
        "raw_request_input": "",
        "reply_text_input": "",
        "original_request_record": None,
        "reply_records": [],
        "clear_reply_next_run": False,
        "project_summary": "",
        "brief_items": [],
        "deliverables": [],
        "client_inputs": [],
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
        if not it.get("is_future_possibility")
        and it["status"] in ("Pending", "Unclear", "Missing")
    ]


def get_future_possibility_items() -> list[dict]:
    return [
        it for it in st.session_state.brief_items if it.get("is_future_possibility")
    ]


def build_markdown_brief_from_data(
    summary: str,
    items: list[dict],
    deliverables: list[str],
    client_inputs: list[str],
) -> str:
    lines = ["# Project Scope & Draft Brief", ""]
    if summary:
        lines += [f"**Summary:** {summary}", ""]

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
            lines.append(f'  - *Current Evidence Quote:* "{it["quote"]}"')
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

    lines.append("## Developer Deliverables Checklist")
    if not deliverables:
        lines.append("- None")
    for d in deliverables:
        lines.append(f"- [ ] {d}")
    lines.append("")

    lines.append("## Client-Provided Inputs & Dependencies")
    if not client_inputs:
        lines.append("- None")
    for c_in in client_inputs:
        lines.append(f"- [ ] {c_in}")
    lines.append("")

    return "\n".join(lines)


def build_markdown_brief() -> str:
    return build_markdown_brief_from_data(
        st.session_state.project_summary,
        st.session_state.brief_items,
        st.session_state.deliverables,
        st.session_state.client_inputs,
    )


def build_json_snapshot() -> str:
    payload = {
        "schema_version": "3.0",
        "exported_at": now_ts(),
        "project_summary": st.session_state.project_summary,
        "original_request_record": st.session_state.original_request_record,
        "reply_records": st.session_state.reply_records,
        "brief_items": st.session_state.brief_items,
        "deliverables": st.session_state.deliverables,
        "client_inputs": st.session_state.client_inputs,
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
    for it in items:
        it.setdefault("initial_quote", it.get("quote", ""))
        it.setdefault("access_stage", "not_applicable")
        it.setdefault("quote_verified", True)

    max_existing_id = max([int(it.get("id", 0)) for it in items], default=0)

    st.session_state.original_request_record = data.get("original_request_record")
    st.session_state.reply_records = list(data.get("reply_records") or [])
    st.session_state.project_summary = str(data.get("project_summary") or "")
    st.session_state.brief_items = list(items)
    st.session_state.deliverables = list(data.get("deliverables") or [])
    st.session_state.client_inputs = list(data.get("client_inputs") or [])
    st.session_state.followup_msg_input = str(data.get("followup_msg_input") or "")
    st.session_state.draft_brief_input = (
        str(data.get("draft_brief_input") or "") or build_markdown_brief()
    )
    st.session_state.next_id = max(int(data.get("next_id") or 1), max_existing_id + 1)
    st.session_state.json_snapshot_text = build_json_snapshot()
    st.session_state.last_error_tb = ""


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
def run_initial_analysis(request_text: str):
    prompt = f"""
You are a senior freelance project scoping auditor. Analyze the raw client request below and classify every requirement into Confirmed, Pending, Unclear, or Missing.

Strict Rules:
1. Atomic Requirement Decomposition: Populate `sub_requirements` whenever a sentence mixes measurable targets with vague UX terms (e.g., "fast" + "smooth") OR requests a feature without implementation details (e.g., "search" requested vs. search fields/filters missing).
2. Rejected / Excluded Suggestions: If the client explicitly rejects or declines something ("we don't need X", "skip X"), set `is_rejected_suggestion=True` so it is NOT added as a required feature.
3. Conditional / Future Scope: If something is tentative, conditional, or Phase 2 ("might consider", "maybe later", "Phase 2", "if budget allows"), set `is_future_possibility=True` and `question=null`.
4. Access Lifecycle Stages: For account/admin access, never mark `Confirmed` unless access is explicitly verified. Sending an invitation is `invitation_sent` (`Pending`).
5. Separate Developer Deliverables (`deliverables_checklist`) from Client Inputs (`client_inputs_checklist`: admin access, database exports, brand assets, API keys).

Client Request:
\"\"\"{request_text}\"\"\"
"""
    res = call_gemini_structured(prompt, InitialBriefResponse)
    ts = now_ts()
    final_items: list[dict] = []
    next_id = 1

    for it in res.items:
        if it.is_rejected_suggestion or is_rejected_or_negated(it.quote):
            continue

        base_dict = {
            "id": next_id,
            "title": it.title,
            "status": it.status,
            "access_stage": it.access_stage,
            "quote": it.quote,
            "initial_quote": it.quote,
            "quote_verified": True,
            "reason": it.reason,
            "question": None if it.is_future_possibility else it.question,
            "is_future_possibility": bool(it.is_future_possibility),
            "resolution": "",
            "resolution_source": "",
            "resolution_quote": "",
            "history": [
                f"[{ts}] Initial extraction as {it.status} ({it.self_audit_check})"
            ],
        }
        base_dict = apply_deterministic_guardrails(base_dict, request_text)
        split_items = decompose_compound_item(
            base_dict,
            it.sub_requirements,
            request_text,
            "Original Client Request",
            ts,
        )
        for s_it in split_items:
            s_it["id"] = next_id
            next_id += 1
            final_items.append(s_it)

    st.session_state.original_request_record = {
        "label": "Original Client Request",
        "timestamp": ts,
        "content": request_text,
    }
    st.session_state.reply_records = []
    st.session_state.brief_items = final_items
    st.session_state.next_id = next_id
    st.session_state.project_summary = recompute_project_summary(
        res.project_summary, final_items
    )
    st.session_state.deliverables = list(res.deliverables_checklist)
    st.session_state.client_inputs = list(res.client_inputs_checklist)
    st.session_state.followup_msg_input = res.client_followup_message
    sync_generated_outputs()
    st.session_state.last_error_tb = ""


def run_reply_reanalysis(reply_text: str):
    reply_num = len(st.session_state.reply_records) + 1
    reply_label = f"Client Reply #{reply_num}"

    existing_payload = [
        {
            "id": it["id"],
            "title": it["title"],
            "current_status": it["status"],
            "access_stage": it.get("access_stage", "not_applicable"),
            "is_future_possibility": bool(it.get("is_future_possibility", False)),
            "quote": it["quote"],
            "reason": it["reason"],
            "current_resolution": it.get("resolution", ""),
            "question": it["question"],
        }
        for it in st.session_state.brief_items
    ]

    prompt = f"""
You are auditing a client's reply ({reply_label}) against an existing project brief.

Rules:
1. Synchronize `updated_project_summary`, `updated_deliverables`, and `updated_client_inputs` to reflect the LATEST approved scope, budget, deadline, and stack after {reply_label}. Keep client-provided access/exports/assets/API keys in `updated_client_inputs`, NOT `updated_deliverables`.
2. Audit EVERY existing item (`existing_updates`):
   - Keep `Confirmed` items `Confirmed` unless explicitly contradicted/revoked (`contradicts_prior_confirmation=True`).
   - NEVER confirm access merely because an invitation was sent or the client asks you to check access (`access_stage="invitation_sent"` -> `Pending`).
   - Always write an up-to-date `updated_reason` reflecting the item's CURRENT state (remove stale "not provided yet" text once attached/clarified).
   - If a reply partially resolves a vague item with a measurable target (e.g., "<2s load" or "<5s checkout") while leaving another part vague ("smooth browsing") or missing, populate `decomposed_sub_items` so each sub-requirement gets its own status.
3. Extract `newly_introduced_items` (ignoring rejected suggestions; marking conditional/Phase 2 ideas with `is_future_possibility=True`).

Current Project Summary:
{st.session_state.project_summary}

Existing Brief Items:
{json.dumps(existing_payload, indent=2)}

{reply_label}:
\"\"\"{reply_text}\"\"\"
"""
    res = call_gemini_structured(prompt, ReanalysisResponse)
    ts = now_ts()
    updates_by_id = {u.item_id: u for u in res.existing_updates}

    updated_list: list[dict] = []
    spawned_items: list[dict] = []

    for it in st.session_state.brief_items:
        upd = updates_by_id.get(it["id"])
        if not upd:
            updated_list.append(it)
            continue

        old_status = it["status"]
        new_status = upd.new_status
        raw_ev_quote = (upd.evidence_quote_from_reply or "").strip()
        has_reply_quote = bool(
            raw_ev_quote and raw_ev_quote.lower() != "not mentioned in latest reply"
        )

        verified_ev = True
        ev_quote = raw_ev_quote
        if has_reply_quote:
            verified_ev, ev_quote = verify_verbatim_quote(raw_ev_quote, reply_text)

        if upd.is_future_possibility is not None:
            it["is_future_possibility"] = bool(upd.is_future_possibility)

        if old_status == "Confirmed" and not upd.contradicts_prior_confirmation:
            new_status = "Confirmed"

        if has_reply_quote:
            det_stage = classify_access_stage(ev_quote, it["title"])
            eff_stage = det_stage if det_stage != "not_applicable" else upd.access_stage
            if eff_stage != "not_applicable":
                it["access_stage"] = eff_stage

        if (
            it.get("access_stage")
            in (
                "platform_selected",
                "invitation_sent",
                "invitation_received",
            )
            and new_status == "Confirmed"
        ):
            new_status = "Pending"

        if (
            not it.get("is_future_possibility")
            and new_status == "Confirmed"
            and (
                upd.has_pending_dependency
                or (
                    has_reply_quote
                    and any(
                        re.search(p, ev_quote, flags=re.IGNORECASE)
                        for p in PENDING_BLOCKER_PATTERNS
                    )
                )
            )
        ):
            new_status = "Pending"

        status_changed = old_status != new_status
        meaningful_update = status_changed or has_reply_quote

        it["status"] = new_status
        it["question"] = (
            None
            if (new_status == "Confirmed" or it.get("is_future_possibility"))
            else upd.updated_question
        )

        if has_reply_quote:
            it["quote"] = ev_quote
            it["quote_verified"] = verified_ev
            it["resolution_source"] = reply_label
            it["resolution_quote"] = ev_quote

        if upd.updated_reason and upd.updated_reason.strip():
            it["reason"] = upd.updated_reason.strip()

        if meaningful_update:
            it["resolution"] = upd.resolution_note
            quote_log = (
                f' | Quote ({reply_label}): "{ev_quote}"' if has_reply_quote else ""
            )
            if status_changed:
                it["history"].append(
                    f"[{ts}] {old_status} → {new_status} ({reply_label}): {upd.resolution_note}{quote_log}"
                )
            else:
                it["history"].append(
                    f"[{ts}] Updated in {reply_label} ({new_status}): {upd.resolution_note}{quote_log}"
                )

        split_result = decompose_compound_item(
            it,
            upd.decomposed_sub_items,
            reply_text,
            reply_label,
            ts,
        )
        updated_list.append(split_result[0])
        if len(split_result) > 1:
            spawned_items.extend(split_result[1:])

    for sp in spawned_items:
        sp["id"] = st.session_state.next_id
        st.session_state.next_id += 1
        updated_list.append(sp)

    for new_it in res.newly_introduced_items:
        if new_it.is_rejected_suggestion or is_rejected_or_negated(new_it.quote):
            continue

        new_item_dict = {
            "id": st.session_state.next_id,
            "title": new_it.title,
            "status": new_it.status,
            "access_stage": new_it.access_stage,
            "quote": new_it.quote,
            "initial_quote": new_it.quote,
            "quote_verified": True,
            "reason": new_it.reason,
            "question": None if new_it.is_future_possibility else new_it.question,
            "is_future_possibility": bool(new_it.is_future_possibility),
            "resolution": f"Newly surfaced from {reply_label}.",
            "resolution_source": reply_label,
            "resolution_quote": (
                new_it.quote if new_it.quote != "Not mentioned in request" else ""
            ),
            "history": [
                f"[{ts}] New item surfaced from {reply_label} as {new_it.status} ({new_it.self_audit_check})"
            ],
        }
        new_item_dict = apply_deterministic_guardrails(new_item_dict, reply_text)
        split_new = decompose_compound_item(
            new_item_dict,
            new_it.sub_requirements,
            reply_text,
            reply_label,
            ts,
        )
        for s_new in split_new:
            s_new["id"] = st.session_state.next_id
            st.session_state.next_id += 1
            updated_list.append(s_new)

    st.session_state.brief_items = updated_list
    st.session_state.reply_records.append(
        {
            "label": reply_label,
            "timestamp": ts,
            "content": reply_text,
        }
    )

    st.session_state.project_summary = recompute_project_summary(
        res.updated_project_summary, updated_list
    )
    st.session_state.deliverables = list(res.updated_deliverables)
    st.session_state.client_inputs = list(res.updated_client_inputs)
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
        placeholder='{\n  "schema_version": "3.0",\n  "project_summary": "...",\n  ...\n}',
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
                st.session_state.active_view = "analyze"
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


def render_scope_card(
    it: dict, sec_class: str, badge_class: str, icon: str, key_suffix: str = ""
):
    safe_title = html.escape(str(it.get("title", "")), quote=True)
    safe_quote = html.escape(str(it.get("quote", "")), quote=True)
    safe_reason = html.escape(str(it.get("reason", "")), quote=True)

    initial_q_block = ""
    if it.get("initial_quote") and it["initial_quote"] != it["quote"]:
        safe_init_q = html.escape(str(it["initial_quote"]), quote=True)
        initial_q_block = f'<div class="meta-line"><strong>Initial Request Quote:</strong> "{safe_init_q}"</div>'

    res_quote_block = ""
    if it.get("resolution_quote") and it["resolution_quote"] != it["quote"]:
        safe_src = html.escape(
            str(it.get("resolution_source") or "Client Reply"), quote=True
        )
        safe_res_q = html.escape(str(it["resolution_quote"]), quote=True)
        res_quote_block = (
            f'<div class="reply-quote">'
            f'<strong>Clarifying Quote ({safe_src}):</strong> "{safe_res_q}"'
            f"</div>"
        )

    res_block = ""
    if it.get("resolution"):
        safe_res = html.escape(str(it["resolution"]), quote=True)
        res_block = (
            f'<div class="meta-line"><strong>Latest Update:</strong> {safe_res}</div>'
        )

    q_block = ""
    if (
        it.get("question")
        and it["status"] != "Confirmed"
        and not it.get("is_future_possibility")
    ):
        safe_q = html.escape(str(it["question"]), quote=True)
        q_block = (
            f'<div class="meta-line"><strong>Question to Ask:</strong> {safe_q}</div>'
        )

    card_html = (
        f'<div class="{sec_class}">'
        f'<span class="{badge_class}">{icon} {safe_title}</span>'
        f'<div class="quote-text">"{safe_quote}" — {safe_reason}</div>'
        f"{initial_q_block}"
        f"{res_quote_block}"
        f"{res_block}"
        f"{q_block}"
        f"</div>"
    )
    st.markdown(card_html, unsafe_allow_html=True)
    with st.expander(f"History ({len(it['history'])})", expanded=False):
        for h in it["history"]:
            st.markdown(f"- `{h}`")


def render_analyzed_brief_board(
    summary: str,
    items: list[dict],
    key_prefix: str = "live",
):
    active_items = [i for i in items if not i.get("is_future_possibility")]
    future_items = [i for i in items if i.get("is_future_possibility")]

    confirmed_items = [i for i in active_items if i["status"] == "Confirmed"]
    pending_items = [i for i in active_items if i["status"] == "Pending"]
    unclear_items = [i for i in active_items if i["status"] == "Unclear"]
    missing_items = [i for i in active_items if i["status"] == "Missing"]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("✅ Confirmed", len(confirmed_items))
    m2.metric("⏳ Pending", len(pending_items))
    m3.metric("⚠️ Unclear", len(unclear_items))
    m4.metric("🚨 Missing", len(missing_items))

    if summary:
        st.markdown(f"**Project Summary:** {summary}")

    st.markdown(
        f'<div class="sec-confirmed"><strong>✅ Confirmed ({len(confirmed_items)})</strong></div>',
        unsafe_allow_html=True,
    )
    if not confirmed_items:
        st.caption("No confirmed items yet.")
    for idx, it in enumerate(confirmed_items):
        render_scope_card(
            it, "card-confirmed", "badge-confirmed", "✅", f"{key_prefix}_c_{idx}"
        )

    st.markdown(
        f'<div class="sec-pending"><strong>⏳ Pending ({len(pending_items)})</strong></div>',
        unsafe_allow_html=True,
    )
    if not pending_items:
        st.caption("No pending dependencies or awaiting approvals right now.")
    for idx, it in enumerate(pending_items):
        render_scope_card(
            it, "card-pending", "badge-pending", "⏳", f"{key_prefix}_p_{idx}"
        )

    st.markdown(
        f'<div class="sec-unclear"><strong>⚠️ Unclear ({len(unclear_items)})</strong></div>',
        unsafe_allow_html=True,
    )
    if not unclear_items:
        st.caption("No unclear items right now.")
    for idx, it in enumerate(unclear_items):
        render_scope_card(
            it, "card-unclear", "badge-unclear", "⚠️", f"{key_prefix}_u_{idx}"
        )

    st.markdown(
        f'<div class="sec-missing"><strong>🚨 Missing ({len(missing_items)})</strong></div>',
        unsafe_allow_html=True,
    )
    if not missing_items:
        st.caption("No missing items right now.")
    for idx, it in enumerate(missing_items):
        render_scope_card(
            it, "card-missing", "badge-missing", "🚨", f"{key_prefix}_m_{idx}"
        )

    if future_items:
        st.markdown(
            f'<div class="sec-future"><strong>🔮 Future / Conditional Scope ({len(future_items)})</strong></div>',
            unsafe_allow_html=True,
        )
        for idx, f_it in enumerate(future_items):
            render_scope_card(
                f_it, "card-future", "badge-future", "🔮", f"{key_prefix}_f_{idx}"
            )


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
    st.session_state.client_inputs = []
    st.session_state.next_id = 1


# ---------------------------------------------------------------------------
# 7. Sticky Thin Top Bar (Centered Nav Buttons + Right "BriefReady" Label)
# ---------------------------------------------------------------------------
with st.container(key="sticky_topbar"):
    _, nav_home, nav_analyze, nav_example, nav_brand = st.columns(
        [1.8, 1.15, 1.55, 1.5, 2.0]
    )

    if nav_home.button(
        "🏠 Home",
        type="primary" if st.session_state.active_view == "home" else "secondary",
        use_container_width=True,
    ):
        st.session_state.active_view = "home"
        st.rerun()

    if nav_analyze.button(
        "🔍 Analyze Request",
        type="primary" if st.session_state.active_view == "analyze" else "secondary",
        use_container_width=True,
    ):
        st.session_state.active_view = "analyze"
        st.rerun()

    if nav_example.button(
        "📌 Example Brief",
        type="primary" if st.session_state.active_view == "example" else "secondary",
        use_container_width=True,
    ):
        st.session_state.active_view = "example"
        st.rerun()

    with nav_brand:
        st.markdown(
            '<div class="topbar-brand-right">📋 BriefReady</div>',
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------------
# 8. Views: Home | Analyze Request | Example Brief
# ---------------------------------------------------------------------------
if st.session_state.active_view == "home":
    st.title("📋 BriefReady — Turn Vague Client Requests into Clear Briefs")
    st.markdown(
        '<div class="hero-sub">Audit scope ambiguity, separate blockers from confirmed specs, generate targeted client questions, and re-audit replies without losing history.</div>',
        unsafe_allow_html=True,
    )

    cta1, cta2, cta_pad = st.columns([1.4, 1.7, 3.9])
    if cta1.button("🚀 Analyze Request", type="primary", use_container_width=True):
        st.session_state.active_view = "analyze"
        st.rerun()
    if cta2.button("👀 View Analyzed Example", use_container_width=True):
        st.session_state.active_view = "example"
        st.rerun()

    st.markdown("### How BriefReady Works")
    s1, a1, s2, a2, s3 = st.columns([3, 0.55, 3, 0.55, 3])

    with s1:
        st.markdown(
            """<div class="flow-box">
                <div class="flow-step">Step 1</div>
                <div class="flow-title">Paste or Load Request</div>
                <div class="flow-desc">Drop in a messy client email, chat message, or project brief—or start from a sample/example case.</div>
            </div>""",
            unsafe_allow_html=True,
        )
    with a1:
        st.markdown('<div class="flow-arrow">→</div>', unsafe_allow_html=True)

    with s2:
        st.markdown(
            """<div class="flow-box">
                <div class="flow-step">Step 2</div>
                <div class="flow-title">Audit & Classify Scope</div>
                <div class="flow-desc">Items are split into Confirmed, Pending, Unclear, Missing, and Future/Conditional scope with quote evidence.</div>
            </div>""",
            unsafe_allow_html=True,
        )
    with a2:
        st.markdown('<div class="flow-arrow">→</div>', unsafe_allow_html=True)

    with s3:
        st.markdown(
            """<div class="flow-box">
                <div class="flow-step">Step 3</div>
                <div class="flow-title">Ask & Re-Audit Replies</div>
                <div class="flow-desc">Generate targeted questions for open items, paste client replies, and export an updated brief or JSON snapshot.</div>
            </div>""",
            unsafe_allow_html=True,
        )


elif st.session_state.active_view == "example":
    ex_bundle = build_preanalyzed_example_bundle()

    head_l, head_r = st.columns([3.5, 1.5])
    with head_l:
        st.title("📌 Analyzed Example Brief")
        st.caption(
            "Pre-analyzed sample showing how BriefReady breaks down a vague client portal request into structured scope buckets."
        )
    with head_r:
        st.write("")
        if st.button("Open in Analyzer", type="primary", use_container_width=True):
            load_preanalyzed_example_into_workspace()
            st.rerun()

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
    # Active View: "analyze"
    st.title("📋 BriefReady — Analyze Client Request")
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
                            st.session_state.reply_text_input = (
                                generate_next_sample_reply()
                            )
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
            render_analyzed_brief_board(
                st.session_state.project_summary,
                st.session_state.brief_items,
                key_prefix="live",
            )

            st.divider()
            st.subheader("3. Pending, Unclear & Missing Issues Checklist")
            open_problems = get_open_problem_items()

            if not open_problems:
                st.success(
                    "All active Pending, Unclear, and Missing items have been resolved!"
                )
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
                                    st.session_state.last_error_tb = (
                                        traceback.format_exc()
                                    )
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
