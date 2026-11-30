"""Opaque device tokens: ``vrt_`` + 256 random bits (base64url). Stored as SHA-256."""

import hashlib
import re
import secrets

TOKEN_PREFIX = "vrt_"  # noqa: S105 - public prefix, not a secret
_TOKEN_RE = re.compile(r"^vrt_[A-Za-z0-9_-]{43}$")


def new_device_token() -> tuple[str, bytes]:
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    return token, hash_token(token)


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def is_well_formed(token: str) -> bool:
    return bool(_TOKEN_RE.match(token))


def display_prefix(token: str) -> str:
    """First characters, safe to show in device lists."""
    return token[: len(TOKEN_PREFIX) + 6]
