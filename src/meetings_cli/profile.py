"""Profile schema + loader for live mode.

One profile YAML drives consent, redaction policy, cost ceilings, insight gating.
Resolution order: $MEETINGS_CLI_PROFILE env var → ~/.config/meetings-cli/profile.yaml
symlink → bundled defaults.yaml.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, EmailStr, Field, ValidationError, field_validator
from rich.console import Console

err = Console(stderr=True)

PROFILE_DIR = Path.home() / ".config" / "meetings-cli"
PROFILES_SUBDIR = PROFILE_DIR / "profiles"
SYMLINK_PATH = PROFILE_DIR / "profile.yaml"
ENV_VAR = "MEETINGS_CLI_PROFILE"
DEFAULTS_FILE = Path(__file__).parent / "defaults.yaml"

AuditState = Literal["untested", "in_audit", "passed", "failed"]
CostProfile = Literal["cheap", "balanced", "cloud-pro"]
ProviderChain = Literal["auto", "ollama_local_only", "gemini_fallback"]
SpeakerPrompt = Literal["auto", "always", "never"]
ConsentMode = Literal["strict", "acknowledged"]
PiiLevel = Literal["standard", "high"]
NotificationSurface = Literal["terminal", "osascript"]
BriefingDensity = Literal["compact", "full"]


class User(BaseModel):
    name: str
    display_name: str
    email: str
    team: str

    @field_validator("email")
    @classmethod
    def _email_shape(cls, v: str) -> str:
        if "@" not in v:
            raise ValueError("email must contain @")
        return v


class Roles(BaseModel):
    primary: str
    also: list[str] = Field(default_factory=list)


class AutomationFocus(BaseModel):
    themes: list[str] = Field(default_factory=list)
    tool_keywords: list[str] = Field(default_factory=list)
    process_keywords: list[str] = Field(default_factory=list)


class InsightFilters(BaseModel):
    enable_briefing: bool = True
    enable_manual_handoff: bool = True
    enable_process_churn: bool = True
    enable_raci_conflict: bool = False
    enable_policy_conflict: bool = False


class AuditStateBlock(BaseModel):
    briefing: AuditState = "passed"
    manual_handoff: AuditState = "untested"
    process_churn: AuditState = "untested"
    raci_conflict: AuditState = "untested"
    policy_conflict: AuditState = "untested"


class Ux(BaseModel):
    notification_surface: NotificationSurface = "terminal"
    speaker_prompt: SpeakerPrompt = "auto"
    briefing_density: BriefingDensity = "full"
    rate_limit_per_meeting: int = 5
    cooldown_seconds_per_entity: int = 600


class Privacy(BaseModel):
    pii_redaction: PiiLevel = "high"
    cloud_stt_allowed: bool = False
    cloud_llm_allowed: bool = False
    allowed_llm_providers: list[str] = Field(default_factory=lambda: ["ollama"])
    audit_log: bool = True
    consent_required: ConsentMode = "strict"
    organization_allowlist: list[str] = Field(default_factory=list)
    organization_denylist: list[str] = Field(default_factory=list)

    @field_validator("audit_log")
    @classmethod
    def _audit_log_locked(cls, v: bool) -> bool:
        if not v:
            raise ValueError("audit_log cannot be disabled (tamper-evident requirement)")
        return v


class Cost(BaseModel):
    cost_profile: CostProfile = "cheap"
    insight_cadence_seconds: int = 180
    max_tokens_per_cycle: int = 2048
    cycle_wall_timeout_seconds: int = 15
    provider_chain_override: ProviderChain = "auto"
    cpu_threads_whisper: int = 6
    ram_soft_cap_gb: int = 4
    ram_hard_cap_gb: int = 6
    disk_audio_cap_mb: int = 500


class Audio(BaseModel):
    capture_device_id: int | None = None
    capture_device_name: str | None = None


class Profile(BaseModel):
    user: User
    roles: Roles
    automation_focus: AutomationFocus = Field(default_factory=AutomationFocus)
    insight_filters: InsightFilters = Field(default_factory=InsightFilters)
    audit_state: AuditStateBlock = Field(default_factory=AuditStateBlock)
    ux: Ux = Field(default_factory=Ux)
    privacy: Privacy = Field(default_factory=Privacy)
    cost: Cost = Field(default_factory=Cost)
    audio: Audio = Field(default_factory=Audio)
    boost_weights: dict[str, float] = Field(default_factory=dict)

    def can_promote_to_med(self, insight_kind: str) -> bool:
        state = getattr(self.audit_state, insight_kind, None)
        return state == "passed"


class ProfileError(Exception):
    pass


def _profile_path_for_name(name: str) -> Path:
    return PROFILES_SUBDIR / f"{name}.yaml"


def resolve_profile_path() -> Path:
    """Resolution: env var > symlink > defaults."""
    env_name = os.environ.get(ENV_VAR)
    if env_name:
        p = _profile_path_for_name(env_name)
        if not p.exists():
            raise ProfileError(f"profile '{env_name}' from {ENV_VAR} not found at {p}")
        return p
    if SYMLINK_PATH.exists():
        return SYMLINK_PATH.resolve()
    return DEFAULTS_FILE


def load_profile(path: Path | None = None) -> Profile:
    p = path or resolve_profile_path()
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError as e:
        raise ProfileError(f"profile not found: {p}") from e
    try:
        raw = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        if mark is not None:
            raise ProfileError(
                f"YAML parse error at {p}:{mark.line + 1}:{mark.column + 1} — {e.problem}"
            ) from e
        raise ProfileError(f"YAML parse error at {p}: {e}") from e
    try:
        return Profile.model_validate(raw)
    except ValidationError as e:
        msg = format_validation_error(p, e)
        raise ProfileError(msg) from e


def format_validation_error(p: Path, e: ValidationError) -> str:
    lines = [f"profile validation failed: {p}"]
    for err_item in e.errors():
        loc = ".".join(str(x) for x in err_item["loc"])
        lines.append(f"  - {loc}: {err_item['msg']}")
    return "\n".join(lines)


def list_profiles() -> list[str]:
    if not PROFILES_SUBDIR.exists():
        return []
    return sorted(p.stem for p in PROFILES_SUBDIR.glob("*.yaml"))


def current_profile_name() -> str | None:
    env_name = os.environ.get(ENV_VAR)
    if env_name:
        return env_name
    if SYMLINK_PATH.is_symlink():
        target = SYMLINK_PATH.readlink()
        return target.stem
    if SYMLINK_PATH.exists():
        return SYMLINK_PATH.stem
    return None


def switch_profile(name: str) -> Path:
    target = _profile_path_for_name(name)
    if not target.exists():
        raise ProfileError(f"profile '{name}' not found at {target}")
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SYMLINK_PATH.with_suffix(".yaml.tmp")
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    os.symlink(target, tmp)
    os.replace(tmp, SYMLINK_PATH)
    return target


def init_default_profile(name: str = "default", display_name: str = "", email: str = "",
                         team: str = "ops") -> Path:
    PROFILES_SUBDIR.mkdir(parents=True, exist_ok=True)
    target = _profile_path_for_name(name)
    if target.exists():
        raise ProfileError(f"profile '{name}' already exists at {target}")
    defaults_text = DEFAULTS_FILE.read_text(encoding="utf-8")
    raw = yaml.safe_load(defaults_text) or {}
    raw.setdefault("user", {})
    raw["user"]["name"] = name
    raw["user"]["display_name"] = display_name or name
    raw["user"]["email"] = email or f"{name}@example.com"
    raw["user"]["team"] = team
    target.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    if not SYMLINK_PATH.exists():
        switch_profile(name)
    return target
