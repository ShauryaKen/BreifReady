"""Initial request analysis workflow."""
from dataclasses import dataclass
from typing import Any, Callable

from briefready_core import build_followup_message
from briefready.ai.client import call_gemini_structured
from briefready.ai.prompts import initial_request_prompt
from briefready.domain.requirements import InitialBriefResponse
from briefready.domain.scope import filter_explicit_client_inputs, is_intake_invitation

@dataclass(frozen=True)
class InitialAnalysisDependencies:
    apply_deterministic_guardrails: Callable[..., dict]
    decompose_compound_item: Callable[..., list]
    extract_deadline: Callable[..., str | None]
    now_ts: Callable[[], str]
    is_rejected_or_negated: Callable[[str], bool]
    recompute_project_summary: Callable[..., str]
    source_for_item: Callable[..., str | None]
    sync_generated_outputs: Callable[[], None]
    verify_verbatim_quote: Callable[..., tuple[bool, str]]
    is_client_dependency_statement: Callable[[str], bool]


def run_initial_analysis(request_text: str, state, deps: InitialAnalysisDependencies):
    prompt = initial_request_prompt(request_text)
    res = call_gemini_structured(prompt, InitialBriefResponse)
    ts = deps.now_ts()
    original_request_record = {
        "id": "original",
        "label": "Original Client Request",
        "timestamp": ts,
        "content": request_text,
    }
    source_text = deps.source_for_item(
        {"quote_source_id": "original"},
        original_request_record,
        [],
    )
    if source_text is None:
        raise RuntimeError("Original request evidence source is unavailable.")

    final_items: list[dict] = []
    declined_records: list[dict] = []
    next_id = 1

    for it in res.items:
        if is_intake_invitation(it.quote) or deps.is_client_dependency_statement(it.quote):
            continue
        if it.is_rejected_suggestion or deps.is_rejected_or_negated(it.quote):
            _, declined_quote = deps.verify_verbatim_quote(it.quote, source_text)
            declined_records.append(
                {
                    "title": it.title,
                    "quote": declined_quote,
                    "source": "Original Client Request",
                    "timestamp": ts,
                }
            )
            continue

        base_dict = {
            "id": next_id,
            "title": it.title,
            "status": it.status,
            "access_stage": it.access_stage,
            "quote": it.quote,
            "quote_source_id": "original",
            "initial_quote": it.quote,
            "initial_quote_source_id": "original",
            "initial_quote_verified": True,
            "quote_verified": True,
            "reason": it.reason,
            "acceptance_criteria": getattr(it, "acceptance_criteria", None),
            "client_dependency": getattr(it, "client_dependency", None),
            "priority": getattr(it, "priority", None),
            "target_date": getattr(it, "target_date", None),
            "has_pending_dependency": bool(it.has_pending_dependency),
            "question": None if it.is_future_possibility else it.question,
            "is_future_possibility": bool(it.is_future_possibility),
            "scope_classification": (
                "Future / Conditional" if it.is_future_possibility else "Current Scope"
            ),
            "resolution": "",
            "resolution_source": "",
            "resolution_quote": "",
            "history": [
                f"[{ts}] Initial extraction proposed as {it.status}; deterministic evidence and status checks applied."
            ],
        }
        base_dict = deps.apply_deterministic_guardrails(base_dict, source_text)
        base_dict["initial_quote_verified"] = base_dict["quote_verified"]
        base_dict["initial_quote_location"] = base_dict.get("quote_location", "")
        split_items = deps.decompose_compound_item(
            base_dict,
            it.sub_requirements,
            source_text,
            "Original Client Request",
            "original",
            ts,
        )
        for s_it in split_items:
            s_it["id"] = next_id
            next_id += 1
            final_items.append(s_it)

    state.original_request_record = original_request_record
    state.reply_records = []
    state.brief_items = final_items
    state.next_id = next_id
    state.project_summary = deps.recompute_project_summary(
        res.project_summary, final_items
    )
    state.deliverables = list(res.deliverables_checklist)
    state.client_inputs = filter_explicit_client_inputs(
        list(res.client_inputs_checklist), request_text
    )
    state.client_dependencies = []
    state.original_baseline = {
        "project_summary": state.project_summary,
        "deliverables": list(state.deliverables),
        "client_inputs": list(state.client_inputs),
        "deadline": deps.extract_deadline(request_text),
        "source_id": "original",
        "created_at": ts,
        "immutable": True,
    }
    state.approval_decisions = []
    state.declined_items = declined_records
    state.scope_impact_proposals = []
    state.scope_impact_summary = ""
    state.followup_msg_input = build_followup_message(final_items)
    state.followup_autogen = state.followup_msg_input
    deps.sync_generated_outputs()
    state.last_error_tb = ""

