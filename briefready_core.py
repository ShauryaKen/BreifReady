"""
briefready_core.py — pure-Python logic for BriefReady (NO Streamlit import).

Everything here is deterministic and unit-testable:
  * quote verification, access-stage / pending / rejection / future detection
  * Pydantic schemas for the LLM responses
  * guardrails + decomposition + de-duplication
  * priority ordering, follow-up message builder, checklist + brief builders
  * validated JSON snapshot import
  * LLM error classification and prompt-safety helpers
"""

import copy
import difflib
import json
import os
import re
from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

# ---------------------------------------------------------------------------
# Types & constants
# ---------------------------------------------------------------------------
StatusType = Literal["Confirmed", "Pending", "Unclear", "Missing"]
AccessStageType = Literal[
    "not_applicable",
    "platform_selected",
    "invitation_sent",
    "invitation_received",
    "access_verified",
]
PriorityType = Literal["High", "Medium", "Low"]

VALID_STATUSES = ("Confirmed", "Pending", "Unclear", "Missing")
VALID_ACCESS_STAGES = (
    "not_applicable",
    "platform_selected",
    "invitation_sent",
    "invitation_received",
    "access_verified",
)
UNVERIFIED_ACCESS_STAGES = ("platform_selected", "invitation_sent", "invitation_received")
OPEN_STATUSES = ("Pending", "Unclear", "Missing")

NOT_MENTIONED_REQUEST = "Not mentioned in request"
NOT_MENTIONED_REPLY = "Not mentioned in latest reply"
NO_EVIDENCE_QUOTES = (NOT_MENTIONED_REQUEST.lower(), NOT_MENTIONED_REPLY.lower())

SNAPSHOT_VERSION = "3.1"
SUPPORTED_SNAPSHOT_VERSIONS = ("3.0", "3.1")
MAX_SNAPSHOT_CHARS = 2_000_000
MAX_SNAPSHOT_ITEMS = 300
MAX_INPUT_CHARS = 10_000
DEFAULT_FOLLOWUP_LIMIT = 7

PRIORITY_RANK = {"High": 0, "Medium": 1, "Low": 2}
STATUS_RANK = {"Missing": 0, "Pending": 1, "Unclear": 2, "Confirmed": 3}


def now_ts() -> str:
    """Timestamp in an explicit timezone (default IST; override with BRIEFREADY_TZ)."""
    tzname = os.environ.get("BRIEFREADY_TZ", "Asia/Kolkata")
    try:
        from zoneinfo import ZoneInfo

        now = datetime.now(ZoneInfo(tzname))
    except Exception:
        now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%d %H:%M %Z")


# ---------------------------------------------------------------------------
# Detection patterns
# ---------------------------------------------------------------------------
# (pattern, check_negation) — patterns that already contain a negation ("not yet",
# "haven't") skip the negation check.
_PENDING_RULES = (
    (
        r"\b(?:send|share|provide|deliver|forward|get back to you|follow up)\w*\b"
        r"[^.?!\n]{0,50}\b(?:later today|tomorrow|end of day|next week|soon)\b",
        True,
    ),
    (
        r"\b(?:later today|tomorrow|end of day|next week)\b"
        r"[^.?!\n]{0,50}\b(?:send|share|provide|deliver|forward)\w*\b",
        True,
    ),
    (r"\bwaiting (?:on|for)\b", True),
    (r"\bstill finalizing\b", True),
    (r"\bkeep you posted\b", True),
    (r"\b(?:haven'?t|hasn'?t|have not|has not) (?:sent|shared|provided|received)\b", False),
    (r"\bsend (?:it |them |that |those |the \w+ )?over\b", True),
    (r"\b(?:will|'ll|going to) (?:share|send|provide|forward)\b", True),
    (r"\bpending (?:sign[- ]?off|approval)\b", True),
    (r"\bbeing prepared\b", True),
    (r"\bneeds? access\b", True),
    (r"\bnot (?:yet )?(?:provided|shared|sent|received)\b", False),
)
PENDING_BLOCKER_RULES = tuple(
    (re.compile(p, re.IGNORECASE), neg) for p, neg in _PENDING_RULES
)

