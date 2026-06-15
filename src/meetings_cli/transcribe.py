"""Download recording → extract audio → whisper-cli → cached transcript text."""
from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path

from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

from .config import (
    AUDIO_DIR,
    RECORDINGS_DIR,
    TRANSCRIPTS_DIR,
    WHISPER_BIN,
    WHISPER_MODEL,
)


def download_recording(creds, file_id: str, dest: Path) -> Path:
    """Download a Drive file (video) to dest. Returns dest path."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0:
        return dest

    svc = build("drive", "v3", credentials=creds, cache_discovery=False)
    request = svc.files().get_media(fileId=file_id)

    tmp = dest.with_suffix(dest.suffix + ".part")
    with open(tmp, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request, chunksize=20 * 1024 * 1024)
        done = False
        while not done:
            _, done = downloader.next_chunk()
    tmp.rename(dest)
    return dest


def extract_audio(video: Path, audio: Path) -> Path:
    """Extract 16kHz mono WAV (whisper-cli expects this)."""
    audio.parent.mkdir(parents=True, exist_ok=True)
    if audio.exists() and audio.stat().st_size > 0:
        return audio
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", str(video),
        "-ac", "1", "-ar", "16000",
        "-vn",
        str(audio),
    ]
    subprocess.run(cmd, check=True)
    return audio


def run_whisper(audio: Path, out_dir: Path, language: str = "auto") -> Path:
    """Run whisper-cli, returns path to .txt transcript."""
    if not WHISPER_MODEL.exists():
        raise FileNotFoundError(
            f"Whisper model not found at {WHISPER_MODEL}. "
            "Download e.g. with: "
            f"curl -L -o {WHISPER_MODEL} "
            "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.bin"
        )
    if not shutil.which(WHISPER_BIN):
        raise FileNotFoundError(f"{WHISPER_BIN} not in PATH. Install: brew install whisper-cpp")

    out_dir.mkdir(parents=True, exist_ok=True)
    out_prefix = out_dir / audio.stem
    cmd = [
        WHISPER_BIN,
        "-m", str(WHISPER_MODEL),
        "-f", str(audio),
        "-l", language,
        "-otxt",
        "-of", str(out_prefix),
        "-t", "8",
    ]
    subprocess.run(cmd, check=True)
    txt = out_prefix.with_suffix(".txt")
    if not txt.exists():
        raise RuntimeError(f"whisper-cli didn't produce {txt}")
    return txt


def transcribe_recording(creds, meeting_id: str, file_id: str, mime_type: str | None,
                         language: str = "auto", force: bool = False,
                         tag: str | None = None) -> Path:
    """End-to-end: drive download → ffmpeg → whisper. Returns transcript .txt path.

    `tag` lets multiple recordings under same meeting_id be cached separately
    (e.g. recurring meetings). Defaults to the drive file_id.
    """
    TRANSCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
    suffix = tag or file_id
    base = f"{meeting_id}-{suffix}"
    transcript = TRANSCRIPTS_DIR / f"{base}.txt"
    if transcript.exists() and not force:
        return transcript

    ext = ".mp4"
    if mime_type and "/" in mime_type:
        ext = "." + mime_type.split("/")[-1].split(";")[0]
    video = RECORDINGS_DIR / f"{base}{ext}"
    audio = AUDIO_DIR / f"{base}.wav"

    download_recording(creds, file_id, video)
    extract_audio(video, audio)
    whisper_out = run_whisper(audio, TRANSCRIPTS_DIR, language=language)

    if whisper_out != transcript:
        whisper_out.rename(transcript)
    return transcript
