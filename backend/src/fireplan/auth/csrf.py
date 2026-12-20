"""CSRF defence for cookie-authenticated requests.

State-changing requests must carry the ``X-Fireplan-Client`` header. Browsers can't add custom
headers cross-origin without a CORS preflight, which our CORS policy only allows for configured
origins. Bearer-token requests (native clients) are exempt — they don't rely on ambient cookies.
"""

from __future__ import annotations

import json

from starlette.types import ASGIApp, Receive, Scope, Send

CLIENT_HEADER = b"x-fireplan-client"
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class CsrfHeaderMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in _SAFE_METHODS:
            await self.app(scope, receive, send)
            return

        headers = dict(scope["headers"])
        has_bearer = headers.get(b"authorization", b"").lower().startswith(b"bearer ")
        if has_bearer or CLIENT_HEADER in headers:
            await self.app(scope, receive, send)
            return

        body = json.dumps({"detail": "Missing X-Fireplan-Client header"}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