_NEGATION_BEFORE_RE = re.compile(
    r"(?:\b(?:no longer|not|never|already|stopped|isn'?t|aren'?t|wasn'?t)\b|n't)"
    r"\W+(?:\w+\W+){0,2}$",
    re.IGNORECASE,
)


def _is_negated(text: str, start: int) -> bool:
    prefix = text[max(0, start - 30) : start]
    prefix = re.split(r"[.;!?\n]", prefix)[-1]
    return bool(_NEGATION_BEFORE_RE.search(prefix))


def _match_unnegated(rules, text: str) -> bool:
    for rx, check_neg in rules:
        for m in rx.finditer(text):
            if check_neg and _is_negated(text, m.start()):
                continue
            return True
    return False


def has_pending_blocker(text: str) -> bool:
    """True when the text says something is still to be delivered / approved."""
    return _match_unnegated(PENDING_BLOCKER_RULES, text or "")


ACCESS_TOPIC_RE = re.compile(
    r"\b(?:access|admin|invites?|invited|invitation|log[- ]?in|credentials?|"
    r"api keys?|passwords?|accounts?(?!\s+(?:manager|executive|rep|team)))\b",
    re.IGNORECASE,
)

PLATFORM_RE = re.compile(
    r"\b(?:shopify|woocommerce|wordpress|webflow|wix|squarespace|github|gitlab|"
    r"bitbucket|aws|gcp|google cloud|azure|firebase|supabase|vercel|netlify|"
    r"heroku|cloudflare|digitalocean|stripe|razorpay|paypal|posthog|mixpanel|"
    r"amplitude|google analytics|ga4|segment|figma|notion|slack|jira|mailchimp|"
    r"sendgrid|twilio|hubspot|salesforce|zapier|airtable|sentry|datadog)\b",
    re.IGNORECASE,
)

_ACCESS_INVITE_RULES = tuple(
    (re.compile(p, re.IGNORECASE), True)
    for p in (
        r"\binvited you\b",
        r"\binvitation (?:has been |was )?sent\b",
        r"\bsent (?:you )?(?:an |the )?invite\b",
        r"\bwill (?:send|invite)\b[^.?!\n]{0,30}\b(?:invite|invitation|access)\b",
        r"\bcheck (?:whether|if) you can (?:access|see|log ?in)\b",
        r"\bconfirm (?:if|whether) you (?:can |have )?access\b",
        r"\blet me know if you can (?:access|see|log ?in)\b",
        r"\bawaiting access\b",
    )
)

_ACCESS_VERIFIED_RULES = tuple(
    (re.compile(p, re.IGNORECASE), True)
    for p in (
        r"\baccess (?:is |was |has been )?(?:verified|confirmed|working|granted|active)\b",
        r"\blogged in successfully\b",
        r"\b(?:login|log[- ]?in|credentials?) (?:works?|worked|is working|are working|verified)\b",
        r"\bcan access the (?:admin|dashboard|account|repo|repository|staging)\b",
        r"\bi can see the (?:admin|dashboard|account|repo|repository|staging)\b",
        r"\byou(?:'re| are) in\b(?!\s+(?:charge|control|touch|the loop|good hands))",
        r"\b(?:granted you|you now have access|added you as)\b",
    )
)

REJECTION_PATTERNS = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bdon'?t need\b",
        r"\bdo not need\b",
        r"\bskip (?:this|that|it)\b",
        r"\bnot in scope\b",
        r"\bout of scope\b",
        r"\bdecided against\b",
        r"\bno longer needed\b",
        r"\bdrop (?:this|that|it)\b",
    )
)
_AFFIRMATIVE_RE = re.compile(
    r"\b(?:must|should|need to|needs to|has to|have to|want|wants|require[sd]?|"
    r"please|include|build|support|but|however|also)\b",
    re.IGNORECASE,
)

