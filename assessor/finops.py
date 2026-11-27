"""Agente FinOps — análise determinística (0 token) do ledger de custos por tier."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

LEDGER = Path(__file__).resolve().parent.parent / "dados" / "custos.json"
LIMITE_CLAUDE_PCT = 60.0


def relatorio(ledger: Path | None = None) -> dict[str, Any]:
    path = ledger or LEDGER
    try:
        dados = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": False, "erro": "Ledger de custos indisponível."}
    por_tier: dict[str, int] = {}
    total = chamadas = 0
    for dia in dados.values():
        total += int(dia.get("total", 0))
        chamadas += int(dia.get("chamadas", 0))
        for tier, v in (dia.get("por_tier") or {}).items():
            por_tier[tier] = por_tier.get(tier, 0) + int(v)
    pct = {t: round(v * 100 / total, 1) if total else 0.0 for t, v in por_tier.items()}
    alertas = []
    if pct.get("claude", 0) > LIMITE_CLAUDE_PCT:
        alertas.append(f"Claude responde por {pct['claude']}% do custo (limite {LIMITE_CLAUDE_PCT:.0f}%): rotear tarefas simples para tiers baratos.")
    ultimo = sorted(dados)[-1] if dados else None
    return {
        "ok": True, "dias": len(dados), "total": total, "chamadas": chamadas,
        "por_tier": por_tier, "pct_por_tier": pct, "ultimo_dia": ultimo, "alertas": alertas,
    }
