"""Drive source: 'Meet Recordings' folder."""
from __future__ import annotations

from datetime import datetime
from typing import Iterator

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from ..models import Meeting, Recording, extract_meet_code


def _service(creds):
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def _find_recordings_folder_id(svc) -> str | None:
    """Locate the 'Meet Recordings' folder in user's My Drive."""
    resp = svc.files().list(
        q=(
            "mimeType='application/vnd.google-apps.folder' "
            "and name='Meet Recordings' and trashed=false"
        ),
        spaces="drive",
        fields="files(id,name)",
        pageSize=10,
    ).execute()
    files = resp.get("files", [])
    return files[0]["id"] if files else None


def list_meetings(creds, time_min: datetime, time_max: datetime) -> Iterator[Meeting]:
    """List recordings in Meet Recordings folder, each becomes a Meeting stub."""
    svc = _service(creds)
    folder_id = _find_recordings_folder_id(svc)
    if not folder_id:
        return

    iso_min = time_min.strftime("%Y-%m-%dT%H:%M:%S")
    iso_max = time_max.strftime("%Y-%m-%dT%H:%M:%S")

    q = (
        f"'{folder_id}' in parents and trashed=false "
        f"and createdTime >= '{iso_min}' and createdTime <= '{iso_max}'"
    )

    page = None
    while True:
        try:
            resp = svc.files().list(
                q=q,
                fields="nextPageToken,files(id,name,mimeType,size,createdTime,webViewLink,owners(emailAddress,displayName))",
                pageToken=page,
                pageSize=100,
                orderBy="createdTime desc",
            ).execute()
        except HttpError as e:
            raise RuntimeError(f"Drive list failed: {e}") from e

        for f in resp.get("files", []):
            yield _file_to_meeting(f)

        page = resp.get("nextPageToken")
        if not page:
            break


def _file_to_meeting(f: dict) -> Meeting:
    name = f.get("name", "")
    meet_code = extract_meet_code(name)
    owner = (f.get("owners") or [{}])[0]
    rec = Recording(
        source="drive",
        title=name,
        drive_file_id=f.get("id"),
        drive_url=f.get("webViewLink"),
        mime_type=f.get("mimeType"),
        size_bytes=int(f["size"]) if f.get("size") else None,
        created_time=f.get("createdTime"),
    )
    return Meeting(
        meet_code=meet_code,
        title=name,
        start_time=f.get("createdTime"),
        organizer_email=owner.get("emailAddress"),
        recordings=[rec],
        sources=["drive"],
    )
