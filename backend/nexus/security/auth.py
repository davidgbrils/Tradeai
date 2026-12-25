"""Local bearer token authentication for state-changing NEXUS endpoints."""

from __future__ import annotations

import os
import secrets
import threading
from pathlib import Path

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from nexus.config import get_settings

_bearer_scheme = HTTPBearer(auto_error=False)
_token_lock = threading.Lock()


def _write_private_file(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    os.replace(tmp_path, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        # Windows ACLs handle permissions separately from POSIX chmod bits.
        pass


def get_or_create_api_token(token_path: Path | None = None) -> str:
    """Return configured NEXUS_API_TOKEN or a persisted local 0600 dev token."""
    settings = get_settings()
    if settings.NEXUS_API_TOKEN is not None:
        env_token = settings.NEXUS_API_TOKEN.get_secret_value().strip()
        if env_token:
            return env_token

    target = token_path if token_path is not None else settings.api_token_path
    with _token_lock:
        if target.exists():
            existing = target.read_text(encoding="utf-8").strip()
            if existing:
                return existing
        generated = secrets.token_urlsafe(32)
        _write_private_file(target, generated)
        return generated


def verify_token_value(candidate: str | None, expected: str | None = None) -> bool:
    """Constant-time comparison for API bearer tokens."""
    if not candidate:
        return False
    secret = expected if expected is not None else get_or_create_api_token()
    return secrets.compare_digest(candidate.strip().encode("utf-8"), secret.encode("utf-8"))


async def require_auth(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> str:
    """FastAPI dependency enforcing Bearer token authentication."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Bearer authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = credentials.credentials
    if not verify_token_value(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    request.state.authenticated = True
    return "local-operator"
