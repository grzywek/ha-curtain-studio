"""The keys of Curtain Studio's own APIs (worker_api.py, backdrop.py).

Their views skip Home Assistant's login (`requires_auth = False`) and accept one key each, as
`Authorization: Bearer <key>`, compared in constant time. A key opens nothing but its own API."""

from __future__ import annotations

import hmac
import secrets

from aiohttp import web


def new_token() -> str:
    """32 random bytes, URL-safe."""
    return secrets.token_urlsafe(32)


def bearer_ok(request: web.Request, token: str) -> bool:
    """Whether the request carries this key."""
    scheme, _, presented = request.headers.get("Authorization", "").partition(" ")
    presented = presented.strip()
    if scheme != "Bearer" or not presented or not token:
        return False
    return hmac.compare_digest(presented.encode(), token.encode())
