"""Video → frame extraction + transcript → markdown index.

NO AI calls. The CLI is pure extraction: ffmpeg for frames, whisper for audio.
Downstream consumers (Claude Code, Claude Desktop via MCP, humans) read the
markdown index and the referenced images/transcript to do the actual analysis.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import (
    ANALYSIS_DIR,
    FRAMES_DIR,
    RECORDINGS_DIR,
    VISION_FRAME_WIDTH,
)
from .transcribe import download_recording, transcribe_recording


@dataclass
class Frame:
    timestamp: float
    path: Path


def _fmt_ts(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def extract_frames_scene(video: Path, frames_dir: Path,
                         threshold: float = 0.3, min_gap: float = 5.0,
                         max_frames: int = 200) -> list[Frame]:
    """Extract frames at scene changes via ffmpeg select=gt(scene,T).

    Single ffmpeg pass: detect scene changes, write JPEGs + metadata.txt.
    Returns frames spaced at least `min_gap` seconds apart, capped at max_frames.
    """
    if not shutil.which("ffmpeg"):
        raise FileNotFoundError("ffmpeg not in PATH. Install: brew install ffmpeg")

    frames_dir.mkdir(parents=True, exist_ok=True)
    metadata_path = frames_dir / "metadata.txt"
    for old in frames_dir.glob("frame_*.jpg"):
        old.unlink()
    if metadata_path.exists():
        metadata_path.unlink()

    vf = (
        f"select='gt(scene,{threshold})',"
        f"metadata=print:file={metadata_path},"
        f"scale={VISION_FRAME_WIDTH}:-2"
    )
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", str(video),
        "-vf", vf,
        "-vsync", "vfr",
        "-q:v", "5",
        str(frames_dir / "frame_%04d.jpg"),
    ]
    subprocess.run(cmd, check=True)

    timestamps: list[float] = []
    if metadata_path.exists():
        with open(metadata_path) as f:
            for line in f:
                m = re.search(r"pts_time:([\d.]+)", line)
                if m:
                    timestamps.append(float(m.group(1)))

    frame_paths = sorted(frames_dir.glob("frame_*.jpg"))
    pairs = list(zip(timestamps, frame_paths))

    kept: list[Frame] = []
    last_ts = -min_gap
    break_idx: int | None = None
    for idx, (ts, p) in enumerate(pairs):
        if ts - last_ts >= min_gap:
            kept.append(Frame(timestamp=ts, path=p))
            last_ts = ts
        else:
            p.unlink(missing_ok=True)
        if len(kept) >= max_frames:
            break_idx = idx + 1
            break
    if break_idx is not None:
        for ts, p in pairs[break_idx:]:
            p.unlink(missing_ok=True)
    return kept


def extract_frames_interval(video: Path, frames_dir: Path,
                            interval: int = 30, max_frames: int = 200) -> list[Frame]:
    """One frame every `interval` seconds. Predictable cadence."""
    if not shutil.which("ffmpeg"):
        raise FileNotFoundError("ffmpeg not in PATH. Install: brew install ffmpeg")

    frames_dir.mkdir(parents=True, exist_ok=True)
    for old in frames_dir.glob("frame_*.jpg"):
        old.unlink()

    vf = f"fps=1/{interval},scale={VISION_FRAME_WIDTH}:-2"
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", str(video),
        "-vf", vf,
        "-vsync", "vfr",
        "-q:v", "5",
        str(frames_dir / "frame_%04d.jpg"),
    ]
    subprocess.run(cmd, check=True)

    paths = sorted(frames_dir.glob("frame_*.jpg"))[:max_frames]
    return [Frame(timestamp=float(i * interval), path=p) for i, p in enumerate(paths)]


def extract_frames_at_timestamps(video: Path, frames_dir: Path,
                                 timestamps: list[float]) -> list[Frame]:
    """Extract specific timestamps. Use when caller already knows the moments
    (e.g. derived from transcript chapter markers or external input)."""
    if not shutil.which("ffmpeg"):
        raise FileNotFoundError("ffmpeg not in PATH. Install: brew install ffmpeg")

    frames_dir.mkdir(parents=True, exist_ok=True)
    for old in frames_dir.glob("frame_*.jpg"):
        old.unlink()

    frames: list[Frame] = []
    for i, ts in enumerate(timestamps):
        out = frames_dir / f"frame_{i + 1:04d}.jpg"
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-ss", str(ts),
            "-i", str(video),
            "-frames:v", "1",
            "-vf", f"scale={VISION_FRAME_WIDTH}:-2",
            "-q:v", "5",
            str(out),
        ]
        subprocess.run(cmd, check=True)
        if out.exists():
            frames.append(Frame(timestamp=ts, path=out))
    return frames


def render_index_markdown(meeting_id: str, meeting_title: str,
                          frames: list[Frame],
                          transcript_path: Path | None,
                          method: str) -> str:
    """Markdown index: timeline of frame paths + inlined transcript.

    Designed to be the single artifact a downstream agent reads. Each frame is
    listed as `[mm:ss] <absolute path>`; the agent can Read the index for the
    timeline and the transcript, then Read individual frame paths as needed.
    """
    lines = [
        f"# Meeting Extraction — {meeting_title}",
        "",
        f"- Meeting ID: `{meeting_id}`",
        f"- Frames extracted: {len(frames)}",
        f"- Extraction method: {method}",
    ]
    if transcript_path and transcript_path.exists():
        lines.append(f"- Transcript file: `{transcript_path}`")
    lines += ["", "## Visual Timeline", ""]
    for fr in frames:
        lines.append(f"- **[{_fmt_ts(fr.timestamp)}]** `{fr.path}`")
    lines.append("")
    if transcript_path and transcript_path.exists():
        lines += ["## Transcript", "", "```", transcript_path.read_text().strip(), "```", ""]
    return "\n".join(lines)


def extract_video(creds, meeting_id: str, file_id: str, mime_type: str | None,
                  *, method: str = "scene", interval: int = 30,
                  threshold: float = 0.3, min_gap: float = 5.0,
                  max_frames: int = 200,
                  tag: str | None = None,
                  title: str = "",
                  transcribe: bool = True,
                  language: str = "auto") -> tuple[Path, list[Frame], Path | None]:
    """End-to-end extraction: download → frames + transcript → markdown index.

    Returns (index_markdown_path, frames, transcript_path).
    """
    ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)
    suffix = tag or file_id
    base = f"{meeting_id}-{suffix}"
    index_path = ANALYSIS_DIR / f"{base}-index.md"

    ext = ".mp4"
    if mime_type and "/" in mime_type:
        ext = "." + mime_type.split("/")[-1].split(";")[0]
    video = RECORDINGS_DIR / f"{base}{ext}"
    frames_dir = FRAMES_DIR / base

    download_recording(creds, file_id, video)

    transcript_path: Path | None = None
    if transcribe:
        transcript_path = transcribe_recording(
            creds, meeting_id, file_id, mime_type,
            language=language, force=False, tag=tag,
        )

    if method == "scene":
        frames = extract_frames_scene(video, frames_dir, threshold=threshold,
                                      min_gap=min_gap, max_frames=max_frames)
    elif method == "interval":
        frames = extract_frames_interval(video, frames_dir, interval=interval,
                                         max_frames=max_frames)
    else:
        raise ValueError(f"unknown method: {method}")

    md = render_index_markdown(meeting_id, title or meeting_id, frames,
                               transcript_path, method=method)
    index_path.write_text(md)
    return index_path, frames, transcript_path
