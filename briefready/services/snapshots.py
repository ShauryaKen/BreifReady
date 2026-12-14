"""Snapshot serialization and backward-compatible workspace restoration."""
from dataclasses import dataclass
from typing import Any, Callable
import json
import re


@dataclass(frozen=True)
class SnapshotDependencies:
    apply_deterministic_guardrails: Callable[..., Any]
    build_markdown_brief_from_data: Callable[..., Any]
    derive_legacy_baseline: Callable[..., Any]
    ensure_original_baseline_deadline: Callable[..., Any]
    now_ts: Callable[..., Any]
    rebuild_approved_scope_state: Callable[..., Any]
    source_for_item: Callable[..., Any]
    sync_generated_outputs: Callable[..., Any]
    validate_original_baseline: Callable[..., Any]
    verify_item_quote: Callable[..., Any]


def build_json_snapshot(state, timestamp):
    payload = {
        "schema_version": "3.0",
        "exported_at": timestamp(),
        "project_summary": state.project_summary,
        "original_request_record": state.original_request_record,
        "reply_records": state.reply_records,
        "brief_items": state.brief_items,
        "deliverables": state.deliverables,
        "client_inputs": state.client_inputs,
        "client_dependencies": state.get("client_dependencies", []),
        "followup_msg_input": state.followup_msg_input,
        "draft_brief_input": state.draft_brief_input,
        "sow_input": state.get("sow_input", ""),
        "sow_autogen": state.get("sow_autogen", ""),
        "next_id": state.next_id,
        "scope_impact_proposals": state.get("scope_impact_proposals", []),
        "scope_impact_summary": state.get("scope_impact_summary", ""),
        "original_baseline": state.get("original_baseline"),
        "approval_decisions": state.get("approval_decisions", []),
        "declined_items": state.get("declined_items", []),
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def load_json_snapshot(raw_json: str, state, deps):
    data = json.loads(raw_json)
    if not isinstance(data, dict) or "brief_items" not in data:
        raise ValueError("Invalid BriefReady JSON snapshot: missing 'brief_items'.")

    original_record = data.get("original_request_record")
    if original_record is not None:
        if not isinstance(original_record, dict) or not isinstance(
            original_record.get("content"), str
        ):
            raise ValueError(
                "Invalid BriefReady JSON snapshot: original request record must include string content."
            )
        original_id = original_record.get("id")
        if original_id is not None and original_id != "original":
            raise ValueError(
                "Invalid BriefReady JSON snapshot: original request source ID must be 'original'."
            )

    raw_replies = data.get("reply_records", [])
    if not isinstance(raw_replies, list):
        raise ValueError(
            "Invalid BriefReady JSON snapshot: 'reply_records' must be a list."
        )
    reply_records = []
    seen_source_ids = (
        {"original"} if original_record and original_record.get("id") else set()
    )
    for index, record in enumerate(raw_replies):
        if not isinstance(record, dict) or not isinstance(record.get("content"), str):
            raise ValueError(
                f"Invalid BriefReady JSON snapshot: reply record {index + 1} must include string content."
            )
        source_id = record.get("id")
        if source_id is not None:
            if not isinstance(source_id, str) or not re.fullmatch(
                r"reply_[1-9]\d*",
                source_id,
            ):
                raise ValueError(
                    f"Invalid BriefReady JSON snapshot: reply record {index + 1} has an invalid source ID."
                )
            if source_id in seen_source_ids:
                raise ValueError(
                    f"Invalid BriefReady JSON snapshot: duplicate source ID '{source_id}'."
                )
            seen_source_ids.add(source_id)
        reply_records.append(record)

    deps.validate_original_baseline(
        original_record, reply_records, data.get("original_baseline")
    )

    raw_items = data["brief_items"]
    if not isinstance(raw_items, list):
        raise ValueError(
            "Invalid BriefReady JSON snapshot: 'brief_items' must be a list."
        )

    items = []
    seen_item_ids = set()
    valid_statuses = {"Confirmed", "Pending", "Unclear", "Missing"}
    valid_access_stages = {
        "not_applicable",
        "platform_selected",
        "invitation_sent",
        "invitation_received",
        "access_verified",
    }
    for index, raw_item in enumerate(raw_items):
        if not isinstance(raw_item, dict):
            raise ValueError(
                f"Invalid BriefReady JSON snapshot: brief item {index + 1} must be an object."
            )
        item = dict(raw_item)
        item_id = item.get("id")
        if (
            isinstance(item_id, bool)
            or not isinstance(item_id, int)
            or item_id < 1
            or item_id in seen_item_ids
        ):
            raise ValueError(
                f"Invalid BriefReady JSON snapshot: brief item {index + 1} has an invalid or duplicate ID."
            )
        seen_item_ids.add(item_id)

        if (
            not isinstance(item.get("status"), str)
            or item["status"] not in valid_statuses
        ):
            raise ValueError(
                f"Invalid BriefReady JSON snapshot: brief item {item_id} has an invalid status."
            )
        for field in ("title", "quote", "reason"):
            if not isinstance(item.get(field), str):
                raise ValueError(
                    f"Invalid BriefReady JSON snapshot: brief item {item_id} must have string '{field}'."
                )
        if "initial_quote" not in item:
            item["initial_quote"] = item["quote"]
        if not isinstance(item["initial_quote"], str):
            raise ValueError(
                f"Invalid BriefReady JSON snapshot: brief item {item_id} must have string 'initial_quote'."
            )
        if not isinstance(item.get("history"), list) or not all(
            isinstance(entry, str) for entry in item["history"]
        ):
            raise ValueError(
                f"Invalid BriefReady JSON snapshot: brief item {item_id} must have a string history list."
            )

        item.setdefault("access_stage", "not_applicable")
        if (
            not isinstance(item["access_stage"], str)
            or item["access_stage"] not in valid_access_stages
        ):
            raise ValueError(
                f"Invalid BriefReady JSON snapshot: brief item {item_id} has an invalid access stage."
            )
        item.setdefault("question", None)
        item.setdefault("resolution", "")
        item.setdefault("resolution_source", "")
        item.setdefault("resolution_quote", "")
        if (
            "question" in item
            and item["question"] is not None
            and not isinstance(
                item["question"],
                str,
            )
        ):
            raise ValueError(
                f"Invalid BriefReady JSON snapshot: brief item {item_id} has an invalid question."
            )
        if "is_future_possibility" not in item:
            item["is_future_possibility"] = False
        item.setdefault(
            "scope_classification",
            "Future / Conditional"
            if item["is_future_possibility"]
            else "Current Scope",
        )
        item.setdefault("acceptance_criteria", None)
        item.setdefault("client_dependency", None)
        item.setdefault("priority", None)
        item.setdefault("target_date", None)
        item.setdefault("has_pending_dependency", False)
        if item["is_future_possibility"]:
            item["status"] = "Future"
        if not isinstance(item["is_future_possibility"], bool):
            raise ValueError(
                f"Invalid BriefReady JSON snapshot: brief item {item_id} has an invalid future-scope flag."
            )

        quote_verified, canonical_quote = deps.verify_item_quote(
            item,
            original_record,
            reply_records,
        )
        item["quote"] = canonical_quote
        item["quote_verified"] = quote_verified
        initial_quote_verified, canonical_initial_quote = deps.verify_item_quote(
            item,
            original_record,
            reply_records,
            quote_field="initial_quote",
            source_field="initial_quote_source_id",
        )
        item["initial_quote"] = canonical_initial_quote
        item["initial_quote_verified"] = initial_quote_verified

        source_text = deps.source_for_item(item, original_record, reply_records) or ""
        item = deps.apply_deterministic_guardrails(item, source_text)
        items.append(item)

    project_summary = data.get("project_summary", "")
    followup_msg_input = data.get("followup_msg_input", "")
    if not isinstance(project_summary, str) or not isinstance(
        followup_msg_input,
        str,
    ):
        raise ValueError(
            "Invalid BriefReady JSON snapshot: project summary and follow-up must be strings."
        )

    deliverables = data.get("deliverables", [])
    client_inputs = data.get("client_inputs", [])
    if not isinstance(deliverables, list) or not all(
        isinstance(entry, str) for entry in deliverables
    ):
        raise ValueError(
            "Invalid BriefReady JSON snapshot: 'deliverables' must be a string list."
        )
    if not isinstance(client_inputs, list) or not all(
        isinstance(entry, str) for entry in client_inputs
    ):
        raise ValueError(
            "Invalid BriefReady JSON snapshot: 'client_inputs' must be a string list."
        )

    raw_next_id = data.get("next_id", 1)
    if (
        isinstance(raw_next_id, bool)
        or not isinstance(raw_next_id, int)
        or raw_next_id < 1
    ):
        raise ValueError(
            "Invalid BriefReady JSON snapshot: 'next_id' must be a positive integer."
        )
    next_id = max(raw_next_id, max(seen_item_ids, default=0) + 1)

    client_dependencies = data.get("client_dependencies", [])
    if not isinstance(client_dependencies, list) or not all(
        isinstance(x, dict) for x in client_dependencies
    ):
        raise ValueError(
            "Invalid BriefReady JSON snapshot: 'client_dependencies' must be a list of dependency records."
        )
    draft_brief_input = deps.build_markdown_brief_from_data(
        project_summary,
        items,
        deliverables,
        client_inputs,
        client_dependencies,
    )
    snapshot_text = json.dumps(
        {
            "schema_version": "3.0",
            "exported_at": deps.now_ts(),
            "project_summary": project_summary,
            "original_request_record": original_record,
            "reply_records": reply_records,
            "brief_items": items,
            "deliverables": deliverables,
            "client_inputs": client_inputs,
            "client_dependencies": client_dependencies,
            "followup_msg_input": followup_msg_input,
            "draft_brief_input": draft_brief_input,
            "next_id": next_id,
            "scope_impact_proposals": data.get("scope_impact_proposals", []),
            "scope_impact_summary": data.get("scope_impact_summary", ""),
            "original_baseline": deps.ensure_original_baseline_deadline(
                data.get("original_baseline") or deps.derive_legacy_baseline(data),
                original_record,
            ),
            "approval_decisions": data.get("approval_decisions", []),
        },
        indent=2,
        ensure_ascii=False,
    )

    state.original_request_record = original_record
    state.reply_records = reply_records
    state.project_summary = project_summary
    state.brief_items = items
    state.deliverables = deliverables
    state.client_inputs = client_inputs
    state.client_dependencies = client_dependencies
    state.followup_msg_input = followup_msg_input
    state.followup_autogen = (
        followup_msg_input
        if followup_msg_input.startswith("Hi,\n\nThanks for the details.")
        else ""
    )
    state.draft_brief_input = draft_brief_input
    state.sow_input = data.get("sow_input", "")
    # Legacy snapshots predate the auto/manual SOW marker. Treat their saved SOW
    # as the last generated version so the first rebuild refreshes stale output.
    state.sow_autogen = data.get("sow_autogen", state.sow_input)
    state.next_id = next_id
    state.scope_impact_proposals = data.get("scope_impact_proposals", [])
    state.scope_impact_summary = data.get("scope_impact_summary", "")
    imported_baseline = data.get("original_baseline")
    if imported_baseline is None:
        # Legacy snapshots can only be migrated when their original source is distinct from replies.
        deps.validate_original_baseline(original_record, reply_records)
        imported_baseline = deps.derive_legacy_baseline(data)
        imported_baseline["migration_note"] = (
            "Derived from legacy snapshot; verify against the original client request."
        )
    imported_baseline = deps.ensure_original_baseline_deadline(
        imported_baseline, original_record
    )
    state.original_baseline = imported_baseline
    state.approval_decisions = data.get("approval_decisions", [])
    state.declined_items = [
        {k: str(d.get(k, "")) for k in ("title", "quote", "source", "timestamp")}
        for d in (data.get("declined_items") or [])
        if isinstance(d, dict)
    ]
    state.json_snapshot_text = snapshot_text
    deps.rebuild_approved_scope_state()
    deps.sync_generated_outputs()
    state.last_error_tb = ""

