from __future__ import annotations

import os
from pathlib import Path

import pytest

from meetings_cli.live.audit import AuditLog, verify_chain, verify_signature


def test_chain_grows_and_validates(tmp_path):
    log = AuditLog("sess-abc", audit_dir=tmp_path)
    log.append("session_start", {"profile": "alice"})
    log.append("stt_chunk", {"chars": 142})
    log.append("llm_call", {"tokens": 1200})
    log.close()
    ok, errmsg = verify_chain(log.path)
    assert ok, errmsg
    ok, errmsg = verify_signature(log.path, log.sig_path)
    assert ok, errmsg


def test_tampered_line_detected(tmp_path):
    log = AuditLog("sess-tamp", audit_dir=tmp_path)
    log.append("session_start", {})
    log.append("stt_chunk", {"chars": 10})
    log.append("kg_write", {"concept_id": "x"})
    log.close()

    lines = log.path.read_text().splitlines()
    import json
    rec = json.loads(lines[1])
    rec["payload"]["chars"] = 99999
    lines[1] = json.dumps(rec, sort_keys=True)
    log.path.write_text("\n".join(lines) + "\n")

    ok, err = verify_chain(log.path)
    assert not ok
    assert "line 2" in err


def test_perms_0600(tmp_path):
    log = AuditLog("sess-perms", audit_dir=tmp_path)
    log.append("session_start", {})
    log.close()
    mode = log.path.stat().st_mode & 0o777
    assert mode == 0o600
    mode_sig = log.sig_path.stat().st_mode & 0o777
    assert mode_sig == 0o600


def test_resume_continues_chain(tmp_path):
    log1 = AuditLog("sess-res", audit_dir=tmp_path)
    log1.append("session_start", {})
    log1.append("stt_chunk", {"chars": 5})
    last = log1._prev

    log2 = AuditLog("sess-res", audit_dir=tmp_path)
    assert log2._prev == last
    log2.append("stt_chunk", {"chars": 10})
    log2.close()
    ok, err = verify_chain(log2.path)
    assert ok, err
