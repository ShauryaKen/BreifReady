"""Evidence-based project brief completeness assessment."""
import re

def assess_project_brief_completeness(
    original_record: dict | None, reply_records: list[dict]
) -> list[dict]:
    """Audit six planning areas using category-specific evidence, not keyword hits.

    The audit reads only client-authored request/reply text. It deliberately does
    not inspect requirement statuses, approvals, estimates, or generated SOW data.
    """
    sources = []
    if isinstance(original_record, dict) and isinstance(
        original_record.get("content"), str
    ):
        sources.append(
            (
                original_record.get("label", "Original Client Request"),
                original_record["content"],
            )
        )
    for record in reply_records or []:
        if isinstance(record, dict) and isinstance(record.get("content"), str):
            sources.append((record.get("label", "Client Reply"), record["content"]))

    # Keep source lines intact so the displayed evidence is verbatim. Ignore
    # headings: a heading such as "Project Brief" is never evidence by itself.
    rows = []
    for label, content in sources:
        for raw_line in content.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            cleaned = re.sub(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)", "", line).strip()
            cleaned = cleaned.strip("#*_ `")
            if not cleaned or cleaned.startswith("[") or cleaned.endswith(":"):
                continue
            if re.match(
                r"^(?:project brief|background|functional requirements|technical requirements|client-provided information|additional information|explicit exclusions|client reply)\b",
                cleaned,
                re.I,
            ):
                continue
            rows.append((label, cleaned, content))

    def first_match(patterns, *, source_filter=None, exclude_patterns=()):
        # Prefer the latest client-authored evidence for each category, while
        # retaining earlier evidence when newer messages do not address it.
        for label, line, full_text in reversed(rows):
            if source_filter and not source_filter(label, full_text):
                continue
            if any(re.search(p, line, re.I) for p in patterns) and not any(
                re.search(p, line, re.I) for p in exclude_patterns
            ):
                return label, line
        return None

    def result(name, status, evidence_hit, detail):
        return {
            "name": name,
            "status": status,
            "source": evidence_hit[0] if evidence_hit else "",
            "evidence": evidence_hit[1] if evidence_hit else "",
            "detail": detail,
        }

    results = []

    # Deliverables: require concrete output/function statements, not a project
    # title or generic mention of a platform. The brief's numbered requirements
    # and explicit requested additions are sufficient evidence.
    deliverable = first_match(
        [
            r"\b(?:must|should|will|would like to|request(?:ed)?)\b.*\b(?:register|log in|view|upload|download|create|submit|review|provide|track|generate|mark|export|support|store|access|manage|implement)\b",
            r"\b(?:add|introduce|include|develop|build|deliver)\b.*\b(?:feature|module|system|platform|tracking|notifications?|export|attendance|submission)\b",
            r"\b(?:key )?deliverables?\s*:\s*\S",
            r"\b(?:mockups?|prototypes?|design tokens|wireframes?|figma file|svg icons?|loom walkthrough|handover package)\b",
        ]
    )
    results.append(
        result(
            "Deliverables",
            "Specified" if deliverable else "Missing",
            deliverable,
            "Concrete platform capabilities and outputs are identified in the request/replies."
            if deliverable
            else "List the concrete outputs, features, formats, and handover expectations.",
        )
    )

    # Content: distinguish actual content requirements from a generic background
    # sentence. Promised source materials are evidence of an input, not proof that
    # a complete content inventory, structure, and migration plan exists.
    content_terms = (
        r"(?:lecture notes|PDF study materials|existing course materials|course content|learning materials|"
        r"microcopy|(?:product|pricing|tier|service) descriptions?|trust[- ]badge text|"
        r"website copy|interface copy|marketing copy|content inventory|content migration|"
        r"images?|photography|illustrations?|written content|copywriting)"
    )
    content_dependency = first_match(
        [
            rf"\b(?:will|shall|can)\b.*\b(?:supply|provide|share|send|deliver|upload)\b.*\b{content_terms}\b",
            rf"\b(?:supply|provide|share|send|deliver|upload)\b.*\b{content_terms}\b.*\b(?:by|from|via|in a)\b",
            rf"\b{content_terms}\b.*\b(?:will be provided|to be supplied|provided by the client)\b",
        ]
    )
    content_hit = first_match([rf"\b{content_terms}\b"])
    if content_dependency:
        results.append(
            result(
                "Content",
                "Client dependency",
                content_dependency,
                "The client has committed to supplying content/materials, but the required inventory and actual delivery are not established.",
            )
        )
    elif content_hit:
        results.append(
            result(
                "Content",
                "Partially specified",
                content_hit,
                "Some content types/materials are identified, but the content inventory, structure, volume, formats, and migration responsibilities are not fully defined. Client-provided materials are still inputs, not evidence that they have been delivered.",
            )
        )
    else:
        results.append(
            result(
                "Content",
                "Missing",
                None,
                "Identify required content types, structure, volume, formats, migration needs, and who creates or supplies each item.",
            )
        )

    # Brand: a promise to provide assets must be classified as a dependency,
    # never as supplied brand specifications.
    brand_dependency = first_match(
        [
            r"\b(?:will|shall) provide\b.*\b(?:branding|brand guidelines|logos?|visual identity|style guide)\b",
            r"\b(?:branding|brand guidelines|logos?|visual identity|style guide)\b.*\b(?:will be provided|to be provided|provided by the institute|provided by the client)\b",
            r"\b(?:institutional branding and logos|brand assets)\b",
        ]
    )
    brand_detail = first_match(
        [
            r"\b(?:brand guidelines|colour palette|color palette|typography|font family|design system|visual identity standards)\b",
        ]
    )
    if brand_dependency:
        results.append(
            result(
                "Brand",
                "Client dependency",
                brand_dependency,
                "The client says branding assets will be provided; they are not present as supplied assets or detailed brand specifications. Request the logo files and current brand guidelines.",
            )
        )
    elif brand_detail:
        results.append(
            result(
                "Brand",
                "Partially specified",
                brand_detail,
                "Some brand specifications are described, but verify that approved logo files, colours, typography, and usage rules are available.",
            )
        )
    else:
        results.append(
            result(
                "Brand",
                "Missing",
                None,
                "Provide brand guidelines, logos, colours, typography, and approved visual assets.",
            )
        )

    # Budget: only monetary values/limits or explicit budget statements count.
    budget_hit = first_match(
        [
            r"\b(?:budget|budget range|spend limit|maximum spend|approved amount|price ceiling|project funding)\b",
            r"\b(?:INR|USD|EUR|GBP|₹|\$)\s?\d",
        ]
    )
    results.append(
        result(
            "Budget",
            "Specified" if budget_hit else "Missing",
            budget_hit,
            "A budget or financial constraint is stated; confirm whether it is approved and what it covers."
            if budget_hit
            else "Confirm an approved budget or realistic budget range, currency, and any financial constraints.",
        )
    )

    # Definition of Done: feature requests and launch dates are not project-wide
    # acceptance criteria. Require measurable tests/outcomes and sign-off language.
    dod_hit = first_match(
        [
            r"\b(?:acceptance criteria|acceptance tests|definition of done|success criteria|completion criteria|sign[- ]off conditions|sign[- ]off happens|go[- ]live criteria|measurable completion|completion requires)\b",
            r"\b(?:must achieve|at least|no more than|within \d+|less than \d+|uptime of \d+|response time of \d+|\d{2,4}\s?px|WCAG\s+AA)\b",
        ]
    )
    results.append(
        result(
            "Definition of Done",
            "Specified" if dod_hit else "Missing",
            dod_hit,
            "The brief contains explicit completion/acceptance conditions; verify who validates and signs off."
            if dod_hit
            else "Define measurable acceptance criteria, validation responsibilities, testing expectations, and sign-off conditions. A target launch date or individual feature description alone is not a Definition of Done.",
        )
    )

    # Ownership: named teams/roles and their operational actions show partial
    # role context. A project owner, decision authority, approver, and RACI-style
    # responsibility assignment are needed for a complete ownership definition.
    ownership_hit = first_match(
        [
            r"\brole[- ]based access\b",
        ]
    ) or first_match(
        [
            r"\b(?:faculty members|administrators?|academic department|IT department|administration team)\b.*\b(?:manage|review|provide|approve|decide|supply|generate|upload)\b",
        ]
    )
    ownership_complete = first_match(
        [
            r"\b(?:project owner|product owner|project manager|decision[- ]maker|approval authority|responsible person|project lead|primary contact|sign[- ]off owner)\b",
        ]
    )
    if ownership_complete:
        results.append(
            result(
                "Ownership",
                "Partially specified",
                ownership_complete,
                "A responsible role/contact is named, but verify named individuals, decision boundaries, and who owns delivery, validation, and final approval.",
            )
        )
    elif ownership_hit:
        results.append(
            result(
                "Ownership",
                "Partially specified",
                ownership_hit,
                "Operational stakeholder roles are mentioned, but project ownership, decision-making authority, named contacts, and approval responsibilities are not assigned.",
            )
        )
    else:
        results.append(
            result(
                "Ownership",
                "Missing",
                None,
                "Name the project owner, decision-makers, approvers, and day-to-day contacts; assign responsibility for delivery, content, testing, and sign-off.",
            )
        )

    return results


