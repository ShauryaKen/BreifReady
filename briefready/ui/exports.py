"""Streamlit download controls for Markdown, PDF, and DOCX exports."""
import streamlit as st
from briefready_export import markdown_to_docx_bytes, markdown_to_pdf_bytes

def _cached_export(kind: str, markdown_text: str, title: str) -> bytes:
    if kind == "pdf":
        return markdown_to_pdf_bytes(markdown_text, title)
    return markdown_to_docx_bytes(markdown_text, title)


def render_export_buttons(markdown_text: str, base_name: str, title: str, key: str):
    """PDF / DOCX / Markdown downloads rendered from exactly what is in the editor."""
    c_pdf, c_docx, c_md = st.columns(3)
    try:
        c_pdf.download_button(
            "Download PDF",
            data=_cached_export("pdf", markdown_text, title),
            file_name=f"{base_name}.pdf",
            mime="application/pdf",
            width="stretch",
            key=f"dl_pdf_{key}",
        )
        c_docx.download_button(
            "Download Word (.docx)",
            data=_cached_export("docx", markdown_text, title),
            file_name=f"{base_name}.docx",
            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            width="stretch",
            key=f"dl_docx_{key}",
        )
    except Exception as exc:  # noqa: BLE001 - never let an export problem break the page
        st.warning(
            f"PDF/Word export is unavailable: {exc}. The Markdown download still works."
        )
    c_md.download_button(
        "Download Markdown",
        data=markdown_text,
        file_name=f"{base_name}.md",
        mime="text/markdown",
        width="stretch",
        key=f"dl_md_{key}",
    )