CONDITIONAL_DEFERRED_PATTERNS = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bphase\s*2\b",
        r"\bmight consider\b",
        r"\bmaybe later\b",
        r"\bif budget allows\b",
        r"\bdepending on budget\b",
        r"\bnice[- ]to[- ]have\b",
        r"\bfuture (?:release|phase|version|update)\b",
        r"\bdown the road\b",
    )
)

MEASURABLE_METRIC_RE = re.compile(
    r"(?:\b(?:under|within|below|less than)\s+\d+(?:\.\d+)?\s*"
    r"(?:s|secs?|seconds?|ms|milliseconds?|mb|kb|minutes?|mins?)\b"
    r"|(?<![\w])<\s*\d+(?:\.\d+)?\s*(?:s|secs?|ms)\b"
    r"|\bin\s+\d+(?:\.\d+)?\s*(?:s|secs?|seconds?|ms)\b"
    r"|\b\d+(?:\.\d+)?\s*%\s*(?:uptime|sla)\b"
    r"|\b\d+\s?px\b)",
    re.IGNORECASE,
)

VAGUE_UX_TERMS_RE = re.compile(
    r"\b(?:smooth(?:ly)?|user[- ]friendly|intuitive|modern|snappy|seamless|clean|"
    r"minimal|apple[- ]esque|simple|easy|sleek|polished|professional|beautiful|"
    r"premium|nice|asap)\b",
    re.IGNORECASE,
)

