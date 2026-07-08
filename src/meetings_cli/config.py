"""Paths + scopes."""
from pathlib import Path

CONFIG_DIR = Path.home() / ".config" / "meetings-cli"
CREDENTIALS_PATH = CONFIG_DIR / "credentials.json"
TOKEN_PATH = CONFIG_DIR / "token.json"

CACHE_DIR = Path.home() / ".cache" / "meetings-cli"
RECORDINGS_DIR = CACHE_DIR / "recordings"
AUDIO_DIR = CACHE_DIR / "audio"
TRANSCRIPTS_DIR = CACHE_DIR / "transcripts"
FRAMES_DIR = CACHE_DIR / "frames"
ANALYSIS_DIR = CACHE_DIR / "analysis"
MODELS_DIR = CACHE_DIR / "models"
WHISPER_MODEL = MODELS_DIR / "ggml-small.bin"
WHISPER_BIN = "whisper-cli"

VISION_FRAME_WIDTH = 1280

LIVE_DIR = CACHE_DIR / "live"
AUDIT_DIR = Path.home() / ".local" / "share" / "meetings-cli" / "audit"

SCOPES = [
    "https://www.googleapis.com/auth/meetings.space.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/calendar.events.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/userinfo.email",
    "openid",
]
