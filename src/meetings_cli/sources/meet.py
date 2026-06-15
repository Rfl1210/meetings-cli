"""Google Meet API source: conferenceRecords + recordings + participants + transcripts."""
from __future__ import annotations

from datetime import datetime
from typing import Iterator

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from ..models import Meeting, Participant, Recording, extract_meet_code


def _service(creds):
    return build("meet", "v2", credentials=creds, cache_discovery=False)


def list_meetings(creds, time_min: datetime, time_max: datetime) -> Iterator[Meeting]:
    """List conferenceRecords I participated in."""
    svc = _service(creds)

    filter_str = f'start_time>="{time_min.strftime("%Y-%m-%dT%H:%M:%SZ")}"'
    page_token = None
    while True:
        try:
            resp = svc.conferenceRecords().list(
                filter=filter_str,
                pageSize=50,
                pageToken=page_token,
            ).execute()
        except HttpError as e:
            raise RuntimeError(f"Meet API list failed: {e}") from e

        for rec in resp.get("conferenceRecords", []):
            mtg = _conference_to_meeting(svc, rec, time_max)
            if mtg:
                yield mtg

        page_token = resp.get("nextPageToken")
        if not page_token:
            break


def _conference_to_meeting(svc, rec: dict, time_max: datetime) -> Meeting | None:
    start = rec.get("startTime")
    end = rec.get("endTime")
    if start:
        start_dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
        if start_dt > time_max:
            return None

    conference_name = rec.get("name")  # "conferenceRecords/XYZ"
    space_name = rec.get("space")  # "spaces/XYZ"

    meet_code: str | None = None
    if space_name:
        try:
            space = svc.spaces().get(name=space_name).execute()
            meet_uri = space.get("meetingUri", "")
            meet_code = extract_meet_code(meet_uri)
        except HttpError:
            pass

    participants: list[Participant] = []
    try:
        page = None
        while True:
            presp = svc.conferenceRecords().participants().list(
                parent=conference_name, pageToken=page
            ).execute()
            for p in presp.get("participants", []):
                user = p.get("signedinUser") or {}
                anon = p.get("anonymousUser") or {}
                phone = p.get("phoneUser") or {}
                participants.append(
                    Participant(
                        email=user.get("user"),  # email-shaped resource name fallback
                        display_name=user.get("displayName") or anon.get("displayName") or phone.get("displayName"),
                    )
                )
            page = presp.get("nextPageToken")
            if not page:
                break
    except HttpError:
        pass

    recordings: list[Recording] = []
    try:
        page = None
        while True:
            rresp = svc.conferenceRecords().recordings().list(
                parent=conference_name, pageToken=page
            ).execute()
            for r in rresp.get("recordings", []):
                drive_dest = r.get("driveDestination") or {}
                recordings.append(
                    Recording(
                        source="meet",
                        drive_file_id=drive_dest.get("file"),
                        export_uri=drive_dest.get("exportUri"),
                        created_time=r.get("startTime"),
                    )
                )
            page = rresp.get("nextPageToken")
            if not page:
                break
    except HttpError:
        pass

    transcript_uris: list[str] = []
    try:
        page = None
        while True:
            tresp = svc.conferenceRecords().transcripts().list(
                parent=conference_name, pageToken=page
            ).execute()
            for t in tresp.get("transcripts", []):
                dest = t.get("docsDestination") or {}
                uri = dest.get("exportUri")
                if uri:
                    transcript_uris.append(uri)
            page = tresp.get("nextPageToken")
            if not page:
                break
    except HttpError:
        pass

    return Meeting(
        meet_code=meet_code,
        start_time=start,
        end_time=end,
        meet_conference_name=conference_name,
        meet_space_name=space_name,
        participants=participants,
        recordings=recordings,
        transcript_uris=transcript_uris,
        sources=["meet"],
    )


def get_transcript_entries(creds, conference_name: str, transcript_id: str) -> list[dict]:
    """Fetch transcript entries (speaker + text) for a transcript."""
    svc = _service(creds)
    entries: list[dict] = []
    page = None
    parent = f"{conference_name}/transcripts/{transcript_id}"
    while True:
        resp = svc.conferenceRecords().transcripts().entries().list(
            parent=parent, pageToken=page
        ).execute()
        entries.extend(resp.get("transcriptEntries", []))
        page = resp.get("nextPageToken")
        if not page:
            break
    return entries
