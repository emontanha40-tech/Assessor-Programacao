"""Hub MCP Unificado — exposição padronizada e segura de ferramentas (Git, Systemd, Memória FTS5)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from . import finops, mentalista

WORKSPACE_ROOT = Path("/home/ubuntu/workspaces/Projetos")
ALLOWED_SERVICES = {
    "assessor-studio.service",
    "antigravity-telegram-bot.service",
    "pulpito-iasd.service",
    "studio-visual-pro.service",
}


def listar_ferramentas() -> list[dict[str, str]]:
    return [
        {"nome": "git_status", "descricao": "Inspeciona branch, estado limpo e último commit de um projeto."},
        {"nome": "systemd_status", "descricao": "Verifica estado ativo e últimas linhas de log de serviços permitidos."},
        {"nome": "memoria_buscar", "descricao": "Busca ranqueada FTS5 em notas e decisões executivas do Mentalista."},
        {"nome": "memoria_anotar", "descricao": "Registra nota técnica ou decisão no Mentalista."},
        {"nome": "finops_relatorio", "descricao": "Agente FinOps: custo por tier/modelo e alertas de dependência do Claude."},
    ]


def _tool_finops_relatorio(params: dict[str, Any]) -> dict[str, Any]:
    return finops.relatorio()


def _tool_git_status(params: dict[str, Any]) -> dict[str, Any]:
    proj = str(params.get("projeto") or "").strip()
    if not proj or "/" in proj or ".." in proj:
        return {"ok": False, "erro": "Nome de projeto inválido."}
    repo = WORKSPACE_ROOT / proj
    if not (repo / ".git").exists():
        return {"ok": False, "erro": f"Repositório Git não encontrado em {proj}."}
    br = subprocess.run(["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, timeout=5)
    st = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True, timeout=5)
    lg = subprocess.run(["git", "-C", str(repo), "log", "-1", "--oneline"], capture_output=True, text=True, timeout=5)
    return {
        "ok": True,
        "projeto": proj,
        "branch": br.stdout.strip() or "main",
        "limpo": len(st.stdout.strip()) == 0,
        "ultimo_commit": lg.stdout.strip(),
    }


def _tool_systemd_status(params: dict[str, Any]) -> dict[str, Any]:
    svc = str(params.get("servico") or "").strip()
    if svc not in ALLOWED_SERVICES:
        return {"ok": False, "erro": f"Serviço não permitido. Use: {sorted(ALLOWED_SERVICES)}"}
    st = subprocess.run(["systemctl", "is-active", svc], capture_output=True, text=True, timeout=5)
    return {"ok": True, "servico": svc, "status": st.stdout.strip() or "unknown"}


def _tool_memoria_buscar(params: dict[str, Any]) -> dict[str, Any]:
    termo = str(params.get("termo") or "").strip()
    proj = str(params.get("projeto") or "").strip() or None
    limite = max(1, min(20, int(params.get("limite", 6))))
    res = mentalista.buscar_semantica(termo, projeto=proj, n=limite)
    return {"ok": True, **res}


def _tool_memoria_anotar(params: dict[str, Any]) -> dict[str, Any]:
    texto = str(params.get("texto") or "").strip()
    if not texto:
        return {"ok": False, "erro": "Texto vazio."}
    tipo = str(params.get("tipo") or "ideia").strip()
    proj = str(params.get("projeto") or "").strip()
    row_id = mentalista.anotar(texto, tipo=tipo, projeto=proj)
    return {"ok": True, "id": row_id}


_REGISTRY = {
    "git_status": _tool_git_status,
    "systemd_status": _tool_systemd_status,
    "memoria_buscar": _tool_memoria_buscar,
    "memoria_anotar": _tool_memoria_anotar,
    "finops_relatorio": _tool_finops_relatorio,
}


def executar_ferramenta(nome: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    fn = _REGISTRY.get(nome)
    if not fn:
        return {"ok": False, "erro": f"Ferramenta MCP desconhecida: {nome}"}
    try:
        return fn(params or {})
    except Exception as exc:
        return {"ok": False, "erro": str(exc)[:200]}
