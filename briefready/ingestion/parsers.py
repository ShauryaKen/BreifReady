"""Document parsers that preserve source locations for evidence verification."""
import csv
import html
import re
from email import policy
from email.parser import BytesParser
from io import BytesIO

MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_PDF_PAGES = 80

def _decode_uploaded_text(data: bytes) -> str:
    """Decode text files without failing on common client-export encodings."""
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _clean_html_email(raw_html: str) -> str:
    raw_html = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw_html)
    raw_html = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", raw_html)
    raw_html = re.sub(r"<[^>]+>", " ", raw_html)
    return re.sub(r"[ \t]+\n", "\n", html.unescape(raw_html)).strip()


def _extract_eml(data: bytes) -> str:
    message = BytesParser(policy=policy.default).parsebytes(data)
    headers = []
    for header in ("From", "To", "Date", "Subject"):
        value = message.get(header)
        if value:
            headers.append(f"{header}: {value}")

    body_parts = []
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_disposition() == "attachment":
                continue
            content_type = part.get_content_type()
            if content_type not in ("text/plain", "text/html"):
                continue
            try:
                payload = part.get_content()
            except Exception:
                raw = part.get_payload(decode=True) or b""
                payload = _decode_uploaded_text(raw)
            if isinstance(payload, bytes):
                payload = _decode_uploaded_text(payload)
            body = (
                _clean_html_email(payload)
                if content_type == "text/html"
                else str(payload)
            )
            if body.strip():
                body_parts.append(body.strip())
                if content_type == "text/plain":
                    break
    else:
        try:
            payload = message.get_content()
        except Exception:
            payload = _decode_uploaded_text(message.get_payload(decode=True) or b"")
        if isinstance(payload, bytes):
            payload = _decode_uploaded_text(payload)
        body = (
            _clean_html_email(payload)
            if message.get_content_type() == "text/html"
            else str(payload)
        )
        if body.strip():
            body_parts.append(body.strip())

    return "\n".join(headers + (["", *body_parts] if body_parts else []))


def _extract_vtt_srt(text: str) -> str:
    """Retain cue timestamps so transcript evidence can be traced to a time."""
    output = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n")):
        block = block.strip()
        if not block or block.upper() == "WEBVTT":
            continue
        rows = [row.strip() for row in block.splitlines() if row.strip()]
        timestamp_index = next(
            (i for i, row in enumerate(rows) if "-->" in row),
            None,
        )
        if timestamp_index is None:
            output.extend(rows)
            continue
        timestamp = rows[timestamp_index]
        cue_text = " ".join(rows[timestamp_index + 1 :]).strip()
        if cue_text:
            output.append(f"[Transcript timestamp: {timestamp}] {cue_text}")
    return "\n".join(output)


MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_PDF_PAGES = 80


