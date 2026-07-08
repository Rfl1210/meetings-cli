"""Notifier — terminal-tail default, osascript opt-in.

Format: `[HH:MM] <glyph> <KIND> <claim ≤55ch> → <action>`
Glyphs: LOG `·` LOW `▲` MED `■`
"""
from __future__ import annotations

import datetime as dt
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Protocol

from rich.console import Console

from .insights import Insight

GLYPH = {"LOG": "·", "LOW": "▲", "MED": "■"}
COLOR = {"LOG": "dim", "LOW": "yellow", "MED": "red"}


class Notifier(Protocol):
    def emit(self, insight: Insight) -> None: ...
    def close(self) -> None: ...


@dataclass
class TerminalTailNotifier:
    console: Console = field(default_factory=lambda: Console(stderr=True))

    def emit(self, insight: Insight) -> None:
        ts = dt.datetime.now().strftime("%H:%M")
        glyph = GLYPH.get(insight.severity, "?")
        color = COLOR.get(insight.severity, "white")
        action = f"→ {insight.action}" if insight.action else ""
        claim = _truncate(insight.claim, 55)
        line = f"[{ts}] [{color}]{glyph}[/{color}] [bold]{insight.kind}[/bold] {claim} {action}"
        self.console.print(line)

    def close(self) -> None:
        pass


@dataclass
class MacOsascriptNotifier:
    """Off by default. Suppressed automatically during Meet screen-share."""
    console: Console = field(default_factory=lambda: Console(stderr=True))
    suppress_during_screenshare: bool = True

    def emit(self, insight: Insight) -> None:
        if self.suppress_during_screenshare and _screen_share_active():
            return
        if sys.platform != "darwin":
            return
        title = f"{insight.kind}"
        body = _truncate(insight.claim, 80)
        script = f'display notification "{_esc(body)}" with title "{_esc(title)}"'
        try:
            subprocess.run(["osascript", "-e", script], check=False, timeout=2)
        except Exception:
            pass

    def close(self) -> None:
        pass


def _screen_share_active() -> bool:
    """Detect Meet share via macOS screen-recording sentinel.
    Best-effort — false is the safe default (we emit)."""
    if sys.platform != "darwin":
        return False
    try:
        out = subprocess.run(
            ["pgrep", "-x", "screencapture"],
            capture_output=True, text=True, timeout=1,
        )
        return out.returncode == 0 and out.stdout.strip() != ""
    except Exception:
        return False


def _truncate(s: str, n: int) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _esc(s: str) -> str:
    return s.replace('"', '\\"')


def pick_notifier(profile) -> Notifier:
    surface = profile.ux.notification_surface
    if surface == "osascript":
        return MacOsascriptNotifier()
    return TerminalTailNotifier()
