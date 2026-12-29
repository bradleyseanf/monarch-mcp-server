"""The remote transport must fail closed; these tests never open a socket."""

import secrets
from unittest.mock import AsyncMock

import pytest
from mcp.server.transport_security import TransportSecuritySettings

from monarch_mcp_server import app as server
from monarch_mcp_server.remote_auth import BearerTokenAuthMiddleware


async def test_authorization_required_on_every_request():
    downstream = AsyncMock()
    expected = secrets.token_urlsafe(32)
    app = BearerTokenAuthMiddleware(downstream, expected)
    valid = (b"authorization", b"Bearer " + expected.encode())
    for headers in [
        [],
        [valid, valid],
        [(b"authorization", b"Bearer " + secrets.token_bytes(32))],
        [(b"authorization", b"Basic " + expected.encode())],
        [(b"x-forwarded-for", b"localhost")],
    ]:
        send = AsyncMock()
        await app({"type": "http", "headers": headers}, AsyncMock(), send)
        assert send.await_args_list[0].args[0]["status"] == 401
    downstream.assert_not_called()
    await app({"type": "http", "headers": [valid]}, AsyncMock(), AsyncMock())
    downstream.assert_awaited_once()


@pytest.mark.parametrize("transport", ["sse", "streamable-http"])
def test_http_rejects_missing_or_unsafe_config(transport, monkeypatch, tmp_path):
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=[]
    )
    monkeypatch.setattr(server.mcp.settings, "transport_security", security)
    monkeypatch.delenv("MCP_AUTH_TOKEN_FILE", raising=False)
    with pytest.raises(RuntimeError, match="MCP_ALLOWED_HOSTS"):
        server._secure_http_app(transport)
    security.allowed_hosts = ["*"]
    with pytest.raises(RuntimeError, match="wildcards"):
        server._secure_http_app(transport)
    security.allowed_hosts = ["localhost:8000"]
    with pytest.raises(RuntimeError, match="MCP_AUTH_TOKEN_FILE"):
        server._secure_http_app(transport)
    file = tmp_path / "ephemeral"
    monkeypatch.setenv("MCP_AUTH_TOKEN_FILE", str(file))
    file.touch(mode=0o600)
    with pytest.raises(ValueError):
        server._secure_http_app(transport)
    file.write_text(secrets.token_urlsafe(32))
    file.chmod(0o644)
    with pytest.raises(RuntimeError, match="owner-only"):
        server._secure_http_app(transport)
    file.chmod(0o600)
    assert isinstance(server._secure_http_app(transport), BearerTokenAuthMiddleware)


def test_stdio_does_not_enable_http(monkeypatch):
    from unittest.mock import Mock

    monkeypatch.delenv("MCP_TRANSPORT", raising=False)
    run = Mock()
    monkeypatch.setattr(server.mcp, "run", run)
    server.main()
    run.assert_called_once_with(transport="stdio")
