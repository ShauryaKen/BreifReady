"""Conservative Statement of Work generation from approved project state."""
import re
from datetime import datetime

from briefready.domain.evidence import is_placeholder_evidence
from briefready.domain.scope import proposal_matches_item

def _sow_bullet(values: list[str]) -> list[str]:
    cleaned = []
    seen = set()
    for value in values:
        text_value = re.sub(r"\s+", " ", str(value or "")).strip()
        key = text_value.casefold()
        if text_value and key not in seen:
            seen.add(key)
            cleaned.append(text_value)
    return [f"- {value}" for value in cleaned] or [
        "- Not specified in the analyzed source."
    ]


def _extract_explicit_exclusions(original_text: str) -> list[str]:
    """Extract only bullets found under an explicitly labelled exclusions section."""
    match = re.search(
        r"(?:^|\n)\s*(?:#+\s*)?(?:explicit\s+)?(?:out\s+of\s+scope|exclusions?|not\s+included)\s*:?\s*\n"
        r"(?P<body>(?:(?:\s*[-*•]\s*.+|.{1,240}\n)){1,20})",
        original_text or "",
        flags=re.I,
    )
    if not match:
        return []
    body = match.group("body")
    return [
        re.sub(r"^\s*[-*•]\s*", "", line).strip()
        for line in body.splitlines()
        if re.match(r"^\s*[-*•]\s*.+", line)
    ]


_NEEDED_BY_RE = re.compile(
    r"\b(?:later today|today|tomorrow|end of (?:the )?day|end of (?:the )?week|next week|"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day(?:,?\s+\w+\s+\d{1,2}(?:st|nd|rd|th)?)?|"
    r"\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*(?:\s+\d{4})?|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?)\b",
    re.IGNORECASE,
)


def _needed_by_from_quote(quote: str) -> str:
    """Only report a date the client actually wrote; otherwise leave a placeholder."""
    m = _NEEDED_BY_RE.search(quote or "")
    return (
        f"{m.group(0).strip()} (as stated by the client)"
        if m
        else "[date to be agreed]"
    )


def _signoff_schedule_lines(deliverables: list, deadline: str) -> list:
    final_date = (
        "[to be agreed]"
        if not deadline or str(deadline).lower().startswith("not specified")
        else str(deadline)
    )
    rows = [
        "| Milestone | Review window | Client approver | Target date |",
        "|---|---|---|---|",
    ]
    for d in deliverables:
        title = str(d).replace("|", "/")
        rows.append(
            f"| Acceptance of: {title} | [to be agreed] | [name / role] | [to be agreed] |"
        )
    rows.append(
        f"| Final acceptance of all deliverables | [to be agreed] | [name / role] | {final_date} |"
    )
    return rows


def _norm_phrase(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9 ]", " ", str(text or "").lower().replace("-", " "))
    return " ".join(cleaned.split())


