"""OAuth desktop flow + token cache."""
from __future__ import annotations

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from .config import CREDENTIALS_PATH, SCOPES, TOKEN_PATH


def load_credentials(interactive: bool = True) -> Credentials:
    """Load cached creds, refresh if expired, run OAuth flow if missing."""
    creds: Credentials | None = None

    if TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)

    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save(creds)
            return creds
        except Exception:
            creds = None

    if not interactive:
        raise RuntimeError(
            f"No valid credentials. Run `meetings-cli auth` first. "
            f"Expected token at {TOKEN_PATH}."
        )

    if not CREDENTIALS_PATH.exists():
        raise FileNotFoundError(
            f"OAuth client file missing at {CREDENTIALS_PATH}. "
            "Download from GCP Console → Credentials → OAuth client (Desktop) → JSON."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_PATH), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True)
    _save(creds)
    return creds


def _save(creds: Credentials) -> None:
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_PATH.write_text(creds.to_json())
    TOKEN_PATH.chmod(0o600)


def revoke() -> None:
    if TOKEN_PATH.exists():
        TOKEN_PATH.unlink()
