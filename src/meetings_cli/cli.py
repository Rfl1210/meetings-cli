"""CLI entrypoint."""
from __future__ import annotations

import json
import re
import sys
import webbrowser
from datetime import datetime, timedelta, timezone

import click
from rich.console import Console
from rich.table import Table

from . import analyze as analyze_mod
from . import auth as auth_mod
from . import transcribe as transcribe_mod
from .merge import merge
from .models import Meeting
from .sources import calendar as cal_src
from .sources import drive as drive_src
from .sources import meet as meet_src

console = Console()
err = Console(stderr=True)

DURATION_RE = re.compile(r"^(\d+)([dhm])$")


def parse_since(spec: str) -> datetime:
    """Parse '7d' / '24h' / '30m' / ISO into a UTC datetime."""
    m = DURATION_RE.match(spec.strip())
    now = datetime.now(timezone.utc)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        delta = {"d": timedelta(days=n), "h": timedelta(hours=n), "m": timedelta(minutes=n)}[unit]
        return now - delta
    try:
        dt = datetime.fromisoformat(spec.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError as e:
        raise click.BadParameter(f"--since must be '7d', '24h', '30m' or ISO datetime: {e}")


def _collect(creds, time_min: datetime, time_max: datetime,
             include_meet: bool, include_calendar: bool, include_drive: bool,
             only_with_recording: bool) -> list[Meeting]:
    all_mtgs: list[Meeting] = []

    if include_calendar:
        try:
            all_mtgs.extend(cal_src.list_meetings(creds, time_min, time_max))
        except Exception as e:
            err.print(f"[yellow]calendar source failed: {e}[/yellow]")

    if include_meet:
        try:
            all_mtgs.extend(meet_src.list_meetings(creds, time_min, time_max))
        except Exception as e:
            err.print(f"[yellow]meet source failed: {e}[/yellow]")

    if include_drive:
        try:
            all_mtgs.extend(drive_src.list_meetings(creds, time_min, time_max))
        except Exception as e:
            err.print(f"[yellow]drive source failed: {e}[/yellow]")

    merged = merge(all_mtgs)
    if only_with_recording:
        merged = [m for m in merged if m.has_recording]
    return merged


@click.group()
@click.version_option()
def cli():
    """List/open Google Meet recordings across Meet API, Calendar, Drive."""


@cli.command()
def auth():
    """Run OAuth flow, cache token. Idempotent."""
    creds = auth_mod.load_credentials(interactive=True)
    err.print(f"[green]OK[/green] token cached. valid={creds.valid} expires={creds.expiry}")


@cli.command()
def logout():
    """Delete cached token."""
    auth_mod.revoke()
    err.print("[green]token removed[/green]")


@cli.command(name="list")
@click.option("--since", default="7d", help="duration (7d/24h/30m) or ISO datetime")
@click.option("--until", default=None, help="ISO datetime, defaults to now")
@click.option("--source", multiple=True,
              type=click.Choice(["meet", "calendar", "drive", "all"]),
              default=("all",))
@click.option("--with-recording/--all", default=True,
              help="filter to meetings that have a recording (default true)")
@click.option("--pretty", is_flag=True, help="human table instead of JSON")
def list_cmd(since, until, source, with_recording, pretty):
    """List meetings between --since and --until."""
    creds = auth_mod.load_credentials(interactive=False)
    time_min = parse_since(since)
    time_max = parse_since(until) if until else datetime.now(timezone.utc)

    src_set = set(source)
    use_all = "all" in src_set
    meetings = _collect(
        creds, time_min, time_max,
        include_meet=use_all or "meet" in src_set,
        include_calendar=use_all or "calendar" in src_set,
        include_drive=use_all or "drive" in src_set,
        only_with_recording=with_recording,
    )

    if pretty:
        _render_table(meetings)
    else:
        click.echo(json.dumps([m.to_dict() for m in meetings], indent=2, ensure_ascii=False))


@cli.command()
@click.argument("meeting_id")
@click.option("--since", default="90d")
@click.option("--pretty", is_flag=True)
def get(meeting_id, since, pretty):
    """Get details for a single meeting by id (meet code or calendar event id)."""
    creds = auth_mod.load_credentials(interactive=False)
    time_min = parse_since(since)
    time_max = datetime.now(timezone.utc)
    meetings = _collect(creds, time_min, time_max,
                        include_meet=True, include_calendar=True, include_drive=True,
                        only_with_recording=False)
    match = next((m for m in meetings if m.id == meeting_id or m.meet_code == meeting_id), None)
    if not match:
        err.print(f"[red]not found:[/red] {meeting_id}")
        sys.exit(1)
    if pretty:
        _render_detail(match)
    else:
        click.echo(json.dumps(match.to_dict(), indent=2, ensure_ascii=False))


@cli.command(name="open")
@click.argument("meeting_id")
@click.option("--since", default="90d")
def open_cmd(meeting_id, since):
    """Open recording in browser."""
    creds = auth_mod.load_credentials(interactive=False)
    time_min = parse_since(since)
    time_max = datetime.now(timezone.utc)
    meetings = _collect(creds, time_min, time_max, True, True, True, only_with_recording=False)
    match = next((m for m in meetings if m.id == meeting_id or m.meet_code == meeting_id), None)
    if not match:
        err.print(f"[red]not found:[/red] {meeting_id}")
        sys.exit(1)
    if not match.recordings:
        err.print(f"[red]no recording for[/red] {meeting_id}")
        sys.exit(1)
    rec = match.recordings[0]
    url = rec.drive_url or rec.export_uri or (
        f"https://drive.google.com/file/d/{rec.drive_file_id}/view" if rec.drive_file_id else None
    )
    if not url:
        err.print(f"[red]no URL available[/red]")
        sys.exit(1)
    err.print(f"opening: {url}")
    webbrowser.open(url)


@cli.command()
@click.argument("meeting_id")
@click.option("--since", default="90d")
def transcript(meeting_id, since):
    """Print transcript URIs (Google Doc links) for the meeting."""
    creds = auth_mod.load_credentials(interactive=False)
    time_min = parse_since(since)
    time_max = datetime.now(timezone.utc)
    meetings = _collect(creds, time_min, time_max, True, True, True, only_with_recording=False)
    match = next((m for m in meetings if m.id == meeting_id or m.meet_code == meeting_id), None)
    if not match:
        err.print(f"[red]not found:[/red] {meeting_id}")
        sys.exit(1)
    if not match.transcript_uris:
        err.print(f"[yellow]no transcripts available[/yellow]")
        sys.exit(2)
    for uri in match.transcript_uris:
        click.echo(uri)


@cli.command()
@click.argument("meeting_id")
@click.option("--since", default="365d")
@click.option("--language", default="auto", help="whisper language code or 'auto'")
@click.option("--force", is_flag=True, help="re-transcribe even if cached")
@click.option("--recording-index", type=int, default=0, help="which recording if multiple")
@click.option("--all-recordings", is_flag=True, help="transcribe every recording for this meeting id")
@click.option("--tag", default=None, help="custom cache tag for single transcribe")
def transcribe(meeting_id, since, language, force, recording_index, all_recordings, tag):
    """Transcribe a meeting's recording locally with whisper.cpp. Prints transcript path."""
    creds = auth_mod.load_credentials(interactive=False)
    time_min = parse_since(since)
    time_max = datetime.now(timezone.utc)
    meetings = _collect(creds, time_min, time_max, True, True, True, only_with_recording=False)
    match = next((m for m in meetings if m.id == meeting_id or m.meet_code == meeting_id), None)
    if not match:
        err.print(f"[red]not found:[/red] {meeting_id}")
        sys.exit(1)
    if not match.recordings:
        err.print(f"[red]no recording for[/red] {meeting_id}")
        sys.exit(1)
    targets = match.recordings if all_recordings else [match.recordings[recording_index]]
    if not all_recordings and recording_index >= len(match.recordings):
        err.print(f"[red]recording-index {recording_index} out of range (have {len(match.recordings)})[/red]")
        sys.exit(1)

    outputs = []
    for i, rec in enumerate(targets):
        if not rec.drive_file_id:
            err.print(f"[yellow]skip rec {i}: no drive_file_id[/yellow]")
            continue
        rec_tag = tag
        if all_recordings or not tag:
            # derive a per-recording tag: date from title or created_time
            rec_tag = _date_tag(rec) or rec.drive_file_id
        err.print(f"[cyan]transcribing[/cyan] {meeting_id} rec {i+1}/{len(targets)} tag={rec_tag}")
        path = transcribe_mod.transcribe_recording(
            creds, meeting_id, rec.drive_file_id, rec.mime_type,
            language=language, force=force, tag=rec_tag,
        )
        err.print(f"[green]done[/green] {path}")
        outputs.append(str(path))

    for p in outputs:
        click.echo(p)


def _date_tag(rec) -> str | None:
    """Pull YYYY-MM-DD from recording title or created_time."""
    import re
    if rec.title:
        m = re.search(r"(\d{4})[/-](\d{2})[/-](\d{2})", rec.title)
        if m:
            return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    if rec.created_time:
        return rec.created_time[:10]
    return None


@cli.command(name="extract")
@click.argument("meeting_id")
@click.option("--since", default="365d")
@click.option("--method", type=click.Choice(["scene", "interval"]), default="scene")
@click.option("--interval", type=int, default=30)
@click.option("--scene-threshold", type=float, default=0.3)
@click.option("--min-gap", type=float, default=5.0)
@click.option("--max-frames", type=int, default=200)
@click.option("--no-transcript", is_flag=True, help="skip transcription step")
@click.option("--language", default="auto", help="whisper language code or 'auto'")
@click.option("--recording-index", type=int, default=0)
@click.option("--force", is_flag=True)
@click.option("--tag", default=None)
def extract_cmd(meeting_id, since, method, interval, scene_threshold, min_gap,
                max_frames, no_transcript, language, recording_index, force, tag):
    """Extract frames + transcript from a meeting recording. NO API call.

    Outputs a markdown index file listing every extracted frame (with timestamp
    + absolute path) plus the transcript. Intended for downstream analysis by
    a coding agent (Claude Code) that can Read both the index and the images.
    """
    creds = auth_mod.load_credentials(interactive=False)
    time_min = parse_since(since)
    time_max = datetime.now(timezone.utc)
    meetings = _collect(creds, time_min, time_max, True, True, True, only_with_recording=False)
    match = next((m for m in meetings if m.id == meeting_id or m.meet_code == meeting_id), None)
    if not match:
        err.print(f"[red]not found:[/red] {meeting_id}")
        sys.exit(1)
    if not match.recordings or recording_index >= len(match.recordings):
        err.print(f"[red]no recording[/red]")
        sys.exit(1)
    rec = match.recordings[recording_index]
    if not rec.drive_file_id:
        err.print(f"[red]recording has no drive_file_id[/red]")
        sys.exit(1)

    rec_tag = tag or _date_tag(rec) or rec.drive_file_id
    err.print(f"[cyan]extracting[/cyan] {meeting_id} method={method}")

    index_path, frames, transcript_path = analyze_mod.extract_video(
        creds, meeting_id, rec.drive_file_id, rec.mime_type,
        method=method, interval=interval, threshold=scene_threshold,
        min_gap=min_gap, max_frames=max_frames,
        tag=rec_tag, title=match.title or meeting_id,
        transcribe=not no_transcript, language=language,
    )
    err.print(f"[green]done[/green] {len(frames)} frames → {index_path}")
    if transcript_path:
        err.print(f"[green]transcript[/green] {transcript_path}")
    click.echo(str(index_path))


@cli.command()
@click.option("--since", default="30d")
@click.option("--until", default=None)
@click.option("--with-recording/--all", default=True)
def report(since, until, with_recording):
    """Dump merged JSON intended for an LLM to summarize."""
    creds = auth_mod.load_credentials(interactive=False)
    time_min = parse_since(since)
    time_max = parse_since(until) if until else datetime.now(timezone.utc)
    meetings = _collect(creds, time_min, time_max, True, True, True, only_with_recording=with_recording)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "range": {"since": time_min.isoformat(), "until": time_max.isoformat()},
        "count": len(meetings),
        "meetings": [m.to_dict() for m in meetings],
    }
    click.echo(json.dumps(payload, indent=2, ensure_ascii=False))


