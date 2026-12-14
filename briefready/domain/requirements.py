"""Validated request, reply, and scope change schemas."""
import re
from typing import Literal, Optional

from pydantic import BaseModel, Field

from briefready_core import MEASURABLE_METRIC_RE, VAGUE_UX_TERMS_RE
from briefready.domain.evidence import (
    apply_deterministic_guardrails,
    verify_verbatim_quote,
)

StatusType = Literal["Confirmed", "Pending", "Unclear", "Missing"]


AccessStageType = Literal[
    "not_applicable",
    "platform_selected",
    "invitation_sent",
    "invitation_received",
    "access_verified",
]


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
    acceptance_criteria: Optional[str] = Field(
        default=None,
        description="Acceptance criteria stated by the client, separately from the requirement statement.",
    )
    client_dependency: Optional[str] = Field(
        default=None,
        description="Client-provided input, approval, access, or asset needed; null if none is stated.",
    )
    priority: Optional[str] = Field(
        default=None, description="Priority stated in the source; null if not supplied."
    )
    target_date: Optional[str] = Field(
        default=None,
        description="Target date stated in the source; null if not supplied.",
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
    contradiction_evidence_quote: str = Field(
        default="Not mentioned in latest reply",
        description=(
            "EXACT substring from the latest reply that explicitly changes, revokes, "
            "or contradicts the previous confirmation; use the placeholder otherwise."
        ),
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


ChangeCategory = Literal[
    "Clarification",
    "New Scope",
    "Scope Reduction",
    "Dependency Change",
    "Timeline Change",
    "Commercial Term",
    "Ambiguous",
]


class ScopeImpactProposal(BaseModel):
    title: str = Field(description="Short title for the proposed change")
    category: ChangeCategory
    source_quote: str = Field(
        description="Exact verbatim quote from the latest client reply"
    )
    affected_requirement: str = Field(
        description="Existing requirement title or 'New requirement'"
    )
    change_description: str
    effort_delta_days: Optional[float] = Field(
        default=None,
        description="Indicative additional or reduced person-days; null if not estimable",
    )
    timeline_delta_days: Optional[int] = Field(
        default=None,
        description="Indicative calendar-day impact; null if not estimable",
    )
    impact_rationale: str
    assumptions_and_risks: list[str] = Field(default_factory=list)
    change_order_clause: str = Field(
        description="Polite, client-ready clause describing change, impact, assumptions, and need for approval"
    )
    requires_approval: bool = True


class ScopeImpactAnalysis(BaseModel):
    overall_summary: str
    proposals: list[ScopeImpactProposal]
    no_change_note: Optional[str] = None




def decompose_compound_item(
    base_item: dict,
    sub_specs: list[SubRequirementSpec],
    source_text: str,
    source_label: str,
    source_id: str,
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
                quote_verified, clean_q = verify_verbatim_quote(
                    sub.quote,
                    source_text,
                )
                if sub.is_missing_detail or not clean_q:
                    sub_status: StatusType = "Missing"
                elif quote_verified and sub.is_measurable_or_concrete:
                    sub_status = "Confirmed"
                else:
                    sub_status = "Unclear"

                child = {
                    "id": base_item["id"] if idx == 0 else -1,
                    "title": sub.label,
                    "status": sub_status,
                    "access_stage": "not_applicable",
                    "quote": clean_q,
                    "quote_source_id": source_id,
                    "initial_quote": base_item.get("initial_quote", clean_q),
                    "initial_quote_source_id": base_item.get(
                        "initial_quote_source_id",
                        source_id,
                    ),
                    "initial_quote_verified": base_item.get(
                        "initial_quote_verified",
                        base_item.get("quote_verified", True),
                    ),
                    "quote_verified": quote_verified,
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
            "quote_source_id": source_id,
            "initial_quote": base_item.get("initial_quote", q_text),
            "initial_quote_source_id": base_item.get(
                "initial_quote_source_id",
                source_id,
            ),
            "initial_quote_verified": base_item.get(
                "initial_quote_verified",
                base_item.get("quote_verified", True),
            ),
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
    """Build status counts only from the final classified requirement records."""
    base = (model_summary or "").strip()
    # Older snapshots may contain literal backslash-n sequences from generated text.
    base = base.replace("\\n", "\n")
    active = [it for it in items if not it.get("is_future_possibility")]
    counts = {
        status: sum(1 for it in active if it.get("status") == status)
        for status in ("Confirmed", "Pending", "Unclear", "Missing")
    }
    future_count = sum(1 for it in items if it.get("is_future_possibility"))
    status_line = " | ".join(f"{name}: {count}" for name, count in counts.items())
    status_line += f" | Future / Conditional: {future_count}"
    # Strip stale generated status/schedule sections before rebuilding the summary.
    base = re.split(r"\n\s*\*\*Requirement status:\*\*", base, maxsplit=1, flags=re.I)[
        0
    ]
    base = re.split(
        r"\n\s*Change requests awaiting approval:", base, maxsplit=1, flags=re.I
    )[0]
    base = re.split(r"\n\s*Approved schedule change:", base, maxsplit=1, flags=re.I)[0]
    base = base.strip()
    return (
        f"{base}\n\n**Requirement status:** {status_line}"
        if base
        else f"**Requirement status:** {status_line}"
    )