def extract_uploaded_source(uploaded_file) -> tuple[str, str]:
    """Return extracted text and a human-readable extraction note."""
    filename = uploaded_file.name
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    data = uploaded_file.getvalue()
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError(
            f"File is larger than the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit."
        )

    if extension == "pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise RuntimeError(
                "PDF support requires `pypdf`. Install it with: pip install pypdf"
            ) from exc
        reader = PdfReader(BytesIO(data))
        pages = []
        for page_number, page in enumerate(reader.pages[:MAX_PDF_PAGES], start=1):
            page_text = (page.extract_text() or "").strip()
            if page_text:
                pages.append(
                    f"[Evidence location: {filename} | Page {page_number}]\n{page_text}"
                )
        if not pages:
            raise ValueError(
                "No selectable text found. This may be a scanned PDF; OCR is not enabled."
            )
        return "\n\n".join(
            pages
        ), f"Extracted {len(pages)} text page(s) from {filename}."

    if extension == "docx":
        try:
            from docx import Document
        except ImportError as exc:
            raise RuntimeError(
                "DOCX support requires `python-docx`. Install it with: pip install python-docx"
            ) from exc
        document = Document(BytesIO(data))
        chunks = []
        current_section = "Document body"
        for paragraph_number, paragraph in enumerate(document.paragraphs, start=1):
            text = paragraph.text.strip()
            if not text:
                continue
            if paragraph.style and paragraph.style.name.lower().startswith("heading"):
                current_section = text
                chunks.append(
                    f"[Evidence location: {filename} | Section: {current_section}]"
                )
            else:
                chunks.append(
                    f"[Evidence location: {filename} | Section: {current_section} | Paragraph {paragraph_number}] {text}"
                )
        for table_number, table in enumerate(document.tables, start=1):
            for row_number, row in enumerate(table.rows, start=1):
                cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if cells:
                    chunks.append(
                        f"[Evidence location: {filename} | Table {table_number}, Row {row_number}] "
                        + " | ".join(cells)
                    )
        if not chunks:
            raise ValueError(
                "No readable paragraphs or tables were found in this DOCX."
            )
        return "\n".join(chunks), f"Extracted text and section labels from {filename}."

    if extension in ("xlsx", "xlsm"):
        try:
            from openpyxl import load_workbook
        except ImportError as exc:
            raise RuntimeError(
                "Excel support requires `openpyxl`. Install it with: pip install openpyxl"
            ) from exc
        workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
        sheet_chunks = []
        try:
            for worksheet in workbook.worksheets:
                row_chunks = []
                for row_number, row in enumerate(worksheet.iter_rows(), start=1):
                    values = []
                    for cell in row:
                        value = cell.value
                        if value is not None and str(value).strip():
                            values.append(f"{cell.coordinate}={str(value).strip()}")
                    if values:
                        row_chunks.append(
                            f"[Evidence location: {filename} | Sheet: {worksheet.title} | Row {row_number}] "
                            + " | ".join(values)
                        )
                if row_chunks:
                    sheet_chunks.extend(row_chunks)
        finally:
            workbook.close()
        if not sheet_chunks:
            raise ValueError(
                "No readable cell values were found in this Excel workbook."
            )
        return (
            "\n".join(sheet_chunks),
            f"Extracted workbook cells with sheet names, row numbers, and cell coordinates from {filename}.",
        )

    if extension == "csv":
        decoded = _decode_uploaded_text(data)
        rows = []
        for row_number, row in enumerate(csv.reader(decoded.splitlines()), start=1):
            values = [
                f"Column {column_number}={value.strip()}"
                for column_number, value in enumerate(row, start=1)
                if value.strip()
            ]
            if values:
                rows.append(
                    f"[Evidence location: {filename} | Row {row_number}] "
                    + " | ".join(values)
                )
        if not rows:
            raise ValueError("No readable rows were found in this CSV file.")
        return "\n".join(
            rows
        ), f"Extracted {len(rows)} row(s) from {filename} with row locations."

    if extension == "eml":
        extracted = _extract_eml(data)
        if not extracted.strip():
            raise ValueError("No readable email body was found in this EML file.")
        return (
            f"[Evidence location: {filename} | Email headers and message body]\n{extracted}",
            f"Extracted email headers and body from {filename}.",
        )

    if extension in ("txt", "vtt", "srt"):
        extracted = _decode_uploaded_text(data).strip()
        if extension in ("vtt", "srt"):
            extracted = _extract_vtt_srt(extracted)
        if not extracted:
            raise ValueError("The file contains no readable text.")
        location_label = (
            "Timestamped transcript" if extension in ("vtt", "srt") else "Text document"
        )
        return (
            f"[Evidence location: {filename} | {location_label}]\n{extracted}",
            f"Extracted {location_label.lower()} from {filename}.",
        )

    raise ValueError(f"Unsupported file type: .{extension or '(unknown)'}")


def combine_uploaded_sources(
    typed_text: str, uploaded_files, source_label: str
) -> tuple[str, list[str], list[str]]:
    """Merge pasted text and extracted files while retaining per-source location markers."""
    sections = []
    warnings = []
    successes = []
    if typed_text.strip():
        sections.append(f"[Source: Pasted {source_label}]\n{typed_text.strip()}")

    max_chars = 120_000
    total_chars = sum(len(section) for section in sections)
    if total_chars > max_chars:
        sections = [sections[0][:max_chars]] if sections else []
        total_chars = max_chars
        warnings.append(
            "Pasted text was truncated at the combined 120,000-character limit."
        )
    for uploaded_file in uploaded_files or []:
        try:
            extracted, note = extract_uploaded_source(uploaded_file)
            remaining = max_chars - total_chars
            if remaining <= 0:
                warnings.append(
                    f"{uploaded_file.name}: skipped because the combined source limit was reached."
                )
                continue
            if len(extracted) > remaining:
                extracted = extracted[:remaining]
                warnings.append(
                    f"{uploaded_file.name}: text was truncated at the combined 120,000-character limit."
                )
            sections.append(f"[Uploaded source: {uploaded_file.name}]\n{extracted}")
            total_chars += len(extracted)
            successes.append(note)
        except Exception as exc:
            warnings.append(f"{uploaded_file.name}: {exc}")

    return "\n\n--- SOURCE SEPARATOR ---\n\n".join(sections), successes, warnings
