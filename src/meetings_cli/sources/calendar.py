"""Google Calendar source: events I attended w/ Meet links + recording attachments."""
from __future__ import annotations

from datetime import datetime
from typing import Iterator

from googleapiclient.discovery import build

from ..models import Meeting, Participant, Recording, extract_meet_code


def _get_user_email(creds) -> str | None:
    try:
        oauth2 = build("oauth2", "v2", credentials=creds, cache_discovery=False)
        info = oauth2.userinfo().get().execute()
        return info.get("email")
    except Exception:
        return None


def list_meetings(creds, time_min: datetime, time_max: datetime) -> Iterator[Meeting]:
    """List calendar events between time_min and time_max where I attended."""
    service = build("calendar", "v3", credentials=creds, cache_discovery=False)
    user_email = _get_user_email(creds)

    page_token = None
    while True:
        resp = service.events().list(
            calendarId="primary",
            timeMin=time_min.isoformat(),
            timeMax=time_max.isoformat(),
            singleEvents=True,
            orderBy="startTime",
            maxResults=250,
            pageToken=page_token,
        ).execute()

        for ev in resp.get("items", []):
            mtg = _event_to_meeting(ev, user_email)
            if mtg:
                yield mtg

        page_token = resp.get("nextPageToken")
        if not page_token:
            break


def _event_to_meeting(ev: dict, user_email: str | None) -> Meeting | None:
    if ev.get("status") == "cancelled":
        return None

    hangout = ev.get("hangoutLink") or ""
    conf = ev.get("conferenceData") or {}
    entry_points = conf.get("entryPoints") or []
    meet_url = hangout
    for ep in entry_points:
        if ep.get("entryPointType") == "video":
            meet_url = ep.get("uri") or meet_url
            break

    meet_code = extract_meet_code(meet_url) or extract_meet_code(conf.get("conferenceId"))

    start = (ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date")
    end = (ev.get("end") or {}).get("dateTime") or (ev.get("end") or {}).get("date")

    organizer = (ev.get("organizer") or {}).get("email")
    participants: list[Participant] = []
    for att in ev.get("attendees") or []:
        if att.get("resource"):
            continue
        email = att.get("email")
        participants.append(
            Participant(
                email=email,
                display_name=att.get("displayName"),
                is_me=bool(user_email and email == user_email),
            )
        )

    recordings: list[Recording] = []
    for att in ev.get("attachments") or []:
        mime = att.get("mimeType") or ""
        title = att.get("title") or ""
        file_url = att.get("fileUrl")
        file_id = att.get("fileId")
        if mime.startswith("video/") or "Recording" in title or "recording" in title.lower():
            recordings.append(
                Recording(
                    source="calendar",
                    title=title,
                    drive_file_id=file_id,
                    drive_url=file_url,
                    mime_type=mime,
                )
            )

    return Meeting(
        meet_code=meet_code,
        title=ev.get("summary"),
        start_time=start,
        end_time=end,
        organizer_email=organizer,
        calendar_event_id=ev.get("id"),
        calendar_event_url=ev.get("htmlLink"),
        participants=participants,
        recordings=recordings,
        sources=["calendar"],
    )
