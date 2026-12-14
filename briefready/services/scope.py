"""Approval-gated scope state rebuild and deadline synchronization."""
from dataclasses import dataclass
from typing import Any, Callable
import re

from briefready_core import build_followup_message
from briefready.domain.requirements import recompute_project_summary
from briefready.domain.scope import (
    dedupe_client_inputs,
    enforce_pending_proposal_language,
    proposal_matches_item,
)


@dataclass(frozen=True)
class ScopeDependencies:
    extract_client_dependency_records: Callable[..., Any]
    derive_legacy_baseline: Callable[..., Any]
    now_ts: Callable[..., Any]
    _revised_deadline: Callable[..., Any]
    _normalize_decision_quote: Callable[..., Any]
    extract_deadline: Callable[..., Any]
    _has_real_acceptance_criteria: Callable[..., Any]
    _readiness_text: Callable[..., Any]


def _migrate_legacy_dependencies(state, deps) -> None:
    """Older snapshots stored one bundled record ("Client-provided credentials"); split it."""
    dependencies = state.get("client_dependencies", [])
    out, changed, seen = [], False, set()
    for dep in dependencies:
        if str(dep.get("title", "")).startswith("Client-provided"):
            fresh = deps.extract_client_dependency_records(
                dep.get("source_quote", ""), dep.get("source_reply", "")
            )
            if fresh:
                changed = True
                for f in fresh:
                    if f["title"] not in seen:
                        seen.add(f["title"])
                        out.append(f)
                continue
        if dep.get("title") not in seen:
            seen.add(dep.get("title"))
            out.append(dep)
    if changed:
        state.client_dependencies = out


def sync_item_deadlines(state, deps) -> None:
    """Requirement-level target dates follow the ACTIVE deadline. The original date is kept on
    each requirement as `baseline_target_date` and in `original_baseline` (never overwritten).
    Additions never receive an invented date, and item-specific dates are left alone."""
    baseline_deadline = (state.get("original_baseline") or {}).get(
        "deadline"
    )
    if not baseline_deadline:
        return
    revised, _ = deps._revised_deadline(state.get("scope_impact_proposals", []))
    active = revised or baseline_deadline
    ts = deps.now_ts()
    for item in state.brief_items:
        if "deadline" in str(item.get("title", "")).lower():
            continue  # deadline requirements have their own dedicated handling
        if item.get("initial_quote_source_id", "original") != "original":
            continue
        current = item.get("target_date")
        base_td = item.get("baseline_target_date") or current
        if not base_td:
            continue
        item["baseline_target_date"] = base_td
        if str(base_td).strip() != str(baseline_deadline).strip():
            continue  # a date specific to this requirement, not the project deadline
        if current != active:
            item["target_date"] = active
            item.setdefault("history", []).append(
                f"[{ts}] [Auto] Target date {current} → {active} "
                + ("(approved timeline change)." if revised else "(baseline restored).")
            )


def current_schedule_note(state, deps) -> str:
    baseline_deadline = (state.get("original_baseline") or {}).get(
        "deadline"
    )
    if not baseline_deadline:
        return ""
    revised, proposal = deps._revised_deadline(
        state.get("scope_impact_proposals", [])
    )
    if revised:
        return f"**Active deadline:** {revised} (approved change; original baseline: {baseline_deadline})"
    return f"**Deadline:** {baseline_deadline}"


def merge_duplicate_proposal_items(state, deps) -> None:
    """Several reply-created records for one change request become one requirement
    (all source quotes are preserved in `merged_sources`)."""
    items = state.get("brief_items", [])
    drop_ids = set()
    for proposal in state.get("scope_impact_proposals", []):
        if proposal.get("category") != "New Scope":
            continue
        group = [
            it
            for it in items
            if it.get("id") not in drop_ids
            and it.get("quote_source_id", "original") != "original"
            and proposal_matches_item(proposal, it)
        ]
        if len(group) < 2:
            continue
        keep = group[0]
        for dup in group[1:]:
            keep.setdefault("merged_sources", []).append(
                {
                    "title": dup.get("title"),
                    "quote": dup.get("quote"),
                    "source": dup.get("quote_source_id"),
                }
            )
            keep.setdefault("history", []).append(
                f"[{deps.now_ts()}] [Auto-Audit] Merged duplicate record '{dup.get('title')}' (same client statement)."
            )
            drop_ids.add(dup.get("id"))
    if drop_ids:
        state.brief_items = [
            it for it in items if it.get("id") not in drop_ids
        ]


