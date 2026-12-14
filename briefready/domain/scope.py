"""Deterministic scope matching, deduplication, and proposal guardrails."""
from __future__ import annotations

import re
from typing import Optional


_COMMERCIAL_TERM_RE = re.compile(
    r"\b(?:budget|price|pricing|fee|payment terms?|revision rounds?|rounds? of revisions?|revisions? policy|"
    r"warranty|maintenance|support period|service level agreement|liability|ownership terms?)\b",
    re.I,
)

_INTAKE_INVITATION_RE = re.compile(
    r"\b(?:let me know|tell me|please let us know)\s+(?:what|which)\s+you\s+need\b|"
    r"\bwhat do you need to (?:kick things off|get started|begin)\b",
    re.I,
)


def is_commercial_term(text: str) -> bool:
    """Identify business terms that need negotiation, not product requirements."""
    return bool(_COMMERCIAL_TERM_RE.search(str(text or "")))


def is_intake_invitation(text: str) -> bool:
    """Identify an open invitation for questions, which does not specify an input."""
    return bool(_INTAKE_INVITATION_RE.search(str(text or "")))


def filter_explicit_client_inputs(values: list[str], source_text: str) -> list[str]:
    """Keep checklist inputs only when the client named that input in the source."""
    normalized_source = normalize_dependency_key(source_text)
    result = []
    for value in values:
        candidate = normalize_dependency_key(value)
        if candidate and candidate in normalized_source and value not in result:
            result.append(value)
    return result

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
    if category == "Clarification":
        proposal["requires_approval"] = False
        proposal["approval_status"] = "Not Required"
        proposal["approved_at"] = None
        description = str(proposal.get("change_description") or "").strip()
        proposal["change_order_clause"] = (
            f"Clarification only: {description} This clarification does not add a new deliverable."
            if description
            else "Clarification only; no new deliverable is added."
        )
        proposal["effort_delta_days"] = None
        proposal["timeline_delta_days"] = None
        proposal["estimate_status"] = "Not Estimated — Clarification Only"
        proposal["estimate_disclaimer"] = (
            "No effort or schedule estimate is needed for a clarification that does not add scope."
        )
    elif category == "Ambiguous":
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



def is_client_dependency_statement(quote: str) -> bool:
    """Identify client-provided inputs/conditions, not product capabilities."""
    text = str(quote or "").casefold()
    input_terms = (
        "credentials",
        "api key",
        "organizer list",
        "account list",
        "branding",
        "logo",
        "campus details",
        "email domain",
        "will provide",
        "will send",
        "will supply",
        "provide access",
    )
    action_terms = (
        "provide",
        "provided",
        "providing",
        "send",
        "supply",
        "after reviewing",
        "after review",
    )
    return any(term in text for term in input_terms) and any(
        term in text for term in action_terms
    )


def extract_client_dependency_records(reply_text: str, reply_label: str) -> list[dict]:
    """One record per input the client says they will provide; quotes are verbatim, no invented dates."""
    records: list[dict] = []
    seen = set()
    terms = (
        "api key",
        "credentials",
        "organizer list",
        "account list",
        "branding",
        "logo",
        "campus details",
        "email domain",
    )
    filler = {
        "the",
        "a",
        "an",
        "our",
        "your",
        "their",
        "and",
        "or",
        "of",
        "we",
        "will",
        "also",
        "then",
        "provide",
        "provides",
        "send",
        "over",
        "to",
        "by",
        "supply",
        "with",
        "plus",
        "both",
    }
    for sentence in re.split(r"(?<=[.!?])\s+", reply_text.strip()):
        q = sentence.strip()
        if not q or not is_client_dependency_statement(q):
            continue
        for term in terms:
            m = re.search(
                rf"((?:[A-Za-z]+\s+){{0,2}}?)\b{re.escape(term)}\b", q, flags=re.I
            )
            if not m:
                continue
            prefix = [w for w in m.group(1).split() if w.lower() not in filler]
            phrase = " ".join([*prefix, term]).strip()
            if term == "api key":
                title = " ".join([*prefix, "API key"]).strip()
            else:
                title = phrase[:1].upper() + phrase[1:]
            key = normalize_dependency_key(title)
            if key in seen:
                continue
            seen.add(key)
            related_to = (
                "Basic Analytics Tracking"
                if re.search(r"\b(?:analytics|posthog|tracking)\b", q, re.I)
                else ""
            )
            records.append(
                {
                    "title": title,
                    "description": f"Client has stated they will provide: {phrase}.",
                    "condition": "As stated by the client; confirm the delivery date.",
                    "related_to": related_to,
                    "status": "Conditional — Awaiting Client Input",
                    "source_quote": q,
                    "source_reply": reply_label,
                    "requires_scope_approval": False,
                }
            )
    return records



def reply_quote_relevant_to_item(title: str, quote: str) -> bool:
    """Reject a verified quote when it is not about the requirement being updated."""
    t = normalize_dependency_key(title)
    q = normalize_dependency_key(quote)
    aliases = {
        "backend data optimization": {
            "backend", "data", "api", "endpoint", "dashboard feed",
            "redundant calls", "websocket", "polling", "real time sync", "load",
        },
        "backend optimization": {
            "backend", "api", "endpoint", "dashboard feed",
            "redundant calls", "websocket", "polling", "real time sync", "load",
        },
        "basic analytics tracking": {
            "analytics", "posthog", "tracking", "track", "event",
            "user login", "dashboard filter", "data sync", "export clicked",
        },
        "dashboard ui revamp": {
            "dashboard", "ui", "design", "aesthetic", "typography",
            "responsive", "performance", "mobile",
        },
        "dashboard ux revamp": {
            "dashboard", "ux", "ui", "design", "aesthetic", "typography",
            "responsive", "performance", "mobile", "modern", "intuitive",
        },
        "administrator management": {
            "administrator",
            "administration",
            "admin",
            "dashboard",
            "organizer",
        },
        "centralized database": {
            "database",
            "data store",
            "centralized database",
            "shared database",
        },
        "student authentication": {
            "student",
            "authentication",
            "login",
            "register",
            "email domain",
        },
        "organizer event management": {
            "organizer",
            "event",
            "create",
            "publish",
            "cancel",
        },
        "organizer participant tracking": {
            "organizer",
            "participant",
            "attendee",
            "registration",
            "list",
            "count",
        },
        "event registration": {"event", "registration", "register", "capacity"},
        "manage own registrations": {"student", "registration", "cancel", "transfer"},
    }
    if "backend" in t and "optimization" in t:
        return any(
            term in q
            for term in (
                "backend", "api", "endpoint", "dashboard feed", "redundant calls",
                "websocket", "polling", "real time sync", "load",
            )
        )
    if "dashboard" in t and ({"ux", "ui", "revamp"} & set(t.split())):
        return any(
            term in q
            for term in (
                "dashboard", "ux", "ui", "design", "aesthetic", "typography",
                "responsive", "performance", "mobile", "modern", "intuitive",
            )
        )
    required = aliases.get(t)
    if required is not None:
        return any(term in q for term in required)
    title_tokens = {w for w in t.split() if len(w) > 3}
    quote_tokens = set(q.split())
    if not title_tokens:
        return False
    return bool(title_tokens & quote_tokens)

