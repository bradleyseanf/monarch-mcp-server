"""Credential gate for both remote MCP transports, independent of Monarch login."""

import hmac
import re

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


class BearerTokenAuthMiddleware:
    """Require a separate high-entropy bearer credential on every request."""

    def __init__(self, app: ASGIApp, expected_token: str) -> None:
        if not re.fullmatch(r"[a-zA-Z0-9._~+/\-]{32,510}={0,2}", expected_token):
            raise ValueError(
                "Configure a random HTTP bearer credential of 32–512 characters"
            )
        self.app = app
        self._expected = expected_token.encode("ascii")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            raise RuntimeError("Unsupported transport")

        values = [
            v for k, v in scope.get("headers", []) if k.lower() == b"authorization"
        ]
        scheme, _, supplied = (
            values[0].partition(b" ") if len(values) == 1 else (b"", b"", b"")
        )
        if scheme.lower() != b"bearer" or not hmac.compare_digest(
            supplied, self._expected
        ):
            response = JSONResponse(
                {"error": "authentication_required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)
