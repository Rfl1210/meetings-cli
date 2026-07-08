from __future__ import annotations

from pathlib import Path

import pytest

from meetings_cli.live import consent as cmod


@pytest.fixture
def tmp_consent_path(tmp_path, monkeypatch):
    cpath = tmp_path / "consent.json"
    monkeypatch.setattr(cmod, "CONSENT_PATH", cpath)
    monkeypatch.setattr(cmod, "PROFILE_DIR", tmp_path)
    return cpath


def test_acknowledge_writes_token(tmp_consent_path):
    assert cmod.read_acknowledgment() is None
    cmod.write_acknowledgment()
    assert tmp_consent_path.exists()
    tok = cmod.read_acknowledgment()
    assert tok is not None
    assert tok.machine
    mode = tmp_consent_path.stat().st_mode & 0o777
    assert mode == 0o600


def test_require_consent_raises_when_missing(tmp_consent_path):
    with pytest.raises(cmod.ConsentError):
        cmod.require_consent_or_die()


def test_require_consent_passes_when_present(tmp_consent_path):
    cmod.write_acknowledgment()
    tok = cmod.require_consent_or_die()
    assert tok is not None


def test_probe_meet_recording_returns_bool_or_none(monkeypatch):
    """Probe is best-effort; just ensure it returns the expected type."""
    res = cmod.probe_meet_recording()
    assert res is None or isinstance(res, bool)
