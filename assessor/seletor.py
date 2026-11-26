"""AI Selector (portado do dev-manager): escolhe a camada de IA pelo menor custo que dá conta, com orçamento diário."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

DADOS = Path(__file__).resolve().parent.parent / "dados"
LEDGER = DADOS / "custos.json"
ORCAMENTO_DIA = int(os.getenv("ASSESSOR_ORCAMENTO_DIA", "800"))  # centavos hipotéticos (unidade de controle)

TOOLS = {
    "local": {"complexity": 2, "rate": 0, "local": True},
    "flash": {"complexity": 3, "rate": 4, "local": False},
    "neon": {"complexity": 4, "rate": 12, "local": False},
    "claude": {"complexity": 5, "rate": 40, "local": False},
}
ORDEM = ["local", "flash", "neon", "claude"]


@dataclass
class Selecao:
    tier: str | None
    estimativa: int
    decisao: str  # selecionado | elevado | rebaixado | bloqueado
    motivo: str
    restante: int


def _hoje() -> str:
    return time.strftime("%Y-%m-%d")


def _ler() -> dict:
    try:
        return json.loads(LEDGER.read_text(encoding="utf-8"))
    except Exception:
        return {}


def gasto_hoje() -> dict:
    dia = _ler().get(_hoje(), {})
    return {"total": int(dia.get("total", 0)), "por_tier": dict(dia.get("por_tier", {})), "chamadas": int(dia.get("chamadas", 0))}


def restante() -> int:
    return max(0, ORCAMENTO_DIA - gasto_hoje()["total"])


def registrar(tier: str | None, estimativa: int) -> None:
    if not tier or estimativa <= 0:
        return
    DADOS.mkdir(parents=True, exist_ok=True)
    data = _ler()
    dia = data.setdefault(_hoje(), {"total": 0, "por_tier": {}, "chamadas": 0})
    dia["total"] += estimativa
    dia["chamadas"] += 1
    dia["por_tier"][tier] = dia["por_tier"].get(tier, 0) + estimativa
    for k in sorted(data)[:-14]:  # mantém 14 dias
        data.pop(k, None)
    LEDGER.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _ajustar_por_historico(tier: str, intent: str | None) -> tuple[str, str | None]:
    if not intent:
        return tier, None
    try:
        from . import mentalista
        stats = mentalista.taxa_acerto(intent=intent)
    except Exception:
        return tier, None
    atual = stats.get(tier)
    if not atual or atual["total"] < 3 or atual["taxa"] >= 0.6:
        return tier, None
    idx_atual = ORDEM.index(tier) if tier in ORDEM else 0
    for cand in ORDEM[idx_atual + 1:]:
        st = stats.get(cand)
        if st and st["total"] >= 3 and st["taxa"] >= 0.8:
            return cand, f"telemetria {intent}: {tier} ({int(atual['taxa']*100)}%) → {cand} ({int(st['taxa']*100)}%)"
    return tier, None


def escolher(tier_pedido: str | None, complexidade: int, risco: str = "baixo", intent: str | None = None) -> Selecao:
    """Valida o tier sugerido pelo roteador contra capacidade, risco, telemetria e orçamento."""
    rest = restante()
    if tier_pedido is None:
        return Selecao(None, 0, "selecionado", "mantém modelo ativo", rest)

    alto = risco in ("alto", "critico")
    minimo = next(t for t in ORDEM if TOOLS[t]["complexity"] >= complexidade and not (alto and TOOLS[t]["local"]))
    tier = tier_pedido
    motivo = "conforme roteador"
    decisao = "selecionado"
    if ORDEM.index(tier) < ORDEM.index(minimo):
        tier, decisao, motivo = minimo, "elevado", f"complexidade {complexidade}/risco {risco} exige {minimo}"

    tier_hist, motivo_hist = _ajustar_por_historico(tier, intent)
    if motivo_hist:
        tier, decisao, motivo = tier_hist, "elevado", motivo_hist

    est = TOOLS[tier]["rate"] * complexidade
    while est > rest and ORDEM.index(tier) > 1:  # nunca rebaixa automaticamente abaixo do flash
        tier = ORDEM[ORDEM.index(tier) - 1]
        est = TOOLS[tier]["rate"] * complexidade
        decisao, motivo = "rebaixado", "orçamento do dia curto: camada mais barata"
    if est > rest and not TOOLS[tier]["local"]:
        return Selecao(tier, est, "bloqueado", f"orçamento do dia esgotado (restam {rest} de {ORCAMENTO_DIA})", rest)
    return Selecao(tier, est, decisao, motivo, rest)


def resumo() -> str:
    g = gasto_hoje()
    partes = ", ".join(f"{k}: {v}" for k, v in g["por_tier"].items()) or "sem gastos"
    return f"hoje {g['total']}/{ORCAMENTO_DIA} ({g['chamadas']} chamadas pagas; {partes}); restante {restante()}"
