"""AI Selector (portado do dev-manager): escolhe a camada de IA pelo menor custo que dá conta,
com orçamento diário, telemetria histórica e integração ao circuit breaker persistente.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

DADOS = Path(__file__).resolve().parent.parent / "dados"
LEDGER = DADOS / "custos.json"
ORCAMENTO_DIA = int(os.getenv("ASSESSOR_ORCAMENTO_DIA", "10000"))  # unidades de controle diárias (ajustado para uso intenso)

TOOLS = {
    "local": {"complexity": 2, "rate": 0, "local": True},
    "flash": {"complexity": 3, "rate": 4, "local": False},
    "neon": {"complexity": 4, "rate": 12, "local": False},
    "claude": {"complexity": 5, "rate": 40, "local": False},
}
ORDEM = ["local", "flash", "neon", "claude"]

_FALLBACK_SAUDE: dict[str, tuple[str, ...]] = {
    "claude": ("neon", "flash"),
    "neon": ("flash", "claude"),
    "flash": ("neon", "claude", "local"),
    "local": ("flash", "neon"),
}


@dataclass
class Selecao:
    tier: str | None
    estimativa: int
    decisao: str  # selecionado | elevado | rebaixado | fallback_saude | bloqueado
    motivo: str
    restante: int
    modelo: str = ""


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


def resolver_modelo(tier: str | None) -> str:
    """Resolve a camada abstrata do Seletor para o modelo concreto configurado no Motor Multi-LLM."""
    if not tier:
        return ""
    try:
        from . import provedores
        return provedores.tier_to_model(tier)
    except Exception:
        return tier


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


def _ajustar_por_saude(tier: str, alto_risco: bool, rest: int, complexidade: int) -> tuple[str, str | None]:
    """Desvia automaticamente de camadas cujo circuit breaker persistente está aberto."""
    try:
        from . import provedores
        if provedores.motor_llm.tier_disponivel(tier):
            return tier, None
        for cand in _FALLBACK_SAUDE.get(tier, ()):
            if alto_risco and TOOLS[cand]["local"]:
                continue
            if not provedores.motor_llm.tier_disponivel(cand):
                continue
            est_cand = TOOLS[cand]["rate"] * complexidade
            if est_cand <= rest or TOOLS[cand]["local"]:
                return cand, f"circuit breaker ativo em {tier} → {cand}"
    except Exception:
        return tier, None
    return tier, None


def escolher(
    tier_pedido: str | None,
    complexidade: int,
    risco: str = "baixo",
    intent: str | None = None,
    verificar_saude: bool = True,
) -> Selecao:
    """Valida o tier sugerido pelo roteador contra capacidade, risco, telemetria, orçamento e circuit breaker."""
    rest = restante()
    if tier_pedido is None:
        return Selecao(None, 0, "selecionado", "mantém modelo ativo", rest, modelo="")

    alto = risco in ("alto", "critico")
    minimo = next(t for t in ORDEM if TOOLS[t]["complexity"] >= complexidade and not (alto and TOOLS[t]["local"]))
    tier = tier_pedido if tier_pedido in TOOLS else minimo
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

    if verificar_saude:
        tier_saude, motivo_saude = _ajustar_por_saude(tier, alto, rest, complexidade)
        if motivo_saude:
            tier = tier_saude
            est = TOOLS[tier]["rate"] * complexidade
            decisao = "fallback_saude"
            motivo = motivo_saude

    if est > rest and not TOOLS[tier]["local"]:
        return Selecao(
            tier,
            est,
            "bloqueado",
            f"orçamento do dia esgotado (restam {rest} de {ORCAMENTO_DIA})",
            rest,
            modelo=resolver_modelo(tier),
        )
    return Selecao(tier, est, decisao, motivo, rest, modelo=resolver_modelo(tier))


def resumo() -> str:
    g = gasto_hoje()
    partes = ", ".join(f"{k}: {v}" for k, v in g["por_tier"].items()) or "sem gastos"
    return f"hoje {g['total']}/{ORCAMENTO_DIA} ({g['chamadas']} chamadas pagas; {partes}); restante {restante()}"
