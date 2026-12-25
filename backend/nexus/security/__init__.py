"""Security primitives: local auth, encrypted secrets, redaction, rate limiting, prompt guard."""

from nexus.security.auth import get_or_create_api_token, require_auth, verify_token_value
from nexus.security.prompt_guard import (
    detect_prompt_injection,
    sanitize_external_text,
    wrap_untrusted_data,
)
from nexus.security.rate_limit import SlidingWindowRateLimiter
from nexus.security.secrets import SecretStore, mask_secret, redact_dict

__all__ = [
    "SecretStore",
    "SlidingWindowRateLimiter",
    "detect_prompt_injection",
    "get_or_create_api_token",
    "mask_secret",
    "redact_dict",
    "require_auth",
    "sanitize_external_text",
    "verify_token_value",
    "wrap_untrusted_data",
]