HIGH_PRIORITY_RE = re.compile(
    r"\b(?:deadline|due date|launch|go[- ]live|budget|price|cost|payment|scope|"
    r"pages?|features?|deliverables?|access|credentials?|login|api keys?|"
    r"platform|content|assets?)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Small text helpers
# ---------------------------------------------------------------------------
def _normalize_for_match(text: str) -> str:
    return (
        text.replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2013", "-")
        .replace("\u2014", "-")
    )


def is_no_evidence(quote: Optional[str]) -> bool:
    q = (quote or "").strip().lower()
    return (not q) or q in NO_EVIDENCE_QUOTES


def _verify_single(q: str, source_text: str):
    if q in source_text:
        return True, q
    tokens = [re.escape(tok) for tok in _normalize_for_match(q).split()]
    if not tokens:
        return False, q
    m = re.search(
        r"\s+".join(tokens), _normalize_for_match(source_text), flags=re.IGNORECASE
    )
    if m:
        return True, source_text[m.start() : m.end()]
    return False, q


def verify_verbatim_quote(quote: str, source_text: str):
    """
    Returns (is_verified, canonical_quote). Snaps whitespace / smart-quote / case
    differences back to the exact source substring. Quotes containing '...' are
    verified piece by piece. Very short quotes (<3 chars) are never trusted.
    """
    q = (quote or "").strip().strip('"\u201c\u201d').strip()
    if not q or q.lower() == NOT_MENTIONED_REQUEST.lower():
        return True, NOT_MENTIONED_REQUEST
    if q.lower() == NOT_MENTIONED_REPLY.lower():
        return True, NOT_MENTIONED_REPLY
    if len(q) < 3:
        return False, q

    ok, canon = _verify_single(q, source_text)
    if ok:
        return True, canon

    parts = [p.strip() for p in re.split(r"\s*(?:\.\.\.|\u2026)\s*", q) if p.strip()]
    if len(parts) > 1:
        canons = []
        for p in parts:
            if len(p) < 3:
                return False, q
            ok, c = _verify_single(p, source_text)
            if not ok:
                return False, q
            canons.append(c)
        return True, " \u2026 ".join(canons)
    return False, q


def classify_access_stage(text: str, title: str = "") -> str:
    combined = f"{title} {text}"
    if not ACCESS_TOPIC_RE.search(combined):
        return "not_applicable"
    if _match_unnegated(_ACCESS_VERIFIED_RULES, combined):
        return "access_verified"
    if _match_unnegated(_ACCESS_INVITE_RULES, combined):
        return "invitation_sent"
    if PLATFORM_RE.search(combined):
        return "platform_selected"
    return "not_applicable"


def is_rejected_or_negated(text: str) -> bool:
    """
    True only when the text declines something AND nothing in the rest of the
    sentence still asks for work (so 'we don't need X, but it must do Y' is kept).
    """
    low = text or ""
    if not any(rx.search(low) for rx in REJECTION_PATTERNS):
        return False
    remainder = low
    for rx in REJECTION_PATTERNS:
        remainder = rx.sub(" ", remainder)
    return not _AFFIRMATIVE_RE.search(remainder)


def is_conditional_or_future(text: str) -> bool:
    return any(rx.search(text or "") for rx in CONDITIONAL_DEFERRED_PATTERNS)


def wrap_untrusted(text: str, tag: str) -> str:
    """Wrap pasted client text so it cannot close the delimiter or pose as instructions."""
    clean = re.sub(rf"</?\s*{re.escape(tag)}\s*>", "[tag removed]", text or "", flags=re.I)
    return f"<{tag}>\n{clean}\n</{tag}>"


def md_escape(text: str) -> str:
    """Neutralise markdown links/images/HTML coming from model output or client text."""
    out = str(text or "")
    for ch in ("\\", "[", "]", "<", ">", "`"):
        out = out.replace(ch, "\\" + ch)
    return out


# ---------------------------------------------------------------------------
# LLM response schemas
# ---------------------------------------------------------------------------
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
    priority: PriorityType = Field(
        default="Medium",
        description=(
            "How much the answer blocks starting work: High = blocks scoping or start "
            "(deadline, budget, core features, access), Medium = needed soon, Low = nice to know."
        ),
    )


class InitialBriefResponse(BaseModel):
    project_summary: str = Field(
        description=(
            "1-2 sentence summary using ONLY facts the client explicitly stated. "
            "Never invent details; write 'to be confirmed' for anything undecided."
        )
    )
    items: list[ExtractedItem]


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
    priority: Optional[PriorityType] = Field(
        default=None,
        description="Updated priority of the open question (High blocks starting work), or null to keep.",
    )


class ReanalysisResponse(BaseModel):
    updated_project_summary: str = Field(
        description=(
            "1-2 sentence summary of the LATEST agreed scope, budget, deadline and stack, "
            "using ONLY facts the client stated. No assumptions."
        )
    )
    existing_updates: list[ExistingItemUpdate] = Field(
        description="Status audit for EVERY existing item in the current brief"
    )
    newly_introduced_items: list[ExtractedItem] = Field(
        description="Brand-new items introduced in the client's latest reply that were NOT in existing items."
    )


class SimulatedSampleReplyResponse(BaseModel):
    simulated_reply: str


# ---------------------------------------------------------------------------
# Item helpers: priority, default questions, duplicates, summary
# ---------------------------------------------------------------------------
def item_priority(it: dict) -> str:
    p = it.get("priority")
    if p in PRIORITY_RANK:
        return p
    if it.get("is_future_possibility"):
        return "Low"
    if it.get("status") == "Pending":
        return "High"
    if HIGH_PRIORITY_RE.search(f"{it.get('title', '')} {it.get('reason', '')}"):
        return "High"
    return "Medium"


def default_question(it: dict) -> str:
    title = it.get("title", "this item")
    status = it.get("status")
    if status == "Missing":
        return f"Could you share the details for '{title}'? It isn't mentioned in the request."
    if status == "Pending":
        return f"When can you provide or confirm '{title}'?"
    return f"Could you clarify '{title}' with something concrete or measurable?"


def sort_open_items(items: list) -> list:
    def stable_id_key(value):
        if isinstance(value, (int, float)):
            return (0, value)
        return (1, str(value))

    return sorted(
        items,
        key=lambda it: (
            PRIORITY_RANK[item_priority(it)],
            STATUS_RANK.get(it.get("status"), 9),
            stable_id_key(it.get("id", 0)),
        ),
    )


def get_open_items(items: list) -> list:
    return [
        it
        for it in items
        if not it.get("is_future_possibility")
        and it.get("status") in OPEN_STATUSES
        # change requests awaiting the FREELANCER's approval are not questions for the client
        and not it.get("requires_scope_approval")
    ]


def _norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", (t or "").lower()).strip()


def find_duplicate(title: str, quote: str, existing: list, threshold: float = 0.86):
    """Return the existing item that this new item duplicates, or None."""
    nt = _norm_title(title)
    nq = _normalize_for_match(quote or "").strip().lower()
    for it in existing:
        et = _norm_title(it.get("title", ""))
        if nt and et:
            ratio = difflib.SequenceMatcher(None, nt, et).ratio()
            if nt == et or ratio >= threshold:
                return it
            eq = _normalize_for_match(it.get("quote", "")).strip().lower()
            if nq and not is_no_evidence(quote) and nq == eq and ratio >= 0.6:
                return it
    return None


_SUMMARY_TAIL_RE = re.compile(r"\s*\((?:Confirmed|Pending):[^()]*\)\s*$", re.S)


def strip_summary_tail(summary: str) -> str:
    out = (summary or "").strip()
    while True:
        new = _SUMMARY_TAIL_RE.sub("", out).strip()
        if new == out:
            return out
        out = new


def summary_with_audit(base: str, items: list) -> str:
    """Rendered summary = base text + a live (Confirmed / Pending) tail. Never stored."""
    base = strip_summary_tail(base)
    active = [it for it in items if not it.get("is_future_possibility")]

    def fmt(status: str, cap: int) -> str:
        titles = [it["title"] for it in active if it["status"] == status]
        if not titles:
            return ""
        shown = ", ".join(titles[:cap])
        extra = f" (+{len(titles) - cap} more)" if len(titles) > cap else ""
        return f"{status}: {shown}{extra}."

    tail = " ".join(x for x in (fmt("Confirmed", 6), fmt("Pending", 4)) if x)
    if not tail:
        return base
    return f"{base} ({tail})" if base else tail


def make_declined_record(title: str, quote: str, source: str, ts: str) -> dict:
    return {"title": title, "quote": quote, "source": source, "timestamp": ts}


# ---------------------------------------------------------------------------
# Deterministic guardrails & decomposition
# ---------------------------------------------------------------------------
def apply_deterministic_guardrails(it_dict: dict, source_text: str) -> dict:
    """
    1. Verbatim quote verification (unverified quotes cannot stay Confirmed)
    2. Confirmed requires a real quote (not 'Not mentioned ...')
    3. Future/conditional isolation
    4. Access stage (invitation/selection != verified access)
    5. Pending-blocker detection (negation aware)
    6. Every open item gets a question
    """
    it_dict.setdefault("history", [])
    raw_quote = (it_dict.get("quote") or "").strip()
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
                f"{it_dict.get('reason', '')} [Auto-Audit: Downgraded from Confirmed because evidence quote was not verbatim in message.]"
            )

    if it_dict["status"] == "Confirmed" and is_no_evidence(canonical_quote):
        it_dict["status"] = "Missing"
        it_dict["reason"] = (
            f"{it_dict.get('reason', '')} [Auto-Audit: Downgraded from Confirmed because no supporting quote exists.]"
        )
        it_dict["history"].append(
            "[Auto-Audit] Confirmed → Missing: a Confirmed item needs a real quote from the client."
        )

    if it_dict.get("is_future_possibility") or is_conditional_or_future(canonical_quote):
        it_dict["is_future_possibility"] = True
        it_dict["question"] = None
        return it_dict

    detected_stage = classify_access_stage(canonical_quote, it_dict.get("title", ""))
    model_stage = it_dict.get("access_stage", "not_applicable")
    effective_stage = (
        detected_stage if detected_stage != "not_applicable" else model_stage
    )
    it_dict["access_stage"] = effective_stage

    if effective_stage in UNVERIFIED_ACCESS_STAGES:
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
    elif it_dict["status"] == "Confirmed" and has_pending_blocker(canonical_quote):
        it_dict["status"] = "Pending"
        it_dict["reason"] = (
            f"{it_dict.get('reason', '')} (Auto-classified as Pending: awaits delivery or verification.)"
        )
        if not it_dict.get("question"):
            it_dict["question"] = (
                f"When can we expect '{it_dict['title']}' to be delivered or verified?"
            )
        it_dict["history"].append(
            "[Auto-Audit] Reclassified Confirmed → Pending due to pending delivery/blocker phrase."
        )

    if it_dict["status"] == "Confirmed":
        it_dict["question"] = None
    elif not it_dict.get("question"):
        it_dict["question"] = default_question(it_dict)
    return it_dict


