from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from meetings_cli.live.briefing import (
    AttendeeBrief,
    BriefingCard,
    _slugify_email,
    build_briefing,
    render_panel,
)


@pytest.fixture
def tmp_concept_db(tmp_path):
    db = tmp_path / "concept.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE entities (
            id TEXT PRIMARY KEY, type TEXT, title TEXT, summary TEXT DEFAULT '',
            metadata TEXT DEFAULT '{}', source_file TEXT DEFAULT ''
        );
        CREATE TABLE edges (
            source_id TEXT, target_id TEXT, relation TEXT,
            confidence REAL DEFAULT 1.0, evidence TEXT DEFAULT '',
            metadata TEXT DEFAULT '{}',
            PRIMARY KEY (source_id, target_id, relation)
        );
        CREATE TABLE entity_tags (entity_id TEXT, tag_id TEXT, PRIMARY KEY (entity_id, tag_id));
        CREATE TABLE tree_nodes (node_id TEXT, header TEXT, document_tree_id INTEGER);
    """)
    conn.executemany("INSERT INTO entities (id, type, title) VALUES (?, ?, ?)", [
        ("concept:person:karla-martinez", "concept", "Karla Martinez"),
        ("concept:role:finops", "concept", "FinOps"),
        ("concept:process:funding-review", "concept", "Funding Review"),
        ("concept:process:quick-pay", "concept", "Quick Pay"),
    ])
    conn.executemany("INSERT INTO edges (source_id, target_id, relation) VALUES (?, ?, ?)", [
        ("concept:person:karla-martinez", "concept:role:finops", "MEMBER_OF"),
        ("concept:process:funding-review", "concept:person:karla-martinez", "ACCOUNTABLE_BY"),
        ("concept:process:quick-pay", "concept:person:karla-martinez", "RESPONSIBLE_BY"),
    ])
    conn.commit()
    conn.close()
    return db


def test_slugify_email():
    assert _slugify_email("karla.martinez@x.com") == "karla-martinez"
    assert _slugify_email("eric@x.com") == "eric"
    assert _slugify_email("Karla.M@X.COM") == "karla-m"


def test_build_briefing_resolves_attendee(tmp_concept_db):
    card = build_briefing(
        "Funding sync",
        ["karla.martinez@producepay.com"],
        db_path=tmp_concept_db,
    )
    assert len(card.attendees) == 1
    ab = card.attendees[0]
    assert ab.person_id == "concept:person:karla-martinez"
    assert ab.title == "Karla Martinez"
    assert "concept:role:finops" in ab.roles
    assert len(ab.activities) == 2


def test_build_briefing_unknown_attendee_silent(tmp_concept_db):
    card = build_briefing(
        "Stranger meeting",
        ["unknown@nowhere.com"],
        db_path=tmp_concept_db,
    )
    ab = card.attendees[0]
    assert ab.person_id is None
    assert ab.roles == []


def test_build_briefing_with_profile_keywords(tmp_concept_db):
    card = build_briefing(
        "Funding sync",
        ["karla.martinez@producepay.com"],
        db_path=tmp_concept_db,
        profile_keywords=["funding", "quick"],
    )
    titles = [t for _, t in card.related_concepts]
    assert "Funding Review" in titles
    assert "Quick Pay" in titles


def test_render_panel_produces_panel(tmp_concept_db):
    card = build_briefing(
        "Funding sync",
        ["karla.martinez@producepay.com"],
        db_path=tmp_concept_db,
    )
    panel = render_panel(card, density="full")
    assert panel is not None
    panel_compact = render_panel(card, density="compact")
    assert panel_compact is not None


def test_roster_override(tmp_concept_db):
    card = build_briefing(
        "Meeting",
        ["k@x.com"],
        db_path=tmp_concept_db,
        roster={"k@x.com": "concept:person:karla-martinez"},
    )
    assert card.attendees[0].person_id == "concept:person:karla-martinez"
