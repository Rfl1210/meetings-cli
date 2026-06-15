"""Unified meeting model across Meet API, Calendar, Drive."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

MEET_CODE_RE = re.compile(r"([a-z]{3}-[a-z]{4}-[a-z]{3})")


def extract_meet_code(text: str | None) -> str | None:
    """Extract Meet code like 'abc-defg-hij' from URL or text."""
    if not text:
        return None
    m = MEET_CODE_RE.search(text)
    return m.group(1) if m else None


@dataclass
class Recording:
    source: str  # "meet" | "calendar" | "drive"
    title: str | None = None
    drive_file_id: str | None = None
    drive_url: str | None = None
    export_uri: str | None = None  # Meet API directExportUri
    mime_type: str | None = None
    size_bytes: int | None = None
    created_time: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


@dataclass
class Participant:
    email: str | None = None
    display_name: str | None = None
    is_me: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None and v is not False}


@dataclass
class Meeting:
    meet_code: str | None = None
    title: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    organizer_email: str | None = None
    calendar_event_id: str | None = None
    calendar_event_url: str | None = None
    meet_conference_name: str | None = None  # Meet API conferenceRecords/XYZ
    meet_space_name: str | None = None  # Meet API spaces/XYZ
    participants: list[Participant] = field(default_factory=list)
    recordings: list[Recording] = field(default_factory=list)
    transcript_uris: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        """Stable id used by CLI. Prefer meet_code, fall back to event id."""
        return self.meet_code or self.calendar_event_id or self.meet_conference_name or "unknown"

    @property
    def has_recording(self) -> bool:
        return len(self.recordings) > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "meet_code": self.meet_code,
            "title": self.title,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "organizer_email": self.organizer_email,
            "calendar_event_id": self.calendar_event_id,
            "calendar_event_url": self.calendar_event_url,
            "meet_conference_name": self.meet_conference_name,
            "meet_space_name": self.meet_space_name,
            "participants": [p.to_dict() for p in self.participants],
            "recordings": [r.to_dict() for r in self.recordings],
            "transcript_uris": self.transcript_uris,
            "sources": self.sources,
            "has_recording": self.has_recording,
        }


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
