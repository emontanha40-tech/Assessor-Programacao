"""Servidor MCP padrão (JSON-RPC 2.0) sobre o Hub: initialize, ping, tools/list, tools/call."""

from __future__ import annotations

import json
from typing import Any

from . import mcp_hub

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "connect-mcp-hub", "version": "1.0.0"}
_SCHEMAS = {
    "git_status": {"projeto": "string"},
    "systemd_status": {"servico": "string"},
    "memoria_buscar": {"termo": "string", "projeto": "string", "limite": "integer"},
    "memoria_anotar": {"texto": "string", "tipo": "string", "projeto": "string"},
    "finops_relatorio": {},
}


def _tools() -> list[dict[str, Any]]:
    out = []
    for t in mcp_hub.listar_ferramentas():
        props = {k: {"type": v} for k, v in _SCHEMAS.get(t["nome"], {}).items()}
        out.append({"name": t["nome"], "description": t["descricao"], "inputSchema": {"type": "object", "properties": props}})
    return out


def _err(rid: Any, code: int, msg: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": msg}}


def handle(msg: Any) -> dict[str, Any] | list[dict[str, Any]] | None:
    """Processa requisição (ou batch). Notificações (sem id) retornam None."""
    if isinstance(msg, list):
        res = [r for r in (handle(m) for m in msg) if r is not None]
        return res or None
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return _err(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
    rid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:
        return None
    if method == "initialize":
        result: Any = {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {}}, "serverInfo": SERVER_INFO}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": _tools()}
    elif method == "tools/call":
        name = params.get("name")
        if name not in {t["name"] for t in _tools()}:
            return _err(rid, -32602, f"Unknown tool: {name}")
        r = mcp_hub.executar_ferramenta(name, params.get("arguments") or {})
        result = {"content": [{"type": "text", "text": json.dumps(r, ensure_ascii=False)}], "isError": not r.get("ok", False)}
    else:
        return _err(rid, -32601, f"Method not found: {method}")
    return {"jsonrpc": "2.0", "id": rid, "result": result}
