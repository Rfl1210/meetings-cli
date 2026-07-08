from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

from meetings_cli import profile as pmod


@pytest.fixture
def tmp_profile_dir(tmp_path, monkeypatch):
    """Redirect PROFILE_DIR, PROFILES_SUBDIR, SYMLINK_PATH into tmp."""
    pdir = tmp_path / "config"
    subdir = pdir / "profiles"
    subdir.mkdir(parents=True)
    monkeypatch.setattr(pmod, "PROFILE_DIR", pdir)
    monkeypatch.setattr(pmod, "PROFILES_SUBDIR", subdir)
    monkeypatch.setattr(pmod, "SYMLINK_PATH", pdir / "profile.yaml")
    monkeypatch.delenv(pmod.ENV_VAR, raising=False)
    return pdir


def test_load_defaults():
    p = pmod.load_profile(pmod.DEFAULTS_FILE)
    assert p.privacy.cloud_llm_allowed is False
    assert p.privacy.audit_log is True
    assert p.cost.insight_cadence_seconds == 180
    assert "ollama" in p.privacy.allowed_llm_providers


def test_audit_log_cannot_be_disabled(tmp_path):
    raw = yaml.safe_load(pmod.DEFAULTS_FILE.read_text())
    raw["privacy"]["audit_log"] = False
    p = tmp_path / "bad.yaml"
    p.write_text(yaml.safe_dump(raw))
    with pytest.raises(pmod.ProfileError) as excinfo:
        pmod.load_profile(p)
    assert "audit_log" in str(excinfo.value)


def test_invalid_yaml_line_pointed(tmp_path):
    p = tmp_path / "broken.yaml"
    p.write_text("user:\n  name: ricardo\n  email: [unclosed\n")
    with pytest.raises(pmod.ProfileError) as excinfo:
        pmod.load_profile(p)
    msg = str(excinfo.value)
    assert str(p) in msg


def test_init_and_switch(tmp_profile_dir):
    path = pmod.init_default_profile(name="alice", display_name="Alice", email="a@x.com", team="ops")
    assert path.exists()
    assert pmod.SYMLINK_PATH.exists()
    p = pmod.load_profile()
    assert p.user.name == "alice"
    assert p.user.email == "a@x.com"

    path2 = pmod.init_default_profile(name="bob", display_name="Bob", email="b@x.com")
    assert pmod.current_profile_name() == "alice"
    pmod.switch_profile("bob")
    assert pmod.current_profile_name() == "bob"
    assert pmod.load_profile().user.name == "bob"


def test_env_var_overrides_symlink(tmp_profile_dir, monkeypatch):
    pmod.init_default_profile(name="alice", email="a@x.com")
    pmod.init_default_profile(name="bob", email="b@x.com")
    monkeypatch.setenv(pmod.ENV_VAR, "bob")
    assert pmod.current_profile_name() == "bob"
    p = pmod.load_profile()
    assert p.user.email == "b@x.com"


def test_env_var_missing_profile(tmp_profile_dir, monkeypatch):
    monkeypatch.setenv(pmod.ENV_VAR, "nonexistent")
    with pytest.raises(pmod.ProfileError):
        pmod.resolve_profile_path()


def test_can_promote_to_med_gate():
    p = pmod.load_profile(pmod.DEFAULTS_FILE)
    assert p.can_promote_to_med("briefing") is True
    assert p.can_promote_to_med("manual_handoff") is False


def test_init_twice_fails(tmp_profile_dir):
    pmod.init_default_profile(name="alice", email="a@x.com")
    with pytest.raises(pmod.ProfileError):
        pmod.init_default_profile(name="alice", email="a@x.com")


def test_list_profiles(tmp_profile_dir):
    assert pmod.list_profiles() == []
    pmod.init_default_profile(name="alice", email="a@x.com")
    pmod.init_default_profile(name="bob", email="b@x.com")
    assert pmod.list_profiles() == ["alice", "bob"]
