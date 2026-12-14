"""Streamlit components for requirement cards and brief completeness."""
import html
import streamlit as st
from briefready_core import md_escape
from briefready.services.completeness import assess_project_brief_completeness

def render_scope_card(
    it: dict, sec_class: str, badge_class: str, icon: str, key_suffix: str = "", render_manual_controls_fn=None
):
    safe_title = html.escape(str(it.get("title", "")), quote=True)
    safe_quote = html.escape(str(it.get("quote", "")), quote=True)
    safe_reason = html.escape(str(it.get("reason", "")), quote=True)

    location_block = ""
    if it.get("quote_location"):
        safe_location = html.escape(str(it["quote_location"]), quote=True)
        location_block = f'<div class="meta-line"><strong>Evidence location:</strong> {safe_location}</div>'

    initial_q_block = ""
    if it.get("initial_quote") and it["initial_quote"] != it["quote"]:
        safe_init_q = html.escape(str(it["initial_quote"]), quote=True)
        initial_q_block = f'<div class="meta-line"><strong>Initial Request Quote:</strong> "{safe_init_q}"</div>'

    res_quote_block = ""
    if it.get("resolution_quote") and it["resolution_quote"] != it["quote"]:
        safe_src = html.escape(
            str(it.get("resolution_source") or "Client Reply"), quote=True
        )
        safe_res_q = html.escape(str(it["resolution_quote"]), quote=True)
        res_quote_block = (
            f'<div class="reply-quote">'
            f'<strong>Clarifying Quote ({safe_src}):</strong> "{safe_res_q}"'
            f"</div>"
        )

    res_block = ""
    if it.get("resolution"):
        safe_res = html.escape(str(it["resolution"]), quote=True)
        res_block = (
            f'<div class="meta-line"><strong>Latest Update:</strong> {safe_res}</div>'
        )

    q_block = ""
    if (
        it.get("question")
        and it["status"] != "Confirmed"
        and not it.get("is_future_possibility")
    ):
        safe_q = html.escape(str(it["question"]), quote=True)
        q_block = (
            f'<div class="meta-line"><strong>Question to Ask:</strong> {safe_q}</div>'
        )

    card_html = (
        f'<div class="{sec_class}">'
        f'<span class="{badge_class}"><span class="material-symbols-rounded">{html.escape(str(icon))}</span> {safe_title}</span>'
        f'<div class="quote-text">"{safe_quote}" — {safe_reason}</div>'
        f"{location_block}"
        f"{initial_q_block}"
        f"{res_quote_block}"
        f"{res_block}"
        f"{q_block}"
        f"</div>"
    )
    st.markdown(card_html, unsafe_allow_html=True)
    with st.expander(f"History ({len(it['history'])})", expanded=False):
        for h in it["history"]:
            st.markdown("- `" + str(h).replace("`", "'") + "`")
    if key_suffix.startswith("workspace_"):
        render_manual_controls_fn(it)


def render_analyzed_brief_board(
    summary: str,
    items: list[dict],
    key_prefix: str = "live", render_scope_card_fn=None,
):
    active_items = [i for i in items if not i.get("is_future_possibility")]
    future_items = [i for i in items if i.get("is_future_possibility")]

    confirmed_items = [i for i in active_items if i["status"] == "Confirmed"]
    pending_items = [i for i in active_items if i["status"] == "Pending"]
    unclear_items = [i for i in active_items if i["status"] == "Unclear"]
    missing_items = [i for i in active_items if i["status"] == "Missing"]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(":material/check_circle: Confirmed", len(confirmed_items))
    m2.metric(":material/schedule: Pending", len(pending_items))
    m3.metric(":material/warning: Unclear", len(unclear_items))
    m4.metric(":material/error: Missing", len(missing_items))

    if summary:
        st.markdown(f"**Project Summary:** {md_escape(summary)}")

    st.markdown(
        f'<div class="sec-confirmed"><strong>Confirmed ({len(confirmed_items)})</strong></div>',
        unsafe_allow_html=True,
    )
    if not confirmed_items:
        st.caption("No confirmed items yet.")
    for idx, it in enumerate(confirmed_items):
        render_scope_card_fn(
            it,
            "card-confirmed",
            "badge-confirmed",
            "check_circle",
            f"{key_prefix}_c_{idx}",
        )

    st.markdown(
        f'<div class="sec-pending"><strong>Pending ({len(pending_items)})</strong></div>',
        unsafe_allow_html=True,
    )
    if not pending_items:
        st.caption("No pending dependencies or awaiting approvals right now.")
    for idx, it in enumerate(pending_items):
        render_scope_card_fn(
            it, "card-pending", "badge-pending", "schedule", f"{key_prefix}_p_{idx}"
        )

    st.markdown(
        f'<div class="sec-unclear"><strong>Unclear ({len(unclear_items)})</strong></div>',
        unsafe_allow_html=True,
    )
    if not unclear_items:
        st.caption("No unclear items right now.")
    for idx, it in enumerate(unclear_items):
        render_scope_card_fn(
            it, "card-unclear", "badge-unclear", "warning", f"{key_prefix}_u_{idx}"
        )

    st.markdown(
        f'<div class="sec-missing"><strong>Missing ({len(missing_items)})</strong></div>',
        unsafe_allow_html=True,
    )
    if not missing_items:
        st.caption("No missing items right now.")
    for idx, it in enumerate(missing_items):
        render_scope_card_fn(
            it, "card-missing", "badge-missing", "error", f"{key_prefix}_m_{idx}"
        )

    if future_items:
        st.markdown(
            f'<div class="sec-future"><strong>Future / Conditional Scope ({len(future_items)})</strong></div>',
            unsafe_allow_html=True,
        )
        for idx, f_it in enumerate(future_items):
            render_scope_card_fn(
                f_it,
                "card-future",
                "badge-future",
                "auto_awesome",
                f"{key_prefix}_f_{idx}",
            )


def render_project_brief_completeness(state):
    """Render an independent completeness review based on the original request and replies."""
    records = assess_project_brief_completeness(
        state.get("original_request_record"),
        state.get("reply_records", []),
    )
    st.subheader("Project Brief Completeness")
    st.caption(
        "A separate planning-information audit. It does not change requirement statuses, "
        "scope approvals, or implementation readiness."
    )
    counts = {
        status: sum(row["status"] == status for row in records)
        for status in (
            "Specified",
            "Partially specified",
            "Client dependency",
            "Missing",
        )
    }
    metric_cols = st.columns(4)
    for col, (status, count) in zip(metric_cols, counts.items()):
        col.metric(status, count)

    if not st.session_state.get("original_request_record"):
        st.info(
            "Analyze an original client request to assess project brief completeness."
        )
        return

    for row in records:
        with st.container(border=True):
            left, right = st.columns([4, 1.4])
            left.markdown(f"**{row['name']}**")
            left.caption(row["detail"])
            color = {
                "Specified": "green",
                "Partially specified": "orange",
                "Client dependency": "blue",
                "Missing": "red",
            }[row["status"]]
            right.markdown(f":{color}[**{row['status']}**]")
            if row["evidence"]:
                st.markdown(f"> “{row['evidence']}”")
                st.caption(f"Source: {row['source']}")
            else:
                st.caption(f"Suggested follow-up: {row['detail']}")