_COMPLETENESS_QUESTIONS = {
    "Deliverables": "Could you confirm the complete list of deliverables, required formats, and handover expectations?",
    "Content": "What content needs to be included, in what formats and volume, and who will supply it?",
    "Brand": "Could you share the approved brand guidelines, logos, colours, and typography?",
    "Budget": "What approved budget range and currency should we plan around, and what should it cover?",
    "Definition of Done": "What measurable acceptance criteria, tests, and sign-off conditions will define completion?",
    "Ownership": "Who is the project owner, decision-maker, and final approver?",
}


def completeness_followup_items(records: list[dict]) -> list[dict]:
    """Convert incomplete brief-audit rows into selectable client questions."""
    items = []
    for row in records or []:
        audit_status = row.get("status")
        if audit_status == "Specified":
            continue

        name = str(row.get("name") or "Brief detail")
        if audit_status == "Client dependency":
            status = "Pending"
            if name == "Brand":
                question = "When can you share the brand assets and guidelines?"
            elif name == "Content":
                question = "When can you share the content materials and confirm the inventory?"
            else:
                question = f"When can you provide the client input needed for {name.lower()}?"
        elif audit_status == "Missing":
            status = "Missing"
            question = _COMPLETENESS_QUESTIONS.get(
                name, f"Could you provide the missing details for {name.lower()}?"
            )
        elif audit_status == "Partially specified":
            status = "Unclear"
            question = _COMPLETENESS_QUESTIONS.get(
                name, f"Could you clarify the remaining details for {name.lower()}?"
            )
        else:
            continue

        slug = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")
        items.append(
            {
                "id": f"brief_completeness_{slug}",
                "title": name,
                "status": status,
                "access_stage": "not_applicable",
                "priority": None,
                "quote": row.get("evidence") or "Not mentioned in request",
                "reason": row.get("detail", ""),
                "question": question,
                "is_future_possibility": False,
                "has_pending_dependency": audit_status == "Client dependency",
                "is_brief_completeness_item": True,
                "completeness_status": audit_status,
                "source": row.get("source", ""),
                "requires_scope_approval": False,
            }
        )
    return items

