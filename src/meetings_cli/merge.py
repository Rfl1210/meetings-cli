"""Merge meetings across sources by Meet code + time proximity."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Iterable

from .models import Meeting, Participant, Recording, parse_iso


def _sort_key(m: Meeting) -> datetime:
    dt = parse_iso(m.start_time)
    if dt is None:
        return datetime(1970, 1, 1, tzinfo=timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _key(m: Meeting) -> str:
    if m.meet_code:
        return f"code:{m.meet_code}"
    start = parse_iso(m.start_time)
    bucket = start.strftime("%Y%m%dT%H%M") if start else "no-start"
    title = (m.title or "").strip().lower()[:40]
    return f"fuzzy:{bucket}:{title}"


def merge(meetings: Iterable[Meeting]) -> list[Meeting]:
    by_key: dict[str, Meeting] = {}
    code_index: dict[str, str] = {}  # meet_code -> key

    for m in meetings:
        k = _key(m)

        # promote fuzzy key to code key if code appears later
        if m.meet_code and m.meet_code in code_index:
            k = code_index[m.meet_code]
        elif m.meet_code:
            code_index[m.meet_code] = k

        existing = by_key.get(k)
        if existing is None:
            by_key[k] = m
            continue

        _merge_into(existing, m)

    return sorted(by_key.values(), key=_sort_key, reverse=True)


def _merge_into(a: Meeting, b: Meeting) -> None:
    a.meet_code = a.meet_code or b.meet_code
    a.title = a.title or b.title
    a.start_time = a.start_time or b.start_time
    a.end_time = a.end_time or b.end_time
    a.organizer_email = a.organizer_email or b.organizer_email
    a.calendar_event_id = a.calendar_event_id or b.calendar_event_id
    a.calendar_event_url = a.calendar_event_url or b.calendar_event_url
    a.meet_conference_name = a.meet_conference_name or b.meet_conference_name
    a.meet_space_name = a.meet_space_name or b.meet_space_name

    a.participants = _dedup_participants(a.participants + b.participants)
    a.recordings = _dedup_recordings(a.recordings + b.recordings)
    a.transcript_uris = list(dict.fromkeys(a.transcript_uris + b.transcript_uris))
    for s in b.sources:
        if s not in a.sources:
            a.sources.append(s)


def _dedup_participants(ps: list[Participant]) -> list[Participant]:
    seen: dict[str, Participant] = {}
    for p in ps:
        key = (p.email or p.display_name or "").lower()
        if not key:
            continue
        if key in seen:
            existing = seen[key]
            existing.email = existing.email or p.email
            existing.display_name = existing.display_name or p.display_name
            existing.is_me = existing.is_me or p.is_me
        else:
            seen[key] = p
    return list(seen.values())


def _dedup_recordings(rs: list[Recording]) -> list[Recording]:
    seen: dict[str, Recording] = {}
    out: list[Recording] = []
    for r in rs:
        key = r.drive_file_id or r.drive_url or r.export_uri or r.title
        if not key:
            out.append(r)
            continue
        if key in seen:
            existing = seen[key]
            existing.title = existing.title or r.title
            existing.drive_file_id = existing.drive_file_id or r.drive_file_id
            existing.drive_url = existing.drive_url or r.drive_url
            existing.export_uri = existing.export_uri or r.export_uri
            existing.mime_type = existing.mime_type or r.mime_type
            existing.size_bytes = existing.size_bytes or r.size_bytes
            existing.created_time = existing.created_time or r.created_time
        else:
            seen[key] = r
            out.append(r)
    return out