def approved_scope_deliverables(state) -> list[str]:
    baseline = state.get("original_baseline") or {}
    deliverables = list(
        baseline.get("deliverables", state.get("deliverables", []))
    )
    for proposal in state.get("scope_impact_proposals", []):
        if proposal.get("approval_status") != "Approved":
            continue
        if proposal.get("category") == "New Scope":
            quote = (proposal.get("source_quote") or "").strip()
            matching_item = next(
                (
                    it
                    for it in state.get("brief_items", [])
                    if proposal_matches_item(proposal, it)
                ),
                None,
            )
            title = (matching_item or {}).get("title") or proposal.get(
                "title", "Approved change"
            )
            if title not in deliverables:
                deliverables.append(title)
    return deliverables


_STALE_APPROVAL_RULES = (
    (
        re.compile(
            r"\b(?:awaits?|awaiting)\s+(?:formal\s+|explicit\s+)*(?:scope\s+)?approval\s+and\s+",
            re.I,
        ),
        "Requires ",
    ),
    (
        re.compile(
            r"\s*[,;]?\s*(?:and\s+)?(?:is\s+|are\s+)?(?:currently\s+)?(?:pending|awaiting|awaits?)\s+"
            r"(?:formal\s+|explicit\s+)*(?:scope\s+)?(?:change[- ]request\s+)?approval\b[^.]*",
            re.I,
        ),
        "",
    ),
)


def _approved_reason_text(reason: str) -> str:
    """Remove 'awaiting/pending approval' wording from the description of an APPROVED change."""
    out = str(reason or "")
    for rx, repl in _STALE_APPROVAL_RULES:
        out = rx.sub(repl, out)
    out = re.sub(r"\s{2,}", " ", out).strip()
    out = re.sub(r"\s+([.,;])", r"\1", out)
    if out and out[-1] not in ".!?":
        out += "."
    return out


