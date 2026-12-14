"""Filesystem persistence for short lived, browser-restorable workspaces."""
from pathlib import Path
import re
import tempfile
import time
import uuid

WS_DIR = Path(tempfile.gettempdir()) / "briefready_workspaces"
WS_TTL_SECONDS = 6 * 3600
_WS_ID_RE = re.compile(r"^[a-f0-9]{32}$")


def _workspace_id(query_params) -> str:
    try:
        value = query_params.get("ws", "")
    except Exception:
        return ""
    return value if _WS_ID_RE.fullmatch(value or "") else ""


def _ws_path(ws_id: str) -> Path:
    return WS_DIR / f"{ws_id}.json"


def autosave_workspace(session_state, query_params, snapshot_builder) -> None:
    """Best-effort atomic autosave; storage problems must never break the app."""
    try:
        if not session_state.brief_items:
            return
        ws_id = _workspace_id(query_params)
        if not ws_id:
            ws_id = uuid.uuid4().hex
            query_params["ws"] = ws_id
        WS_DIR.mkdir(parents=True, exist_ok=True)
        destination = _ws_path(ws_id)
        temporary = destination.with_suffix(".tmp")
        temporary.write_text(
            session_state.json_snapshot_text or snapshot_builder(), encoding="utf-8"
        )
        temporary.replace(destination)
        cutoff = time.time() - WS_TTL_SECONDS
        for path in WS_DIR.glob("*.json"):
            if path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
    except Exception:
        pass


def delete_autosave(query_params) -> None:
    try:
        ws_id = _workspace_id(query_params)
        if ws_id:
            _ws_path(ws_id).unlink(missing_ok=True)
        query_params.clear()
    except Exception:
        pass


def try_restore_workspace(session_state, query_params, snapshot_loader) -> None:
    """Restore a recent snapshot named in the URL, without exposing filesystem state."""
    if session_state.get("ws_checked"):
        return
    session_state.ws_checked = True
    ws_id = _workspace_id(query_params)
    if not ws_id or session_state.brief_items:
        return
    path = _ws_path(ws_id)
    try:
        if path.exists() and time.time() - path.stat().st_mtime <= WS_TTL_SECONDS:
            snapshot_loader(path.read_text(encoding="utf-8"))
            session_state.active_view = "analyze"
            session_state.restored_notice = True
    except Exception:
        pass
