"""Evidence text normalization and placeholder handling."""
from __future__ import annotations

import re

from briefready_core import (
    classify_access_stage as _core_classify_access_stage,
    has_pending_blocker,
    is_rejected_or_negated as _core_is_rejected,
)

_EVIDENCE_CHAR_MAP = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
    }
)


def normalize_evidence(text: str) -> tuple[str, list[tuple[int, int]]]:
    normalized_chars = []
    source_spans = []
    pending_space_start = None

    for index, char in enumerate(text.translate(_EVIDENCE_CHAR_MAP)):
        if char.isspace():
            if normalized_chars and pending_space_start is None:
                pending_space_start = index
            continue

        if pending_space_start is not None:
            normalized_chars.append(" ")
            source_spans.append((pending_space_start, index))
            pending_space_start = None

        normalized_chars.append(char)
        source_spans.append((index, index + 1))

    return "".join(normalized_chars), source_spans


def is_placeholder_evidence(text: str) -> bool:
    normalized_text, _ = normalize_evidence(text)
    placeholder = normalized_text.casefold().strip(" \t\r\n\"'.,:;!?()[]{}")
    return placeholder in {
        "",
        "n/a",
        "none",
        "no evidence",
        "no quote",
        "not mentioned in request",
        "not mentioned in latest reply",
    }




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


def verify_verbatim_quote(quote: str, source_text: str) -> tuple[bool, str]:
    """
    Verify a quote against the source and return its canonical source wording.

    Spreadsheet evidence is rendered as one evidence line per row, with cells
    separated by `` | ``. Models sometimes quote two or more cells as
    ``cell A | cell B``. Verify those parts against the SAME evidence line,
    rather than searching for the joined string (which cannot match because
    the source line also contains cell coordinates and labels).
    """
    q = quote if isinstance(quote, str) else ""
    source = source_text if isinstance(source_text, str) else ""
    normalized_quote, _ = normalize_evidence(q)
    if is_placeholder_evidence(normalized_quote):
        return False, ""

    # Multi-cell quote: every component must occur in the same source row.
    if "|" in q:
        parts = [part.strip() for part in q.split("|") if part.strip()]
        if len(parts) >= 2:
            for source_line in source.splitlines():
                canonical_parts = []
                all_found = True
                for part in parts:
                    part_norm, _ = normalize_evidence(part)
                    line_norm, line_spans = normalize_evidence(source_line)
                    match = re.search(
                        re.escape(part_norm), line_norm, flags=re.IGNORECASE
                    )
                    if match is None:
                        all_found = False
                        break
                    start = line_spans[match.start()][0]
                    end = line_spans[match.end() - 1][1]
                    canonical_parts.append(source_line[start:end])
                if all_found:
                    return True, " | ".join(canonical_parts)
            return False, q.strip()

    normalized_source, source_spans = normalize_evidence(source)
    match = re.search(
        re.escape(normalized_quote),
        normalized_source,
        flags=re.IGNORECASE,
    )
    if match is None:
        return False, q.strip()

    start = source_spans[match.start()][0]
    end = source_spans[match.end() - 1][1]
    return True, source[start:end]


def find_evidence_location(quote: str, source_text: str) -> str:
    """Find the source marker for a verified quote, including multi-cell Excel quotes."""
    verified, canonical_quote = verify_verbatim_quote(quote, source_text)
    if not verified or not canonical_quote:
        return ""

    marker_pattern = re.compile(
        r"\[(?:Evidence location|Transcript timestamp|Uploaded source|Source): ([^\]]+)\]",
        flags=re.IGNORECASE,
    )

    # Multi-cell spreadsheet quote: all components must be present on one row.
    if "|" in canonical_quote:
        parts = [part.strip() for part in canonical_quote.split("|") if part.strip()]
        for line in source_text.splitlines():
            line_norm, _ = normalize_evidence(line)
            if all(
                re.search(
                    re.escape(normalize_evidence(part)[0]),
                    line_norm,
                    flags=re.IGNORECASE,
                )
                for part in parts
            ):
                marker = marker_pattern.search(line)
                if marker:
                    return marker.group(1).strip()
        return ""

    normalized_source, source_spans = normalize_evidence(source_text)
    normalized_quote, _ = normalize_evidence(canonical_quote)
    match = re.search(
        re.escape(normalized_quote), normalized_source, flags=re.IGNORECASE
    )
    if match is None:
        return ""
    source_offset = source_spans[match.start()][0]
    prefix = source_text[:source_offset]
    markers = list(marker_pattern.finditer(prefix))
    return markers[-1].group(1).strip() if markers else ""


