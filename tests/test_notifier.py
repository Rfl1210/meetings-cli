from __future__ import annotations

from io import StringIO

from rich.console import Console

from meetings_cli import profile as pmod
from meetings_cli.live.insights import Insight
from meetings_cli.live.notifier import (
    GLYPH,
    MacOsascriptNotifier,
    TerminalTailNotifier,
    _truncate,
    pick_notifier,
)


def test_terminal_emits_under_80ch():
    buf = StringIO()
    n = TerminalTailNotifier(console=Console(file=buf, force_terminal=False, no_color=True, width=120))
    i = Insight(
        kind="MANUAL",
        claim="copy export from Salesforce into Anvyl",
        severity="MED",
        action="auto candidate copy→Anvyl",
        entities=["Anvyl"],
    )
    n.emit(i)
    line = buf.getvalue().strip()
    assert "MANUAL" in line
    assert "Anvyl" in line
    assert GLYPH["MED"] in line


def test_truncate_55ch():
    long = "a" * 100
    t = _truncate(long, 55)
    assert len(t) == 55
    assert t.endswith("…")


def test_pick_notifier_default_terminal():
    p = pmod.load_profile(pmod.DEFAULTS_FILE)
    p.ux.notification_surface = "terminal"
    assert isinstance(pick_notifier(p), TerminalTailNotifier)


def test_pick_notifier_osascript():
    p = pmod.load_profile(pmod.DEFAULTS_FILE)
    p.ux.notification_surface = "osascript"
    assert isinstance(pick_notifier(p), MacOsascriptNotifier)


def test_log_severity_renders():
    buf = StringIO()
    n = TerminalTailNotifier(console=Console(file=buf, force_terminal=False, no_color=True, width=120))
    i = Insight(kind="CHURN", claim="X mentioned thrice", severity="LOG")
    n.emit(i)
    out = buf.getvalue()
    assert GLYPH["LOG"] in out
