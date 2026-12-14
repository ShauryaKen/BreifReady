"""Deterministic scope matching, deduplication, and proposal guardrails."""
import re

def dedupe_client_inputs(
    values: list[str], baseline_values: Optional[list[str]] = None
) -> list[str]:
    """Deduplicate exact and bundled repeats without dropping distinct inputs."""
    baseline_values = baseline_values or []
    baseline_keys = {normalize_dependency_key(v) for v in baseline_values}
    out: list[str] = list(baseline_values)
    seen = set(baseline_keys)
    for raw in values:
        raw_value = re.sub(r"\s+", " ", str(raw or "")).strip(" ;,.-")
        raw_key = normalize_dependency_key(raw_value)
        if not raw_key or raw_key in {"none", "n a"} or raw_key in seen:
            continue
        # Preserve a complete canonical input exactly as supplied. Only split an
        # aggregate label when it is not itself an existing canonical input.
        parts = (
            [raw_value]
            if raw_key in baseline_keys
            else re.split(r"\s+and\s+", raw_value, flags=re.I)
        )
        for part in parts:
            value = re.sub(r"\s+", " ", part).strip(" ;,.-")
            key = normalize_dependency_key(value)
            if not key or key in {"none", "n a"} or key in seen:
                continue
            tokens = set(key.split())
            if len(tokens) > 1 and any(
                tokens <= set(k.split()) for k in baseline_keys if k
            ):
                continue
            seen.add(key)
            out.append(value)
    return out


def enforce_pending_proposal_language(proposal: dict) -> dict:
    """Keep approval clauses conditional and make model assumptions visibly unverified."""
    category = proposal.get("category")
    if category == "Ambiguous":
        proposal["requires_approval"] = False
        proposal["approval_status"] = "Not Required"
        proposal["change_order_clause"] = (
            "Clarification required: the client must decide this business rule before "
            "implementation. This item is not a scope-change approval request."
        )
        rationale = (
            re.sub(
                r"(?i)(?:\s*no default behavior is assumed; client decision is required before implementation\.?)+",
                " ",
                str(proposal.get("impact_rationale") or ""),
            )
            .strip()
            .rstrip(". ")
        )
        proposal["impact_rationale"] = (
            (rationale + ". " if rationale else "")
            + "No default behavior is assumed; client decision is required before implementation."
        )
        proposal["effort_delta_days"] = None
        proposal["timeline_delta_days"] = None
        proposal["estimate_status"] = "Not Estimated — Client Decision Required"
        proposal["estimate_disclaimer"] = (
            "No estimate is provided because the client has not decided the required behavior."
        )
        proposal["assumptions_and_risks"] = [
            entry
            for entry in (proposal.get("assumptions_and_risks") or [])
            if not re.search(
                r"(?i)default behavior|assum(?:e|es|ption).*default", str(entry)
            )
        ]
    else:
        if proposal.get("approval_status", "Pending Approval") == "Pending Approval":
            clause = str(proposal.get("change_order_clause") or "").strip()
            clause = re.sub(
                r"(?i)the scope is hereby amended to include",
                "the proposed change would add",
                clause,
            )
            clause = re.sub(
                r"(?i)the scope is amended to include",
                "the proposed change would add",
                clause,
            )
            clause = re.sub(
                r"(?i)this change adds",
                "subject to approval, this proposed change would add",
                clause,
            )
            if clause and not re.search(
                r"(?i)subject to approval|pending approval|if approved", clause
            ):
                clause = "Subject to approval, " + clause[0].lower() + clause[1:]
            proposal["change_order_clause"] = clause
        proposal["estimate_status"] = "Preliminary AI Estimate — Not a Commitment"
        proposal["estimate_disclaimer"] = (
            "Indicative planning estimate only; validate scope, assumptions, dependencies, and delivery capacity "
            "before making any commitment. A null estimate means insufficient information to estimate reliably."
        )

    assumptions = proposal.get("assumptions_and_risks") or []
    normalized = []
    for entry in assumptions:
        text_value = str(entry).strip()
        if not text_value:
            continue
        if re.match(r"(?i)^assumptions?\s*:", text_value):
            text_value = re.sub(
                r"(?i)^assumptions?\s*:",
                "Unverified planning assumption — confirm with client:",
                text_value,
                count=1,
            )
        elif not re.match(r"(?i)^(?:risk|unverified planning assumption)", text_value):
            text_value = (
                "Unverified planning assumption — confirm with client: " + text_value
            )
        if text_value not in normalized:
            normalized.append(text_value)
    proposal["assumptions_and_risks"] = normalized
    return proposal


def proposal_matches_item(proposal: dict, item: dict) -> bool:
    """Link a proposal to a requirement only through direct evidence containment.

    Semantic/title similarity is deliberately insufficient: an additive capability
    may relate to an existing requirement without replacing or downgrading it.
    """
    source_quote = re.sub(r"\s+", " ", str(proposal.get("source_quote") or "").strip())
    if not source_quote:
        return False
    item_quotes = [
        re.sub(r"\s+", " ", str(item.get(field) or "").strip())
        for field in (
            "quote",
            "resolution_quote",
            "initial_quote",
            "latest_update_quote",
        )
    ]
    return any(q and (q in source_quote or source_quote in q) for q in item_quotes)



def normalize_dependency_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()