def verify_item_quote(
    item: dict,
    original_request_record: dict | None,
    reply_records: list[dict],
    quote_field: str = "quote",
    source_field: str = "quote_source_id",
) -> tuple[bool, str]:
    source_text = source_for_item(
        item,
        original_request_record,
        reply_records,
        source_field,
    )
    quote = item.get(quote_field)
    raw_quote = quote.strip() if isinstance(quote, str) else ""
    if source_text is None:
        return False, "" if is_placeholder_evidence(raw_quote) else raw_quote
    return verify_verbatim_quote(raw_quote, source_text)


def source_for_item(
    item: dict,
    original_request_record: dict | None,
    reply_records: list[dict],
    source_field: str = "quote_source_id",
) -> str | None:
    source_id = item.get(source_field)
    if not isinstance(source_id, str):
        return None

    if source_id == "original":
        if (
            original_request_record
            and original_request_record.get("id") == "original"
            and isinstance(original_request_record.get("content"), str)
        ):
            return original_request_record["content"]
        return None

    if not re.fullmatch(r"reply_[1-9]\d*", source_id):
        return None

    matches = [
        record
        for record in reply_records
        if record.get("id") == source_id and isinstance(record.get("content"), str)
    ]
    return matches[0]["content"] if len(matches) == 1 else None


def classify_access_stage(text: str, title: str = "") -> AccessStageType:
    return _core_classify_access_stage(text, title)


def is_rejected_or_negated(text: str) -> bool:
    return _core_is_rejected(text or "")


def is_conditional_or_future(text: str) -> bool:
    low = text.lower()
    return any(re.search(p, low) for p in CONDITIONAL_DEFERRED_PATTERNS)


def apply_deterministic_guardrails(it_dict: dict, source_text: str) -> dict:
    """
    Deterministic Python enforcement layer for:
    1. Verbatim quote verification & exact substring snapping
    2. Access stage verification (invitation_sent != access_verified)
    3. Pending blocker detection
    4. Conditional/future isolation
    """
    it_dict.setdefault("history", [])
    raw_value = it_dict.get("quote", "")
    raw_quote = raw_value.strip() if isinstance(raw_value, str) else ""
    verified, canonical_quote = verify_verbatim_quote(raw_quote, source_text)
    it_dict["quote"] = canonical_quote
    it_dict["quote_verified"] = verified
    it_dict["quote_location"] = (
        find_evidence_location(canonical_quote, source_text) if verified else ""
    )

    if not verified:
        it_dict["history"].append(
            f"[Auto-Audit] Warning: Quote could not be verified verbatim in source text: '{raw_quote}'"
        )
        if it_dict["status"] == "Confirmed":
            it_dict["status"] = "Unclear"
            it_dict["reason"] = (
                f"{it_dict['reason']} [Auto-Audit: Downgraded from Confirmed because evidence quote was not verbatim in message.]"
            )

    if it_dict["status"] == "Confirmed" and is_placeholder_evidence(canonical_quote):
        it_dict["status"] = "Missing"
        it_dict["reason"] = (
            f"{it_dict['reason']} [Auto-Audit: Downgraded from Confirmed because no supporting quote exists.]"
        )
        it_dict["history"].append(
            "[Auto-Audit] Confirmed → Missing: a Confirmed item needs a real quote from the client."
        )

    if it_dict.get("is_future_possibility") or is_conditional_or_future(
        canonical_quote
    ):
        it_dict["is_future_possibility"] = True
        it_dict["scope_classification"] = "Future / Conditional"
        it_dict["status"] = "Future"
        it_dict["question"] = None
        # Future ideas are tracked separately, not as active blockers.
        it_dict["history"].append(
            "[Auto-Audit] Classified as Future / Conditional scope; excluded from active blockers."
        )
        return it_dict

    it_dict["scope_classification"] = "Current Scope"

    # Never trust a model-supplied lifecycle stage by itself. A stage such as
    # invitation_sent must be supported by wording in the verified evidence.
    effective_stage = (
        classify_access_stage(canonical_quote, it_dict.get("title", ""))
        if verified
        else "not_applicable"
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

    if it_dict["status"] == "Confirmed" and has_pending_blocker(canonical_quote):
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

    if it_dict["status"] in ("Pending", "Unclear", "Missing") and not it_dict.get(
        "question"
    ):
        it_dict["question"] = (
            f"Could you clarify or confirm '{it_dict.get('title', 'this item')}'?"
        )

    return it_dict

