"""Session tokens (auth A1): 32 random bytes, URL-safe; only their sha256 (hex) is ever stored.

A token and its hash are private: never in a log line or a metric (docs/observability.md, "Privacy rules").
"""
import hashlib
import secrets


def new_token() -> str:
    """A fresh session token: 32 random bytes, base64url without padding (43 characters)."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """The value stored in auth_sessions.token_hash: sha256 of the token, 64 hex characters."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
