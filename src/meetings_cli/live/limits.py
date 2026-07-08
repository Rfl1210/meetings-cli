"""Resource ceilings + cascading degradation.

Levels (verdict §cost-infra L0-L4):
  L0 normal
  L1 provider fall-through (try next allowed provider on 5xx)
  L2 skip cycle + queue, dim banner "live insights paused"
  L3 tmpfs ring buffer on sqlite lock
  L4 exponential backoff (recover)
"""
from __future__ import annotations

import os
import resource
import time
from dataclasses import dataclass, field
from pathlib import Path


L0_NORMAL = 0
L1_FALLTHROUGH = 1
L2_PAUSED = 2
L3_RINGBUF = 3
L4_BACKOFF = 4


def apply_rlimits(profile) -> None:
    """Apply soft+hard caps on virtual memory."""
    soft = profile.cost.ram_soft_cap_gb * 1024 ** 3
    hard = profile.cost.ram_hard_cap_gb * 1024 ** 3
    try:
        resource.setrlimit(resource.RLIMIT_AS, (soft, hard))
    except (ValueError, OSError):
        pass


def disk_usage_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            continue
    return total


@dataclass
class Limiter:
    profile: object
    level: int = L0_NORMAL
    backoff_until: float = 0.0
    cycle_skips: int = 0
    cycle_failures: int = 0

    def disk_cap_bytes(self) -> int:
        return self.profile.cost.disk_audio_cap_mb * 1024 * 1024

    def enforce_disk(self, audio_dir: Path) -> bool:
        """Returns True if under cap."""
        used = disk_usage_bytes(audio_dir)
        if used > self.disk_cap_bytes():
            self.degrade(L2_PAUSED, reason=f"audio dir {used/1e6:.1f}MB > cap")
            return False
        return True

    def should_run_cycle(self) -> bool:
        if self.level >= L2_PAUSED:
            return False
        if time.time() < self.backoff_until:
            return False
        return True

    def record_failure(self, kind: str) -> None:
        self.cycle_failures += 1
        if self.cycle_failures >= 5:
            self.degrade(L4_BACKOFF, reason=f"{self.cycle_failures} consecutive cycle failures ({kind})")

    def record_success(self) -> None:
        self.cycle_failures = 0
        if self.level == L4_BACKOFF:
            self.level = L0_NORMAL

    def degrade(self, level: int, reason: str = "") -> None:
        if level > self.level:
            self.level = level
        if level >= L4_BACKOFF:
            delay = min(2 ** self.cycle_failures, 120)
            self.backoff_until = time.time() + delay

    def banner(self) -> str | None:
        if self.level == L0_NORMAL:
            return None
        if self.level == L1_FALLTHROUGH:
            return "[dim]llm fallthrough[/dim]"
        if self.level == L2_PAUSED:
            return "[dim yellow]live insights paused (resource cap)[/dim yellow]"
        if self.level == L3_RINGBUF:
            return "[dim]ring buffer fallback[/dim]"
        if self.level == L4_BACKOFF:
            return "[dim]backoff[/dim]"
        return None


def auto_throttle_cadence(profile, projected_cost_per_meeting: float) -> int:
    """Bump cadence to 300s if projected $ > $0.10."""
    base = profile.cost.insight_cadence_seconds
    if projected_cost_per_meeting > 0.10 and base < 300:
        return 300
    return base