def rebuild_approved_scope_state(state, deps) -> None:
    """Rebuild approved deliverables and keep all unapproved proposals outside baseline scope."""
    _migrate_legacy_dependencies(state, deps)
    for proposal in state.get("scope_impact_proposals", []):
        enforce_pending_proposal_language(proposal)
        if proposal.get("category") == "Timeline Change" and proposal.get(
            "approval_status"
        ) not in {"Approved", "Rejected"}:
            proposal["requires_approval"] = True
            proposal["approval_status"] = "Pending Approval"
    baseline = state.get("original_baseline")
    if not baseline:
        baseline = deps.derive_legacy_baseline(
            {
                "brief_items": state.brief_items,
                "deliverables": state.deliverables,
                "client_inputs": state.client_inputs,
                "original_request_record": state.original_request_record,
                "project_summary": state.project_summary,
            }
        )
        state.original_baseline = baseline

    # Collapse legacy duplicate records for the same unresolved decision. Keep the
    # Unclear decision record; a duplicate Pending record is not a change request.
    ambiguous_quotes = {
        deps._normalize_decision_quote(p.get("source_quote", ""))
        for p in state.get("scope_impact_proposals", [])
        if p.get("category") == "Ambiguous" and p.get("source_quote")
    }
    if ambiguous_quotes:
        cleaned_items = []
        kept_ambiguous = set()
        for item in state.get("brief_items", []):
            key = deps._normalize_decision_quote(item.get("quote", ""))
            if key in ambiguous_quotes:
                if item.get("status") == "Unclear":
                    if key in kept_ambiguous:
                        continue
                    kept_ambiguous.add(key)
                    item["scope_classification"] = (
                        "Unresolved / Awaiting Client Decision"
                    )
                    item["requires_scope_approval"] = False
                    item["scope_approval_status"] = "Not Required"
                    item["question"] = (
                        item.get("question")
                        or "What rule should the platform apply? Please confirm the intended behavior before implementation."
                    )
                    item["implementation_readiness"] = "Blocked — Client Decision"
                    item["resolution"] = (
                        "Recorded as unresolved; no behavior has been assumed."
                    )
                    cleaned_items.append(item)
                # Drop any Pending/Confirmed duplicate for this ambiguous decision.
                continue
            cleaned_items.append(item)
        state.brief_items = cleaned_items

    state.deliverables = approved_scope_deliverables(state)
    # Preserve original dependencies and deduplicate semantically. Proposed integrations
    # contribute client inputs only after their change order is approved.
    baseline_inputs = list(baseline.get("client_inputs", []))
    merged = list(baseline_inputs)

    def add_client_input(value):
        nonlocal merged
        merged = dedupe_client_inputs([*merged, str(value or "")], baseline_inputs)

    for value in baseline_inputs:
        add_client_input(value)
    # Client inputs are the concrete artifacts/data explicitly requested from the
    # client in the immutable baseline. Requirement dependencies (e.g. an organizer
    # list needed to provision accounts) stay attached to their requirements and must
    # not be promoted into a new input or treated as a scope-status change.
    # Reply-specific dependencies are represented in client_dependencies separately.
    # Explicit integration credentials are tracked as client dependencies only once
    # the corresponding scope change has been approved.
    state.client_inputs = merged

    # Keep reply-specific dependencies in their separate, source-backed register.
    # Only attach a dependency to a requirement when the source explicitly supports it.
    reply_dep_titles = {
        str(d.get("title")) for d in state.get("client_dependencies", [])
    }
    for item in state.brief_items:
        if item.get("client_dependency") in reply_dep_titles:
            item["client_dependency"] = None
            item["has_pending_dependency"] = False

    # Link a reply-specific dependency only where the client's statement directly
    # identifies that input as necessary for that feature. Do not use loose token
    # overlap (e.g. "organizer list" matching "participant list") as evidence.
    for item in state.brief_items:
        if item.get("initial_quote_source_id", "original") == "original":
            continue
        item_title = str(item.get("title") or "").casefold()
        # Remove stale/generic dependency text carried by older snapshots. The
        # dependency register below remains the source of truth for client inputs.
        item["client_dependency"] = None
        item["has_pending_dependency"] = False
        for dependency in state.get("client_dependencies", []):
            dep_title = str(dependency.get("title") or "").casefold()
            if "email credential" in dep_title and "email notification" in item_title:
                item["client_dependency"] = dependency.get("title")
                item["has_pending_dependency"] = dependency.get("status") != "Provided"
                break

    # Campus details and the organizer list were already recorded as baseline
    # client-provided inputs. Keep them in the input register, not as new blockers
    # on the broad administrator-oversight requirement.
    for item in state.brief_items:
        if (
            item.get("initial_quote_source_id", "original") == "original"
            and "admin" in str(item.get("title") or "").casefold()
            and "oversee" in str(item.get("title") or "").casefold()
        ):
            item["client_dependency"] = None
            item["has_pending_dependency"] = False

    merge_duplicate_proposal_items(state, deps)

    for proposal in state.get("scope_impact_proposals", []):
        quote = (proposal.get("source_quote") or "").strip()
        if proposal.get("category") == "New Scope":
            for item in state.brief_items:
                if proposal_matches_item(proposal, item):
                    approved = proposal.get("approval_status") == "Approved"
                    # Only reply-created records can inherit a proposal's approval state.
                    # Existing baseline requirements remain approved; the proposal is additive.
                    is_reply_created = (
                        item.get("quote_source_id", "original") != "original"
                    )
                    if not is_reply_created:
                        continue
                    if item.get("manual_override"):
                        continue  # the freelancer decided this item's status by hand
                    item["requires_scope_approval"] = True
                    item["scope_approval_status"] = proposal.get(
                        "approval_status", "Pending Approval"
                    )
                    item["is_future_possibility"] = (
                        not approved
                        and bool(item.get("initial_quote"))
                        and "future"
                        in (
                            item.get("title", "")
                            + " "
                            + str(item.get("initial_quote", ""))
                        ).lower()
                    )
                    rejected = proposal.get("approval_status") == "Rejected"
                    if approved:
                        # Approved scope is Confirmed. Whether work can START is a separate
                        # readiness note (acceptance criteria / client inputs), not the status.
                        item["status"] = "Confirmed"
                        item["scope_classification"] = "Current Scope (Approved Change)"
                        if item.get("reason_pre_approval") is None:
                            item["reason_pre_approval"] = item.get("reason", "")
                        item["reason"] = _approved_reason_text(
                            item["reason_pre_approval"]
                        )
                        item["question"] = None
                        item["acceptance_criteria"] = (
                            item.get("acceptance_criteria")
                            if deps._has_real_acceptance_criteria(item)
                            else "To be defined and agreed after scope approval; do not treat as an acceptance baseline yet."
                        )
                        item["resolution"] = (
                            f"Approved change request ({proposal.get('proposal_id', 'n/a')}) "
                            f"on {proposal.get('approved_at') or 'date not recorded'}."
                        )
                        item["implementation_readiness"] = deps._readiness_text(item)
                        item["has_pending_dependency"] = bool(
                            item.get("client_dependency")
                        )
                    elif rejected:
                        is_original_future = (
                            "future"
                            in (
                                item.get("title", "")
                                + " "
                                + str(item.get("initial_quote", ""))
                            ).lower()
                        )
                        item["status"] = (
                            "Confirmed" if is_original_future else "Pending"
                        )
                        item["is_future_possibility"] = is_original_future
                        item["scope_classification"] = (
                            "Future / Conditional"
                            if is_original_future
                            else "Rejected Change"
                        )
                        item["question"] = (
                            None
                            if is_original_future
                            else "This proposed change was rejected and is not part of the approved scope."
                        )
                    else:
                        item["status"] = "Pending"
                        item["scope_classification"] = (
                            "Proposed Change — Awaiting Approval"
                        )
                        item["question"] = (
                            "This proposed addition is not part of the approved scope until the change request is approved."
                        )
                        item["acceptance_criteria"] = (
                            item.get("acceptance_criteria")
                            or "To be defined after approval; not yet part of the acceptance baseline."
                        )
                        item["resolution"] = (
                            "Linked to a proposed change request; excluded from approved scope pending explicit approval."
                        )
                        item["implementation_readiness"] = "Not in scope until approved"
                        if item.get("reason_pre_approval") is not None:
                            item["reason"] = item.pop("reason_pre_approval")

    # A requested date change is a proposal record, not a requirement in the
    # Confirmed/Pending/Unclear register. Remove reply-created deadline rows before
    # rebuilding counts and the markdown brief; retain any deadline requirement
    # explicitly present in the immutable original request.
    timeline_proposals = [
        p
        for p in state.get("scope_impact_proposals", [])
        if p.get("category") == "Timeline Change"
    ]
    timeline_quote_keys = {
        re.sub(r"\s+", " ", str(p.get("source_quote") or "").strip()).casefold()
        for p in timeline_proposals
        if p.get("source_quote")
    }
    retained_items = []
    for item in state.brief_items:
        source_id = item.get("quote_source_id", "original")
        item_quote = re.sub(
            r"\s+", " ", str(item.get("quote") or "").strip()
        ).casefold()
        initial_quote = re.sub(
            r"\s+", " ", str(item.get("initial_quote") or "").strip()
        ).casefold()
        is_reply_timeline_row = source_id != "original" and (
            "deadline" in str(item.get("title", "")).casefold()
            or item_quote in timeline_quote_keys
            or initial_quote in timeline_quote_keys
        )
        if not is_reply_timeline_row:
            retained_items.append(item)
    state.brief_items = retained_items

    # Attach a structured audit reference when a new-scope proposal reverses an
    # explicit exclusion in the immutable original request.
    original_content = str(
        (state.get("original_request_record") or {}).get("content") or ""
    )
    exclusion_section = re.search(
        r"(?is)(?:explicit\s+exclusions?|out\s+of\s+scope)\s*:?\s*(.*?)(?=\n\s*(?:\*\*[^\n]+\*\*|[A-Z][^\n]{0,60}:)\s*:?\s*\n|\Z)",
        original_content,
    )
    exclusion_lines = []
    if exclusion_section:
        exclusion_lines = [
            re.sub(r"^\s*[-*•]\s*", "", line).strip()
            for line in exclusion_section.group(1).splitlines()
            if re.match(r"^\s*[-*•]\s*\S", line)
        ]
    stop_words = {
        "based",
        "tracking",
        "track",
        "system",
        "feature",
        "support",
        "with",
        "from",
        "that",
        "this",
        "should",
        "would",
        "allow",
        "using",
    }
    for proposal in state.get("scope_impact_proposals", []):
        if proposal.get("category") != "New Scope":
            continue
        if proposal.get("original_exclusion_refs"):
            continue
        proposal_words = (
            set(
                re.findall(
                    r"[a-z0-9]+",
                    (
                        str(proposal.get("title", ""))
                        + " "
                        + str(proposal.get("source_quote", ""))
                    ).casefold(),
                )
            )
            - stop_words
        )
        matches = []
        for exclusion in exclusion_lines:
            exclusion_words = (
                set(re.findall(r"[a-z0-9]+", exclusion.casefold())) - stop_words
            )
            overlap = proposal_words & exclusion_words
            if len(overlap) >= 2:
                matches.append(
                    {
                        "source_id": "original",
                        "section": "Explicit exclusions",
                        "quote": exclusion,
                        "matched_terms": sorted(overlap),
                    }
                )
        if matches:
            proposal["reverses_original_exclusion"] = True
            proposal["original_exclusion_refs"] = matches
            proposal["affected_requirement"] = (
                "Reversal of original exclusion: " + matches[0]["quote"]
            )

    # Keep the approved deadline anchored to the original request until a timeline
    # proposal is explicitly approved.
    baseline_deadline = baseline.get("deadline")
    approved_deadlines = [
        p for p in timeline_proposals if p.get("approval_status") == "Approved"
    ]
    for item in state.brief_items:
        if "deadline" not in str(item.get("title", "")).lower():
            continue
        if baseline_deadline and not approved_deadlines:
            original_quote = item.get("initial_quote") or ""
            item["status"] = "Confirmed"
            item["target_date"] = baseline_deadline
            item["quote"] = original_quote
            item["quote_source_id"] = item.get("initial_quote_source_id", "original")
            item["quote_verified"] = bool(original_quote)
            item["quote_location"] = item.get(
                "initial_quote_location", "Pasted Client Request"
            )
            item["scope_classification"] = "Current Scope"
            item["resolution"] = (
                "Original approved deadline retained; proposed extension is awaiting approval."
            )
            item["resolution_source"] = "Original Client Request"
            item["resolution_quote"] = ""
            item["question"] = None
        elif approved_deadlines:
            approved_quote = approved_deadlines[-1].get("source_quote", "")
            revised = deps.extract_deadline(approved_quote)
            if revised:
                item["target_date"] = revised
                item["quote"] = approved_quote
                item["quote_source_id"] = approved_deadlines[-1].get(
                    "source_reply", "Client Reply"
                )
                item["resolution"] = "Revised deadline applied after explicit approval."
                item["resolution_source"] = approved_deadlines[-1].get(
                    "source_reply", "Client Reply"
                )
                item["resolution_quote"] = approved_quote

    sync_item_deadlines(state, deps)

    # Timeline is proposed separately; do not overwrite the baseline summary before approval.
    summary = baseline.get("project_summary", "")
    approved_timeline = [
        p
        for p in state.get("scope_impact_proposals", [])
        if p.get("category") == "Timeline Change"
        and p.get("approval_status") == "Approved"
    ]
    if approved_timeline:
        summary += "\n\nApproved schedule change: " + "; ".join(
            p.get("change_description", p.get("title", "")) for p in approved_timeline
        )
    pending = [
        p
        for p in state.get("scope_impact_proposals", [])
        if p.get("requires_approval", True)
        and p.get("approval_status", "Pending Approval") == "Pending Approval"
    ]
    if pending:
        summary += f"\n\nChange requests awaiting approval: {len(pending)}. These are excluded from the approved scope."
    state.project_summary = recompute_project_summary(
        summary, state.brief_items
    )

    if pending:
        names = ", ".join(p.get("title", "proposed change") for p in pending)
        state.followup_msg_input = (
            "Hello! Thank you for the update. We have recorded the requested changes: "
            + names
            + ". They are currently under review and are not yet included in the approved project scope. "
            "We will confirm the revised deliverables, estimates, and schedule after the change requests are approved."
        )
        state.followup_autogen = state.followup_msg_input
    else:
        current = state.get("followup_msg_input", "")
        if not current.strip() or current == state.get("followup_autogen"):
            fresh = build_followup_message(state.brief_items)
            state.followup_msg_input = fresh
            state.followup_autogen = fresh


