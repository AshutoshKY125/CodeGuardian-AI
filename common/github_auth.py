"""GitHub authentication: GitHub App installation tokens (Phase 10), PAT fallback for local experiments.

App flow: sign a 10-minute JWT with the App private key (RS256) -> exchange it for an installation
access token (valid ~1 hour) -> cache it until 5 minutes before expiry.
"""

from __future__ import annotations

import threading
import time

import httpx

from common.config import get_settings

API = "https://api.github.com"
_lock = threading.Lock()
_cache: dict[str, tuple[str, float]] = {}  # repo -> (token, expires_epoch)


def _app_jwt() -> str:
    import jwt  # PyJWT

    from common.azure_clients import github_private_key

    now = int(time.time())
    payload = {"iat": now - 60, "exp": now + 540, "iss": get_settings().github_app_id}
    return jwt.encode(payload, github_private_key(), algorithm="RS256")


def installation_token(repo: str) -> str:
    """Token scoped to the App installation on `owner/name`."""
    with _lock:
        tok, exp = _cache.get(repo, ("", 0.0))
        if tok and exp - time.time() > 300:
            return tok
        headers = {"Authorization": f"Bearer {_app_jwt()}", "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28"}  # fmt: skip
        with httpx.Client(base_url=API, headers=headers, timeout=20) as c:
            inst = c.get(f"/repos/{repo}/installation")
            inst.raise_for_status()
            r = c.post(f"/app/installations/{inst.json()['id']}/access_tokens")
            r.raise_for_status()
        data = r.json()
        exp_epoch = time.mktime(time.strptime(data["expires_at"], "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
        _cache[repo] = (data["token"], exp_epoch)
        return data["token"]


def token_for(repo: str) -> str:
    """App installation token when the App is configured; otherwise the local-dev PAT."""
    s = get_settings()
    if s.github_app_id and (s.github_private_key or s.github_private_key_path):
        return installation_token(repo)
    if s.github_token:
        return s.github_token.get_secret_value()
    raise RuntimeError("No GitHub credentials: set GITHUB_APP_ID + key (Phase 10) or GITHUB_TOKEN (local)")