def _render_table(meetings: list[Meeting]):
    t = Table(show_lines=False)
    t.add_column("id", overflow="fold")
    t.add_column("start")
    t.add_column("title", overflow="fold")
    t.add_column("rec")
    t.add_column("sources")
    for m in meetings:
        t.add_row(
            m.id,
            (m.start_time or "")[:19],
            (m.title or "")[:60],
            "✓" if m.has_recording else "",
            ",".join(m.sources),
        )
    console.print(t)


def _render_detail(m: Meeting):
    console.print(f"[bold]{m.title or '(untitled)'}[/bold]  id=[cyan]{m.id}[/cyan]")
    console.print(f"  when: {m.start_time} → {m.end_time}")
    console.print(f"  organizer: {m.organizer_email}")
    console.print(f"  sources: {','.join(m.sources)}")
    if m.participants:
        console.print(f"  participants ({len(m.participants)}):")
        for p in m.participants:
            tag = " (me)" if p.is_me else ""
            console.print(f"    - {p.display_name or ''} <{p.email or ''}>{tag}")
    if m.recordings:
        console.print(f"  recordings ({len(m.recordings)}):")
        for r in m.recordings:
            url = r.drive_url or r.export_uri or (f"https://drive.google.com/file/d/{r.drive_file_id}/view" if r.drive_file_id else "")
            console.print(f"    - [{r.source}] {r.title or ''}  {url}")
    if m.transcript_uris:
        console.print(f"  transcripts:")
        for u in m.transcript_uris:
            console.print(f"    - {u}")


if __name__ == "__main__":
    cli()
