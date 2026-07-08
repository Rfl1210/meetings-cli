from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from meetings_cli import profile as pmod
from meetings_cli.live import briefing as briefing_mod
from meetings_cli.live import insights as ins
from meetings_cli.live import scorer as sc


def _profile():
    return pmod.load_profile(pmod.DEFAULTS_FILE)


def test_manual_regex_matches_canonical_example():
    text = "I copy the export from Salesforce into Anvyl"
    assert ins.MANUAL_RE.search(text) is not None


def test_detect_manual_emits_insight():
    parsed = {
        "manual_steps": ["I copy the export from Salesforce into Anvyl"],
        "decisions": [], "actions": [], "mentions": ["Anvyl"],
    }
    results = ins.detect_manual(parsed, _profile(), tools_in_kg={"Anvyl"})
    assert len(results) == 1
    i = results[0]
    assert i.kind == "MANUAL"
    assert "Anvyl" in i.entities or "Anvyl" in i.evidence[0]


def test_detect_manual_severity_stuck_at_low_when_untested():
    parsed = {
        "manual_steps": ["I copy data into NetSuite"],
        "decisions": [], "actions": [], "mentions": [],
    }
    p = _profile()
    p.insight_filters.enable_manual_handoff = True
    p.audit_state.manual_handoff = "untested"
    res = ins.detect_manual(parsed, p, tools_in_kg=set())
    assert res[0].severity == "LOW"


def test_detect_manual_skips_when_disabled():
    parsed = {"manual_steps": ["I copy data into NetSuite"], "decisions": [], "actions": [], "mentions": []}
    p = _profile()
    p.insight_filters.enable_manual_handoff = False
    res = ins.detect_manual(parsed, p)
    assert res[0].severity == "LOG"


def test_detect_briefing_emits_med_when_audit_passed():
    p = _profile()
    p.audit_state.briefing = "passed"
    p.insight_filters.enable_briefing = True
    card = briefing_mod.BriefingCard(meeting_title="t", attendees=[
        briefing_mod.AttendeeBrief(email="a@x.com", title="A")
    ])
    res = ins.detect_briefing(card, p)
    assert res[0].severity == "MED"


def test_conflict_dup_decision_stubs_return_empty():
    p = _profile()
    assert ins.detect_conflict_stub({}, p) == []
    assert ins.detect_dup_stub({}, p) == []
    assert ins.detect_decision_stub({}, p) == []


def test_scorer_boosts_hits():
    class Hit:
        def __init__(self, _id, rrf, meta=None):
            self.id = _id
            self.rrf_score = rrf
            self.metadata = meta or {}
    hits = [
        Hit("a", 0.1, {"concept_kind": "process"}),
        Hit("b", 0.3, {"concept_kind": "tool"}),
    ]
    p = _profile()
    p.boost_weights = {"process": 0.5}
    ranked = sc.score_hits(hits, p)
    assert ranked[0].id == "a"


def test_cap_and_cooldown_limits():
    p = _profile()
    p.ux.rate_limit_per_meeting = 2
    p.ux.cooldown_seconds_per_entity = 600
    insights_list = [
        ins.Insight(kind="MANUAL", claim="x", severity="MED", entities=["Anvyl"], score=0.5),
        ins.Insight(kind="MANUAL", claim="y", severity="MED", entities=["Anvyl"], score=0.5),
        ins.Insight(kind="MANUAL", claim="z", severity="MED", entities=["NetSuite"], score=0.5),
    ]
    out = sc.cap_and_cooldown(insights_list, p, {}, now=1000)
    assert len(out) == 2
    assert out[0].entities == ["Anvyl"]
    assert out[1].entities == ["NetSuite"]


def test_detect_churn_with_db(tmp_path):
    db = tmp_path / "k.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE entities (
            id TEXT PRIMARY KEY, type TEXT, title TEXT, summary TEXT DEFAULT '',
            metadata TEXT DEFAULT '{}', source_file TEXT DEFAULT '2026-06-01'
        );
    """)
    for i in range(4):
        conn.execute("INSERT INTO entities (id, type, title, source_file) VALUES (?,?,?,?)",
                     (f"c{i}", "concept", f"Funding process {i}", "2026-06-01"))
    conn.commit()
    conn.close()
    parsed = {"mentions": ["funding"], "decisions": [], "actions": [], "manual_steps": []}
    p = _profile()
    p.insight_filters.enable_process_churn = True
    res = ins.detect_churn(parsed, p, db, days=365)
    assert len(res) == 1
    assert res[0].kind == "CHURN"