def _exclusion_is_reversed(text: str, proposals: list) -> dict | None:
    """Return the approved change request that reversed this exclusion, if any."""
    key = _norm_phrase(re.sub(r"(?i)\s+exclusion\s*$", "", str(text or "")).strip(" ."))
    if not key:
        return None
    for p in proposals:
        if p.get("category") != "New Scope" or p.get("approval_status") != "Approved":
            continue
        for ref in p.get("original_exclusion_refs") or []:
            ref_key = _norm_phrase(str(ref.get("quote", "")).strip(" ."))
            if ref_key and (ref_key == key or ref_key in key or key in ref_key):
                return p
        # Fallback (exclusions written as plain lines have no structured reference):
        # every significant word of the exclusion appears in the approved change request.
        stop = {
            "based",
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
        ex_words = {w for w in key.split() if len(w) > 2} - stop
        p_words = set(
            _norm_phrase(
                " ".join(
                    str(p.get(f, ""))
                    for f in ("title", "source_quote", "change_description")
                )
            ).split()
        )
        if len(ex_words) >= 2 and ex_words <= p_words:
            return p
    return None


def _approved_schedule_change_count(proposals: list) -> int:
    return sum(
        1
        for p in proposals
        if p.get("category") == "Timeline Change"
        and p.get("approval_status") == "Approved"
    )


def _revised_deadline(proposals: list) -> tuple:
    """(new_date or None, proposal or None) from the latest approved timeline change."""
    approved = [
        p
        for p in proposals
        if p.get("category") == "Timeline Change"
        and p.get("approval_status") == "Approved"
    ]
    if not approved:
        return None, None
    p = approved[-1]
    for field in ("source_quote", "change_order_clause", "change_description"):
        date = extract_deadline(p.get(field, ""))
        if date:
            return date, p
    return None, p


def build_statement_of_work(state) -> str:
    """Build a conservative, editable SOW from source-backed and approved project data."""
    baseline = state.get("original_baseline") or {}
    original_record = state.get("original_request_record") or {}
    original_text = str(original_record.get("content") or "")
    all_items = state.get("brief_items", [])
    proposals = state.get("scope_impact_proposals", [])

    # Baseline requirements are eligible only when still Confirmed.
    baseline_items = [
        item
        for item in all_items
        if item.get("initial_quote_source_id") == "original"
        and item.get("status") == "Confirmed"
        and not item.get("is_future_possibility")
        and not item.get("requires_scope_approval")
        and item.get("scope_approval_status") not in {"Pending Approval", "Rejected"}
    ]

    # A reply-origin item is eligible only when its corresponding change proposal
    # has an explicit Approved decision.
    approved_reply_items = []
    for item in all_items:
        if item.get("initial_quote_source_id") == "original" or item.get(
            "is_future_possibility"
        ):
            continue
        if item.get("status") != "Confirmed":
            continue
        matching = [
            proposal
            for proposal in proposals
            if proposal.get("approval_status") == "Approved"
            and proposal_matches_item(proposal, item)
        ]
        if matching:
            approved_reply_items.append(item)

    included_items = baseline_items + approved_reply_items
    # Deliverables come only from items that are still Confirmed (or approved changes), so a
    # reopened item can never linger in the SoW through a stale AI-written checklist.
    deliverables = [
        str(i.get("title", "")).strip() for i in included_items if i.get("title")
    ]
    for proposal in proposals:
        if (
            proposal.get("approval_status") == "Approved"
            and proposal.get("category") == "New Scope"
        ):
            matching = next(
                (
                    it
                    for it in approved_reply_items
                    if proposal_matches_item(proposal, it)
                ),
                None,
            )
            title = (matching or {}).get("title") or proposal.get("title")
            if title and title not in deliverables:
                deliverables.append(title)

    pending_changes = [
        p
        for p in proposals
        if p.get("approval_status", "Pending Approval") == "Pending Approval"
    ]
    unresolved_items = [
        item
        for item in all_items
        if not item.get("is_future_possibility")
        and item.get("status") in {"Pending", "Unclear", "Missing"}
        and item.get("scope_approval_status") != "Approved"
    ]

    def _clean_label(text: str) -> str:
        t = re.sub(r"^[\s\-•*]+", "", str(text or "")).strip()
        t = re.sub(r"(?i)\s+(?:exclusion|excluded)\s*$", "", t).strip()
        return t.rstrip(". ").strip()

    def _clean_quote(text: str) -> str:
        return re.sub(r"^[\s\-•*]+", "", str(text or "")).strip()

    candidates = []
    for declined in state.get("declined_items", []):
        candidates.append(
            (
                _clean_label(declined.get("title") or declined.get("quote")),
                _clean_quote(declined.get("quote")),
                declined.get("source") or "Original Client Request",
            )
        )
    for text in _extract_explicit_exclusions(original_text):
        candidates.append(
            (_clean_label(text), _clean_quote(text), "Original Client Request")
        )

    exclusions: list[str] = []
    reversed_exclusions: list[tuple] = []
    seen_exclusions: set[str] = set()
    for label, quote, source in candidates:
        key = _norm_phrase(label)
        if not key or key in seen_exclusions:
            continue  # the same exclusion found in two places is listed once
        seen_exclusions.add(key)
        rp = _exclusion_is_reversed(label or quote, proposals)
        if rp:
            reversed_exclusions.append((label, rp))
            continue
        prefix = (
            "Excluded in the original request: "
            if source == "Original Client Request"
            else f"Declined by client ({source}): "
        )
        exclusions.append(
            prefix + label + ("" if is_placeholder_evidence(quote) else f' — "{quote}"')
        )
    for fut in all_items:
        if fut.get("is_future_possibility"):
            fq = fut.get("quote") or ""
            exclusions.append(
                f"Deferred / conditional, not committed: {fut.get('title', 'Item')}"
                + ("" if is_placeholder_evidence(fq) else f' — "{fq}"')
            )
    for rejected in proposals:
        if rejected.get("approval_status") == "Rejected":
            exclusions.append(
                f"Change request declined: {rejected.get('title', 'Proposed change')}"
            )
    summary = str(
        baseline.get("project_summary") or state.get("project_summary") or ""
    ).strip()
    summary = re.sub(
        r"\n*\s*(?:\*\*)?Requirement status:.*$", "", summary, flags=re.S
    ).strip()
    summary = re.sub(
        r"\n+\s*(?:Approved schedule change|Change requests awaiting approval):.*$",
        "",
        summary,
        flags=re.S,
    ).strip()
    baseline_deadline = (
        baseline.get("deadline") or "Not specified in the original request"
    )
    revised_date, revised_proposal = _revised_deadline(proposals)
    deadline = revised_date or baseline_deadline

    lines = [
        "# Statement of Work (Draft)",
        "",
        "> **Draft for review — not ready for signature.** This document is assembled from the analyzed original request and explicitly approved changes. Confirm all placeholders, commercial terms, acceptance procedures, and legal terms with the parties before signing.",
        "",
        "## 1. Project Details",
        "",
        f"- **Project:** {summary if summary else '[Project name not clearly specified — confirm]'}",
        "- **Client:** [Client legal name — confirm]",
        "- **Service provider:** [Provider legal name — confirm]",
        f"- **Current scope:** {len(baseline_items)} baseline requirement(s) + {len(approved_reply_items)} approved scope addition(s); {_approved_schedule_change_count(proposals)} approved schedule change(s); {len(unresolved_items)} unresolved decision(s).",
        "- **Prepared on:** " + datetime.now().strftime("%d %B %Y"),
        "",
        "## 2. Purpose and Background",
        "",
        summary or "Not specified in the original request.",
        "",
        "## 3. Scope of Work",
        "",
        "The following requirements are included because they appear in the original baseline as Confirmed, or are supported by an explicitly approved change request.",
        "",
    ]
    if included_items:
        for item in included_items:
            lines.append(f"### {item.get('title', 'Untitled requirement')}")
            lines.append(str(item.get("reason") or ""))
            if _has_real_acceptance_criteria(item):
                lines.append(
                    f"- **Source-backed acceptance criteria:** {item['acceptance_criteria']}"
                )
            else:
                lines.append(
                    "- **Acceptance criteria:** Not specified in the source; must be agreed before sign-off."
                )
            lines.append(f"- **Implementation readiness:** {_readiness_text(item)}.")
            if item.get("manual_override"):
                mo = item["manual_override"]
                lines.append(
                    f"- **Manually confirmed by the service provider on {mo.get('timestamp', '')}:** {mo.get('reason', '')}"
                )
            if item.get("quote") and not is_placeholder_evidence(item["quote"]):
                lines.append(f'- **Source evidence:** "{item["quote"]}"')
            lines.append("")
    else:
        lines.extend(
            [
                "- No requirements currently qualify for inclusion. Resolve the scope register before issuing an SOW.",
                "",
            ]
        )

    lines += [
        "## 4. Deliverables",
        "",
        *_sow_bullet(deliverables),
        "",
        "## 5. Explicit Exclusions",
        "",
        *_sow_bullet(exclusions),
        *(
            [
                "",
                "**Original exclusions reversed by approved change requests (kept for the audit trail, not active):**",
                *[
                    f'- {t} — reversed by approved change "{rp.get("title", "change request")}" on {rp.get("approved_at") or "date not recorded"}.'
                    for t, rp in reversed_exclusions
                ],
            ]
            if reversed_exclusions
            else []
        ),
        "",
        "## 6. Client Responsibilities and Dependencies",
        "",
    ]
    client_inputs = list(
        baseline.get("client_inputs", state.get("client_inputs", []))
    )
    lines.extend(_sow_bullet(client_inputs))
    dependencies = state.get("client_dependencies", [])
    if dependencies:
        lines.append("")
        lines.append(
            "The following reply-specific dependencies are recorded separately and remain subject to their stated conditions:"
        )
        for dep in dependencies:
            lines.append(
                f"- **{dep.get('title', 'Client dependency')}** ({dep.get('status', 'Pending Client Input')}): {dep.get('description', '')}"
            )
            if dep.get("condition"):
                lines.append(f"  - Condition: {dep['condition']}")
            lines.append(
                f"  - Needed by: {_needed_by_from_quote(dep.get('source_quote', ''))}"
            )
    approved_timeline_changes = [
        proposal
        for proposal in proposals
        if proposal.get("category") == "Timeline Change"
        and proposal.get("approval_status") == "Approved"
    ]
    lines += [
        "",
        "## 7. Schedule",
        "",
        f"- **Original baseline target date:** {baseline_deadline}.",
    ]
    if approved_timeline_changes:
        if revised_date:
            lines.append(
                f"- **Approved revised target date:** {revised_date} (changed from {baseline_deadline}; approved {revised_proposal.get('approved_at') or 'date not recorded'})."
            )
        for proposal in approved_timeline_changes:
            lines.append(
                f"- **Approved schedule change:** {(proposal.get('change_description') or proposal.get('title', 'Approved timeline change')).replace('Proposed extension', 'Extension')}"
            )
            if proposal.get("source_quote"):
                lines.append(f'  - Client evidence: "{proposal["source_quote"]}"')
        lines.append(
            "- Confirm the resulting contractual delivery date and milestone plan with both parties before signing."
        )
    else:
        lines.append(
            "- No approved timeline change is recorded. The original baseline date remains the only source-backed target date."
        )
    lines += [
        "",
        "## 8. Items Not Included in This Draft",
        "",
    ]
    if pending_changes:
        lines.append(
            "The following proposed changes are **not included** because they remain Pending Approval:"
        )
        lines.extend(
            _sow_bullet([p.get("title", "Proposed change") for p in pending_changes])
        )
    else:
        lines.append("- No change requests are currently pending approval.")
    if unresolved_items:
        lines.append("")
        lines.append(
            "The following unresolved requirements are excluded from committed implementation scope until clarified:"
        )
        lines.extend(
            _sow_bullet(
                [
                    f"{it.get('title', 'Untitled')} ({it.get('status', 'Open')}): {it.get('question') or it.get('reason') or 'Clarification required'}"
                    for it in unresolved_items
                ]
            )
        )
    lines += [
        "",
        "## 9. Change Control",
        "",
        "Any change to the scope, deliverables, schedule, assumptions, or responsibilities must be documented and approved in writing by authorized representatives of both parties before it is treated as part of the committed work. The original baseline remains the reference record; approved changes are tracked separately.",
        "",
        "## 10. Commercial and Legal Terms — To Be Completed",
        "",
        "- **Fees and pricing:** [Not provided — agree and insert].",
        "- **Payment schedule and invoicing:** [Not provided — agree and insert].",
        "- **Project milestones and review periods:** [Not provided — agree and insert].",
        "- **Warranty, support, and maintenance:** [Not provided — agree and insert].",
        "- **Intellectual property and licensing:** [Not provided — agree and insert].",
        "- **Confidentiality and data protection:** [Not provided — agree and insert].",
        "- **Termination and dispute resolution:** [Not provided — agree and insert].",
        "- **Governing law:** [Not provided — agree and insert].",
        "",
        "## 11. Acceptance and Sign-off",
        "",
        "The parties should define review periods and objective acceptance tests for each deliverable before signing. No acceptance criteria have been invented where the source material did not provide them.",
        "",
        "### Sign-off schedule",
        "",
        *_signoff_schedule_lines(deliverables, deadline),
        "",
        "### Signatures",
        "",
        "| For the Client | For the Service Provider |",
        "|---|---|",
        "| Name: ____________________ | Name: ____________________ |",
        "| Title: ____________________ | Title: ____________________ |",
        "| Signature: ________________ | Signature: ________________ |",
        "| Date: _____________________ | Date: _____________________ |",
        "",
        "---",
        "*Generated by BriefReady from the current project workspace. Review source evidence, approval records, and all placeholders before external use.*",
    ]
    return "\n".join(lines)


def extract_deadline(text: str) -> str | None:
    """Extract an explicitly stated date, tolerating Markdown emphasis around labels."""
    source = re.sub(r"[*_`]", "", str(text or ""))
    date = r"([A-Za-z]+\s+\d{1,2}(?:,\s*\d{4})?|\d{4}-\d{2}-\d{2})"
    # For a proposed change from one date to another, use the destination date.
    transition = re.search(
        rf"\bfrom\s+{date}\s*,?\s+to\s+([A-Za-z]+\s+\d{{1,2}},\s*\d{{4}}|\d{{4}}-\d{{2}}-\d{{2}})",
        source,
        flags=re.IGNORECASE,
    )
    if transition:
        return re.sub(r"\s+", " ", transition.group(2)).strip()
    patterns = [
        rf"(?:target\s+delivery|delivery\s+deadline|deadline|delivery\s+date)\s*(?:is|:)?\s*{date}",
        rf"\bby\s+{date}",
        rf"\b(?:from|until|to)\s+{date}",
        r"\b(\d{4}-\d{2}-\d{2})\b",
    ]
    for pattern in patterns:
        match = re.search(pattern, source, flags=re.IGNORECASE)
        if match:
            return re.sub(r"\s+", " ", match.group(1)).strip()
    return None




def _has_real_acceptance_criteria(item: dict) -> bool:
    ac = str(item.get("acceptance_criteria") or "").strip()
    return bool(ac) and not ac.lower().startswith("to be defined")


def _readiness_text(item: dict) -> str:
    needs = []
    if not _has_real_acceptance_criteria(item):
        needs.append("acceptance criteria")
    if item.get("client_dependency"):
        needs.append(f"client input: {item['client_dependency']}")
    return (
        "Ready to start"
        if not needs
        else "Approved scope, not yet ready to start. Needs " + "; ".join(needs)
    )