def decompose_compound_item(
    base_item: dict,
    sub_specs: list,
    source_text: str,
    source_label: str,
    ts: str,
) -> list:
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
                if sub.is_missing_detail or clean_q == NOT_MENTIONED_REQUEST:
                    sub_status = "Missing"
                elif sub.is_measurable_or_concrete:
                    sub_status = "Confirmed"
                else:
                    sub_status = "Unclear"

                is_original = source_label == "Original Client Request"
                child = {
                    "id": base_item["id"] if idx == 0 else -1,
                    "title": sub.label,
                    "status": sub_status,
                    "access_stage": "not_applicable",
                    "priority": base_item.get("priority"),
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
                    "resolution": ""
                    if is_original
                    else f"Decomposed from '{base_item['title']}' in {source_label}.",
                    "resolution_source": "" if is_original else source_label,
                    "resolution_quote": "" if is_original else clean_q,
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
            "priority": "Medium",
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


# ---------------------------------------------------------------------------
# Follow-up questions, checklists, brief
# ---------------------------------------------------------------------------
def _question_text(it: dict) -> str:
    base = " ".join((it.get("question") or default_question(it)).split())
    quote = (it.get("quote") or "").strip()
    if (
        it.get("status") == "Unclear"
        and quote
        and not is_no_evidence(quote)
        and len(quote) <= 90
        and quote.lower() not in base.lower()
    ):
        base += f' (You wrote: "{quote}")'
    return base


def build_followup_message(items: list, limit: Optional[int] = DEFAULT_FOLLOWUP_LIMIT) -> str:
    """Short, numbered, prioritised client message built deterministically from open items."""
    open_items = sort_open_items(get_open_items(items))
    if not open_items:
        return (
            "Hi,\n\nThanks — everything in the brief is confirmed on my side, "
            "so I have no further questions right now.\n\nBest regards"
        )
    shown = open_items if limit is None else open_items[:limit]
    held = len(open_items) - len(shown)

    high = [it for it in shown if item_priority(it) == "High"]
    rest = [it for it in shown if item_priority(it) != "High"]

    lines = [
        "Hi,",
        "",
        "Thanks for the details. Before I start, I have a few questions (most important first):",
        "",
    ]
    n = 1
    use_headers = bool(high) and bool(rest)
    for header, group in (("Needed before I can start:", high), ("Also helpful to know:", rest)):
        if not group:
            continue
        if use_headers:
            lines.append(header)
        for it in group:
            lines.append(f"{n}. {_question_text(it)}")
            n += 1
        lines.append("")
    if held:
        lines.append(
            f"I've held back {held} lower-priority question{'s' if held != 1 else ''} "
            "for a later round so this stays short."
        )
        lines.append("")
    lines.append("Once I have these, I can confirm scope, timeline and an estimate.")
    lines.append("")
    lines.append("Best regards")
    return "\n".join(lines)


def derive_checklists(items: list):
    """
    Deliverables checklist: confirmed items are stated as facts; everything unresolved
    is marked 'To be confirmed'. Client inputs: what is still owed by / needed from the client.
    """
    deliverables, client_inputs = [], []
    active = [it for it in items if not it.get("is_future_possibility")]
    for it in active:
        if it["status"] == "Confirmed":
            deliverables.append(it["title"])
        else:
            deliverables.append(f"{it['title']} — To be confirmed")
    for it in active:
        if it["status"] == "Pending":
            client_inputs.append(f"{it['title']} — awaiting from client")
        elif it["status"] == "Missing":
            client_inputs.append(f"{it['title']} — decision/details needed from client")
    return deliverables, client_inputs


def build_markdown_brief_from_data(
    summary: str, items: list, declined: Optional[list] = None
) -> str:
    declined = declined or []
    lines = [
        "# Project Brief (Draft)",
        "",
        "> Only confirmed details are stated as facts. Everything else is marked **To be confirmed**.",
        "",
    ]
    full_summary = summary_with_audit(summary, items)
    if full_summary:
        lines += [f"**Summary:** {full_summary}", ""]

    active = [it for it in items if not it.get("is_future_possibility")]

    def render_group(title_text: str, group: list, tbc: bool):
        lines.append(f"## {title_text} ({len(group)})")
        if not group:
            lines.append("- None")
        for it in group:
            label = f"**{it['title']}**" + (" — **To be confirmed**" if tbc else "")
            lines.append(f"- {label}: {it['reason']}")
            lines.append(f'  - *Evidence Quote:* "{it["quote"]}"')
            if it.get("initial_quote") and it["initial_quote"] != it["quote"]:
                lines.append(f'  - *Initial Quote:* "{it["initial_quote"]}"')
            if it.get("resolution"):
                lines.append(f"  - *Latest Update:* {it['resolution']}")
        lines.append("")

    render_group("Confirmed Requirements", [i for i in active if i["status"] == "Confirmed"], False)
    for status in ("Pending", "Unclear", "Missing"):
        render_group(f"{status} — To Be Confirmed", [i for i in active if i["status"] == status], True)

    future_items = [it for it in items if it.get("is_future_possibility")]
    lines.append(f"## Future / Conditional (not in current scope) ({len(future_items)})")
    if not future_items:
        lines.append("- None")
    for f_it in future_items:
        lines.append(f"- **{f_it['title']}**: {f_it['reason']}")
        lines.append(f'  - *Quote:* "{f_it["quote"]}"')
    lines.append("")

    if declined:
        lines.append(f"## Declined by Client ({len(declined)})")
        for d in declined:
            lines.append(f'- **{d.get("title", "Item")}** — "{d.get("quote", "")}" ({d.get("source", "")})')
        lines.append("")

    deliverables, client_inputs = derive_checklists(items)
    lines.append("## Deliverables Checklist (confirmed details only)")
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

    lines.append("## Questions for the Client (prioritised)")
    ordered = sort_open_items(get_open_items(items))
    if not ordered:
        lines.append("- None! All active scope items are confirmed and unblocked.")
    for i, it in enumerate(ordered, 1):
        lines.append(f"{i}. **[{item_priority(it)}]** {it['title']} ({it['status']}): {_question_text(it)}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Validated snapshot import
# ---------------------------------------------------------------------------
class _MessageRecord(BaseModel):
    model_config = ConfigDict(extra="ignore")
    label: str = "Message"
    timestamp: str = ""
    content: str = ""


class _SnapshotItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: Optional[int] = None
    title: str = "Untitled item"
    status: str = "Unclear"
    access_stage: str = "not_applicable"
    priority: Optional[str] = None
    quote: str = ""
    initial_quote: Optional[str] = None
    quote_verified: bool = True
    reason: str = ""
    question: Optional[str] = None
    is_future_possibility: bool = False
    resolution: str = ""
    resolution_source: str = ""
    resolution_quote: str = ""
    history: list = Field(default_factory=list)

    @field_validator("status", mode="before")
    @classmethod
    def _status(cls, v):
        return v if v in VALID_STATUSES else "Unclear"

    @field_validator("access_stage", mode="before")
    @classmethod
    def _stage(cls, v):
        return v if v in VALID_ACCESS_STAGES else "not_applicable"

    @field_validator("priority", mode="before")
    @classmethod
    def _prio(cls, v):
        return v if v in PRIORITY_RANK else None

    @field_validator("history", mode="before")
    @classmethod
    def _hist(cls, v):
        return [str(x) for x in v] if isinstance(v, list) else []


def normalize_snapshot(raw_json: str) -> dict:
    """Parse + validate an exported snapshot. Raises ValueError with a readable message."""
    if not (raw_json or "").strip():
        raise ValueError("The snapshot is empty.")
    if len(raw_json) > MAX_SNAPSHOT_CHARS:
        raise ValueError("The snapshot is too large to import.")
    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Not valid JSON ({exc.msg} at line {exc.lineno}).") from exc
    if not isinstance(data, dict) or not isinstance(data.get("brief_items"), list):
        raise ValueError("Invalid BriefReady snapshot: 'brief_items' list is missing.")
    version = str(data.get("schema_version", "3.0"))
    if version not in SUPPORTED_SNAPSHOT_VERSIONS:
        raise ValueError(
            f"Unsupported snapshot version '{version}' (supported: {', '.join(SUPPORTED_SNAPSHOT_VERSIONS)})."
        )

    items, seen = [], set()
    for n, raw_item in enumerate(data["brief_items"][:MAX_SNAPSHOT_ITEMS], 1):
        if not isinstance(raw_item, dict):
            continue
        try:
            d = _SnapshotItem.model_validate(raw_item).model_dump()
        except ValidationError as exc:
            raise ValueError(f"Item #{n} is invalid: {exc.errors()[0]['msg']}") from exc
        if not d["initial_quote"]:
            d["initial_quote"] = d["quote"]
        if d["id"] is None or d["id"] <= 0 or d["id"] in seen:
            d["id"] = -1
        else:
            seen.add(d["id"])
        items.append(d)

    next_id = max(int(data.get("next_id") or 1) if str(data.get("next_id", "1")).lstrip("-").isdigit() else 1,
                  max(seen, default=0) + 1)
    for d in items:
        if d["id"] == -1:
            d["id"] = next_id
            next_id += 1

    def _record(obj):
        if not isinstance(obj, dict):
            return None
        try:
            return _MessageRecord.model_validate(obj).model_dump()
        except ValidationError:
            return None

    replies = [r for r in (_record(x) for x in (data.get("reply_records") or [])) if r]
    declined = []
    for d in data.get("declined_items") or []:
        if isinstance(d, dict):
            declined.append(
                {k: str(d.get(k, "")) for k in ("title", "quote", "source", "timestamp")}
            )

    return {
        "schema_version": version,
        "project_summary": strip_summary_tail(str(data.get("project_summary") or "")),
        "original_request_record": _record(data.get("original_request_record")),
        "reply_records": replies,
        "brief_items": items,
        "declined_items": declined,
        "followup_msg_input": str(data.get("followup_msg_input") or ""),
        "draft_brief_input": str(data.get("draft_brief_input") or ""),
        "next_id": next_id,
    }


# ---------------------------------------------------------------------------
# LLM error classification (used by the retry/fallback loop in app.py)
# ---------------------------------------------------------------------------
def classify_llm_error(exc: Exception):
    """
    Returns (action, friendly_message).
      action = 'fatal'      -> stop immediately (bad key / permission)
               'next_model' -> this model is unavailable or rate-limited; try the next one
               'retry'      -> transient; retry the same model once
    """
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    msg = str(exc).lower()
    if isinstance(exc, (ValidationError, json.JSONDecodeError)):
        return "retry", "The AI returned a malformed response. Please try again."
    if code in (401, 403) or "api key not valid" in msg or "api_key_invalid" in msg or "permission_denied" in msg:
        return "fatal", "The Gemini API key was rejected. Check GEMINI_API_KEY in Streamlit Secrets."
    if code == 429 or "resource_exhausted" in msg or "quota" in msg or "rate limit" in msg:
        return "next_model", "The AI service is rate-limited right now. Please wait a minute and try again."
    if code == 404 or "not found" in msg:
        return "next_model", "A configured Gemini model is not available for this key."
    if code == 400:
        return "next_model", "The AI service rejected the request."
    if (isinstance(code, int) and 500 <= code < 600) or any(
        k in msg for k in ("unavailable", "timeout", "timed out", "deadline", "overloaded", "connection")
    ):
        return "retry", "The AI service is temporarily unavailable. Please try again."
    return "retry", "The AI request failed. Please try again."


class LLMError(RuntimeError):
    """Raised with a provider-safe user message and optional retry delay."""

    def __init__(self, user_message: str, retry_after_s: float | None = None):
        super().__init__(user_message)
        self.user_message = user_message
        self.retry_after_s = retry_after_s
