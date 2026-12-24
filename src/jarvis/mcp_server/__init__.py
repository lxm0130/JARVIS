"""MCP Server package exposing atomic Android controls over stdio or Streamable HTTP."""

from jarvis.mcp_server.auth import BearerAuthMiddleware, validate_network_binding
from jarvis.mcp_server.server import (
    AtomicControlService,
    create_driver_from_settings,
    create_mcp_server,
)

__all__ = [
    "AtomicControlService",
    "BearerAuthMiddleware",
    "create_driver_from_settings",
    "create_mcp_server",
    "validate_network_binding",
]
