"""AutoCAN agent door: a safe way for external agents (Claude Code, MCP clients, scripts, any HTTP client) to use everything
the app can do, with exactly the rights the human granted. AutoCAN has no built-in assistant.

Layers (each testable alone):
    tooldefs.py   tool names, JSON schemas, minimum level, levels and the "never available" list (static, light)
    untrusted.py  cleaning, VIN masking and the delimiters around everything that came from the car
    policy.py     what an agent may never code (safety-relevant functions)
    store.py      agent level, hashed tokens (shown once)
    audit.py      the audit log every call lands in
    proposals.py  what an agent gets above its level: a human approves in the Agents screen
    api.py        SessionApi: the narrow view of the Session that tools may use (+ loopback to module endpoints)
    loopback.py   HTTP client to the app itself, never carrying the UI token
    tools.py      ToolRegistry: what each tool does
    service.py    AgentService: token, level, gating, proposals, logging
    guide.py      the manual for an agent (markdown); openapi.py generates the OpenAPI file
    routes.py     `add_routes(app, session)`
    mcp.py        `python -m autocan mcp --port N --token T`: MCP over stdio, proxies to the running app

Nothing here can approve a proposal for an agent, raise the level, or go round the Guard. Exports are lazy so
`import autocan.agent.tooldefs` stays light (the MCP bridge needs nothing else).
"""
from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS = {
    "AgentService": ".service", "AgentAuthError": ".service", "ToolRegistry": ".tools", "SessionApi": ".api",
    "ProposalStore": ".proposals", "AgentStore": ".store", "AuditLog": ".audit", "McpServer": ".mcp",
    "add_routes": ".routes", "build_guide": ".guide", "build_openapi": ".openapi",
}
__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    mod = _EXPORTS.get(name)
    if mod is None:
        raise AttributeError(name)
    return getattr(import_module(mod, __name__), name)
