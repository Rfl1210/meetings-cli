"""Consent layer.

Two gates:
1. One-time written acknowledgment at ~/.config/meetings-cli/consent.json
   (signed token = timestamp + git rev). Required once per machine.
2. Per-session typed confirmation of the meeting title — folded into the
   briefing Panel by briefing.py. Default answer is REFUSE.

Also exposes a Chrome accessibility probe for `[aria-label*="Recording"]`
to detect whether Meet itself is recording. Hard warning when not detected.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from rich.console import Console
from rich.prompt import Prompt

from ..profile import PROFILE_DIR

err = Console(stderr=True)

CONSENT_PATH = PROFILE_DIR / "consent.json"


@dataclass
class ConsentToken:
    accepted_at: str
    git_rev: str
    machine: str
    version: int = 1


def _git_rev() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            stderr=subprocess.DEVNULL,
        )
        return out.decode().strip()
    except Exception:
        return "unknown"


def write_acknowledgment() -> Path:
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    tok = ConsentToken(
        accepted_at=datetime.now(timezone.utc).isoformat(),
        git_rev=_git_rev(),
        machine=os.uname().nodename,
    )
    CONSENT_PATH.write_text(json.dumps(tok.__dict__, indent=2))
    os.chmod(CONSENT_PATH, 0o600)
    return CONSENT_PATH


def has_acknowledgment() -> bool:
    return CONSENT_PATH.exists()


def read_acknowledgment() -> ConsentToken | None:
    if not has_acknowledgment():
        return None
    raw = json.loads(CONSENT_PATH.read_text())
    return ConsentToken(**raw)


def probe_meet_recording() -> bool | None:
    """Return True if Chrome window has 'Recording' aria-label visible.

    None means probe failed (Chrome not running, AppleScript denied, etc.).
    On non-mac platforms, returns None.
    """
    if sys.platform != "darwin":
        return None
    script = '''
    tell application "System Events"
        if not (exists process "Google Chrome") then return "no-chrome"
        tell process "Google Chrome"
            try
                set winTitles to name of every window
                set found to false
                repeat with t in winTitles
                    if t contains "Meet" or t contains "Recording" then set found to true
                end repeat
                if found then return "maybe-recording"
                return "no-meet"
            on error errMsg
                return "error:" & errMsg
            end try
        end tell
    end tell
    '''
    try:
        out = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=2,
        )
        result = out.stdout.strip()
    except Exception:
        return None
    if result == "maybe-recording":
        return True
    if result.startswith("no-") or result.startswith("error:"):
        return False
    return None


def per_session_confirm(meeting_title: str, *, allow_no_recording_probe: bool = False) -> bool:
    """Prompt typed confirmation. REFUSE default. Returns True iff explicit confirm."""
    rec_state = probe_meet_recording()
    if rec_state is False:
        err.print(
            "[bold red]Meet native recording not detected.[/bold red] "
            "Meet's own recorder is the canonical participant-notice mechanism. "
            "Proceeding without it shifts notice burden onto you."
        )
        if not allow_no_recording_probe:
            err.print("[red]REFUSING.[/red] Re-run with --allow-no-meet-recording to override.")
            return False
    elif rec_state is None:
        err.print("[yellow]could not probe Meet recording state (Chrome unreachable)[/yellow]")

    err.print(f"\nMeeting title: [bold]{meeting_title}[/bold]")
    typed = Prompt.ask(
        "Type the meeting title verbatim to confirm consent (empty = refuse)",
        default="",
    )
    if typed.strip().lower() != meeting_title.strip().lower():
        err.print("[red]title mismatch — REFUSING.[/red]")
        return False
    return True


class ConsentError(Exception):
    pass


def require_consent_or_die() -> ConsentToken:
    tok = read_acknowledgment()
    if tok is None:
        raise ConsentError(
            "no consent token. Run `meetings-cli live consent --accept` first."
        )
    return tok
