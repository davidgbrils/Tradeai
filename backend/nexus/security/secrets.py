"""Fernet-encrypted backend secret store and recursive log/API secret redaction."""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr

from nexus.config import get_settings

_SENSITIVE_KEY_RE = re.compile(
    r"(api[_-]?key|password|passwd|secret|token|authorization|cookie|private[_-]?key|credential|mt5[_-]?pass)",
    re.IGNORECASE,
)
_INLINE_SECRET_RES = (
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}", re.IGNORECASE),
    re.compile(r"\b(sk-[A-Za-z0-9_\-]{12,})\b"),
)
_REDACTED = "[REDACTED]"


def mask_secret(value: str | SecretStr | None) -> str:
    """Mask a secret string safely without exposing raw credential contents."""
    if value is None:
        return ""
    raw = value.get_secret_value() if isinstance(value, SecretStr) else str(value)
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "***"
    return f"{cleaned[:2]}...{cleaned[-4:]}"


def _redact_string(text: str) -> str:
    result = text
    result = _INLINE_SECRET_RES[0].sub(r"\1[REDACTED]", result)
    result = _INLINE_SECRET_RES[1].sub(_REDACTED, result)
    return result


def redact_dict(data: Any, *, _depth: int = 0) -> Any:
    """Recursively redact secrets from dicts, lists, tuples, and strings."""
    if _depth > 16:
        return _REDACTED
    if isinstance(data, SecretStr):
        return _REDACTED
    if isinstance(data, dict):
        sanitized: dict[Any, Any] = {}
        for key, value in data.items():
            key_str = str(key)
            if _SENSITIVE_KEY_RE.search(key_str) and not key_str.endswith("_configured"):
                sanitized[key] = _REDACTED if value not in (None, "") else value
            else:
                sanitized[key] = redact_dict(value, _depth=_depth + 1)
        return sanitized
    if isinstance(data, list):
        return [redact_dict(item, _depth=_depth + 1) for item in data]
    if isinstance(data, tuple):
        return tuple(redact_dict(item, _depth=_depth + 1) for item in data)
    if isinstance(data, str):
        return _redact_string(data)
    return data


class SecretStore:
    """Local Fernet-encrypted key/value secret store backed by disk files."""

    def __init__(
        self,
        key_path: str | Path | None = None,
        store_path: str | Path | None = None,
    ) -> None:
        settings = get_settings()
        self.key_path = Path(key_path).resolve() if key_path else settings.master_key_path
        self.store_path = (
            Path(store_path).resolve() if store_path else settings.encrypted_secrets_path
        )
        self._lock = threading.RLock()

    def _write_private_bytes(self, path: Path, payload: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise
        os.replace(tmp_path, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def _get_fernet(self) -> Fernet:
        if self.key_path.exists():
            key = self.key_path.read_bytes().strip()
        else:
            key = Fernet.generate_key()
            self._write_private_bytes(self.key_path, key)
        return Fernet(key)

    def _load_all(self) -> dict[str, str]:
        if not self.store_path.exists():
            return {}
        encrypted = self.store_path.read_bytes()
        if not encrypted:
            return {}
        fernet = self._get_fernet()
        try:
            plaintext = fernet.decrypt(encrypted)
        except InvalidToken as exc:
            raise ValueError("Encrypted secret store could not be decrypted with current key.") from exc
        data = json.loads(plaintext.decode("utf-8"))
        if not isinstance(data, dict):
            return {}
        return {str(k): str(v) for k, v in data.items()}

    def _save_all(self, data: dict[str, str]) -> None:
        fernet = self._get_fernet()
        encoded = json.dumps(data, sort_keys=True).encode("utf-8")
        encrypted = fernet.encrypt(encoded)
        self._write_private_bytes(self.store_path, encrypted)

    def set_secret(self, name: str, value: str) -> None:
        key = name.strip()
        if not key:
            raise ValueError("Secret name must not be empty.")
        with self._lock:
            data = self._load_all()
            data[key] = value
            self._save_all(data)

    def get_secret(self, name: str, default: str | None = None) -> str | None:
        with self._lock:
            data = self._load_all()
            return data.get(name.strip(), default)

    def delete_secret(self, name: str) -> bool:
        with self._lock:
            data = self._load_all()
            if name.strip() not in data:
                return False
            del data[name.strip()]
            self._save_all(data)
            return True

    def list_keys(self) -> list[str]:
        with self._lock:
            return sorted(self._load_all().keys())
