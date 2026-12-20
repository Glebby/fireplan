from __future__ import annotations

import hashlib
import secrets


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def new_session_token() -> tuple[str, bytes]:
    """Returns (token for the client, hash for the database)."""
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)
