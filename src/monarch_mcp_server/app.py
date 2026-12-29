"""FastMCP application instance and entry point."""

import logging
import os
import stat
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from monarch_mcp_server.remote_auth import BearerTokenAuthMiddleware

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# The gql aiohttp transport logs full GraphQL requests/responses at INFO, which
# can include Monarch account payloads. Raise its floor to WARNING so those
# payloads are not written to logs. Transport-level errors still surface; drop
# this to INFO/DEBUG temporarily if you need to trace GraphQL traffic.
logging.getLogger("gql.transport.aiohttp").setLevel(logging.WARNING)


def _env_list(name: str) -> list[str]:
    """Return a comma-separated environment setting without blank entries."""
    return [value.strip() for value in os.getenv(name, "").split(",") if value.strip()]


def _env_port() -> int:
    raw_port = os.getenv("MCP_PORT", "8000")
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise ValueError("MCP_PORT must be a valid TCP port") from exc
    if not 1 <= port <= 65535:
        raise ValueError("MCP_PORT must be between 1 and 65535")
    return port


def _load_remote_token() -> str:
    """Read a dedicated, private credential; never use the Monarch session."""
    filename = os.getenv("MCP_AUTH_TOKEN_FILE", "").strip()
    if not filename:
        raise RuntimeError("MCP_AUTH_TOKEN_FILE is required for HTTP transports")
    try:
        with Path(filename).open("r", encoding="ascii") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                raise RuntimeError(
                    "Use an owner-only regular file for MCP_AUTH_TOKEN_FILE"
                )
            return stream.read(514).rstrip("\r\n")
    except (OSError, UnicodeError):
        raise RuntimeError("Cannot read MCP_AUTH_TOKEN_FILE") from None


def _secure_http_app(transport: str):
    """Require both Host validation and authentication before serving tools."""
    security = mcp.settings.transport_security
    if (
        not security
        or not security.enable_dns_rebinding_protection
        or not security.allowed_hosts
    ):
        raise RuntimeError("Set MCP_ALLOWED_HOSTS for HTTP transports")
    if any("*" in item for item in security.allowed_hosts + security.allowed_origins):
        raise RuntimeError("Use explicit HTTP hosts and origins, not wildcards")
    token = _load_remote_token()
    if transport == "streamable-http":
        app = mcp.streamable_http_app()
    elif transport == "sse":
        app = mcp.sse_app()
    else:
        raise ValueError("Unsupported HTTP transport")
    return BearerTokenAuthMiddleware(app, token)


def _create_mcp() -> FastMCP:
    """Create the application without enabling network transport by default."""
    return FastMCP(
        "Monarch Money MCP Server",
        host=os.getenv("MCP_HOST", "127.0.0.1"),
        port=_env_port(),
        streamable_http_path="/mcp",
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=_env_list("MCP_ALLOWED_HOSTS"),
            allowed_origins=_env_list("MCP_ALLOWED_ORIGINS"),
        ),
    )


# Initialize FastMCP server
mcp = _create_mcp()

# Import tools package to trigger @mcp.tool() registration
import monarch_mcp_server.tools  # noqa: E402, F401

# Export for `mcp run`
app = mcp


def main() -> None:
    """Start the local stdio server or an authenticated HTTP MCP endpoint."""
    transport = os.getenv("MCP_TRANSPORT", "stdio").strip().lower()
    logger.info("Starting Monarch Money MCP Server")
    try:
        if transport == "stdio":
            mcp.run(transport="stdio")
            return

        if transport not in {"streamable-http", "sse"}:
            raise ValueError(
                "MCP_TRANSPORT must be 'stdio', 'streamable-http', or 'sse'."
            )

        # Import lazily so the standard local stdio path does not need any
        # web-server setup beyond MCP's own dependencies.
        import uvicorn

        app = _secure_http_app(transport)
        uvicorn.run(
            app,
            host=mcp.settings.host,
            port=mcp.settings.port,
            log_level="info",
            access_log=False,
            proxy_headers=False,
        )
    except Exception:
        logger.error("Unable to start the MCP server")
        raise


if __name__ == "__main__":
    main()
