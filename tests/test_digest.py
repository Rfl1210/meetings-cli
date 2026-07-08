from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from meetings_cli import profile as pmod
from meetings_cli.live.digest import DigestPayload, _ensure_precommit_guard, write_digest, write_digest_from_session
from meetings_cli.live.insights import Insight
from meetings_cli.live.session import Session


def test_write_digest_md_and_json(tmp_path):
    payload = DigestPayload(
        session_id="sess-1",
        meeting_title="Sprint Sync",
        meet_code="abc-xyz",
        started_at="2026-06-15T10:00:00+00:00",
        ended_at="2026-06-15T10:30:00+00:00",
        profile_name="ricardo",
        cycle_count=10,
        insights=[
            Insight(kind="MANUAL", claim="copy into Anvyl", severity="LOW",
                    action="auto candidate", entities=["Anvyl"], evidence=["I copy X into Anvyl"]),
            Insight(kind="BRIEFING", claim="briefing for 3", severity="MED"),
        ],
    )
    md, js = write_digest(payload, tmp_path / "summaries", ensure_guard=False)
    assert md.exists() and js.exists()
    assert md.name == "2026-06-15-abc-xyz-live.md"
    body = md.read_text()
    assert "MANUAL" in body
    assert "Anvyl" in body
    assert "BRIEFING" in body
    j = json.loads(js.read_text())
    assert j["session_id"] == "sess-1"
    assert len(j["insights"]) == 2


def test_md_perms_0600(tmp_path):
    payload = DigestPayload(
        session_id="x", meeting_title="t", meet_code=None,
        started_at="2026-06-15T10:00:00+00:00",
        ended_at="2026-06-15T10:30:00+00:00",
        profile_name="x", cycle_count=0,
    )
    md, js = write_digest(payload, tmp_path / "summaries", ensure_guard=False)
    assert (md.stat().st_mode & 0o777) == 0o600
    assert (js.stat().st_mode & 0o777) == 0o600


def test_precommit_guard_idempotent(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git" / "hooks").mkdir(parents=True)
    _ensure_precommit_guard(repo)
    hook = repo / ".git" / "hooks" / "pre-commit"
    assert hook.exists()
    contents = hook.read_text()
    assert "meetings-cli-live-guard" in contents
    _ensure_precommit_guard(repo)
    assert hook.read_text() == contents


def test_write_from_session(tmp_path):
    s = Session(base_dir=tmp_path / "live")
    s.update(meeting_title="Test", meet_code="abc-xyz")
    p = pmod.load_profile(pmod.DEFAULTS_FILE)
    md, js = write_digest_from_session(s, p, output_dir=tmp_path / "summaries", insights=[])
    assert md.exists()
