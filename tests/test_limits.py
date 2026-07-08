from __future__ import annotations

import time

import pytest

from meetings_cli import profile as pmod
from meetings_cli.live.limits import (
    L0_NORMAL,
    L2_PAUSED,
    L4_BACKOFF,
    Limiter,
    auto_throttle_cadence,
    disk_usage_bytes,
)


def _profile():
    return pmod.load_profile(pmod.DEFAULTS_FILE)


def test_disk_usage_counts_files(tmp_path):
    (tmp_path / "a.wav").write_bytes(b"x" * 1000)
    (tmp_path / "b.wav").write_bytes(b"y" * 500)
    assert disk_usage_bytes(tmp_path) == 1500


def test_enforce_disk_pauses_when_over_cap(tmp_path):
    p = _profile()
    p.cost.disk_audio_cap_mb = 0
    (tmp_path / "x.wav").write_bytes(b"x" * 10)
    lim = Limiter(profile=p)
    ok = lim.enforce_disk(tmp_path)
    assert ok is False
    assert lim.level == L2_PAUSED


def test_should_run_cycle_blocked_at_l2():
    p = _profile()
    lim = Limiter(profile=p)
    lim.degrade(L2_PAUSED, "x")
    assert lim.should_run_cycle() is False


def test_record_failure_promotes_to_backoff():
    p = _profile()
    lim = Limiter(profile=p)
    for _ in range(5):
        lim.record_failure("ollama-5xx")
    assert lim.level == L4_BACKOFF
    assert lim.backoff_until > time.time()


def test_record_success_clears_backoff():
    p = _profile()
    lim = Limiter(profile=p)
    for _ in range(5):
        lim.record_failure("x")
    lim.record_success()
    assert lim.cycle_failures == 0
    assert lim.level == L0_NORMAL


def test_auto_throttle_bumps_to_300_over_threshold():
    p = _profile()
    assert auto_throttle_cadence(p, 0.05) == 180
    assert auto_throttle_cadence(p, 0.20) == 300


def test_banner_for_paused():
    p = _profile()
    lim = Limiter(profile=p)
    assert lim.banner() is None
    lim.degrade(L2_PAUSED, "x")
    assert "paused" in lim.banner()
