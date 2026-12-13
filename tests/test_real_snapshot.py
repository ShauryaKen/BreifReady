"""Regression: the user's real CampusConnect snapshot (saved by an older build) loads into a consistent state."""
import os
import shutil
import tempfile
import uuid
from collections import Counter
from pathlib import Path

from streamlit.testing.v1 import AppTest

HERE = os.path.dirname(__file__)
APP = os.path.join(HERE, "../main.py")
FIXTURE = os.path.join(HERE, "fixtures", "campusconnect_snapshot_v3.json")


def load(monkeypatch):
    ws = uuid.uuid4().hex
    d = Path(tempfile.gettempdir()) / "briefready_workspaces"
    d.mkdir(exist_ok=True)
    shutil.copy(FIXTURE, d / f"{ws}.json")
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    at = AppTest.from_file(APP, default_timeout=90)
    at.query_params["ws"] = ws
    at.run()
    assert not at.exception, at.exception
    return at


def test_old_snapshot_is_repaired_on_load(monkeypatch):
    at = load(monkeypatch)
    items = at.session_state["brief_items"]
    assert Counter(i["status"] for i in items) == {"Confirmed": 16, "Unclear": 1}
    assert [i["title"] for i in items if "QR" in i["title"]] == ["QR Attendance Tracking"]
    assert not any("SMS" in x for x in at.session_state["client_inputs"])
    assert "not part of the approved scope" not in at.session_state["followup_msg_input"]
    assert [d["title"] for d in at.session_state["client_dependencies"]] == ["Email credentials", "Final organizer list"]


def test_real_snapshot_sow(monkeypatch):
    at = load(monkeypatch)
    [b for b in at.button if b.label == "Generate / Refresh SOW"][0].click()
    at.run()
    sow = at.session_state["sow_input"]
    assert "Approved revised target date:** September 25, 2027" in sow
    assert "| Final acceptance of all deliverables | [to be agreed] | [name / role] | September 25, 2027 |" in sow
    section8 = sow.split("## 8.")[1].split("## 9.")[0]
    assert "No change requests are currently pending approval." in section8 and "Email Notifications" not in section8
    active = sow.split("## 5.")[1].split("**Original exclusions reversed")[0]
    assert "QR" not in active
