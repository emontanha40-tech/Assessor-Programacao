"""Agente Auto-Retomador (Watchdog de Continuidade): detecta timeouts, reinícios e falhas

temporárias, reenviando 'continuar' automaticamente para não travar missões do usuário.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from . import missoes

logger = logging.getLogger("assessor.retomador")

ERROS_RECUPERAVEIS = {"timeout", "interrupt", "quota", "connection", "restart"}


@dataclass
class DecisaoRetomada:
    deve_retomar: bool
    tentativa: int
    max_tentativas: int
    prompt_retomada: str
    motivo: str
    trocar_modelo: bool


def formatar_prompt_retomada(prompt_original: str, motivo: str = "") -> str:
    detalhe = f" ({motivo})" if motivo else ""
    return (
        f"[AUTO-RETOMADA] Continuar — retome imediatamente a tarefa pendente do usuário de onde parou{detalhe}, "
        "sem repetir etapas já concluídas.\n"
        f"Pedido original: {prompt_original}"
    )


def avaliar_retomada(
    err_kind: str,
    err_detail: str,
    prompt_original: str,
    tentativas_atuais: int = 0,
    max_tentativas: int = 3,
) -> DecisaoRetomada:
    """Avalia se a falha é recuperável e decide se deve continuar automaticamente."""
    kind = (err_kind or "").lower()
    eh_recuperavel = kind in ERROS_RECUPERAVEIS or any(w in err_detail.lower() for w in ("timeout", "interrupt", "deadline", "interrompida"))

    if not eh_recuperavel:
        return DecisaoRetomada(
            deve_retomar=False,
            tentativa=tentativas_atuais,
            max_tentativas=max_tentativas,
            prompt_retomada=prompt_original,
            motivo=err_detail or "erro não recuperável",
            trocar_modelo=False,
        )

    if tentativas_atuais >= max_tentativas:
        return DecisaoRetomada(
            deve_retomar=False,
            tentativa=tentativas_atuais,
            max_tentativas=max_tentativas,
            prompt_retomada=prompt_original,
            motivo=f"limite de {max_tentativas} retomadas automáticas atingido",
            trocar_modelo=True,
        )

    nova_tentativa = tentativas_atuais + 1
    motivo = f"{kind}: {err_detail[:120]}" if err_detail else kind
    # Se falhar mais de uma vez por timeout no mesmo modelo, sugere trocar para o próximo da cascata
    trocar_modelo = nova_tentativa >= 2

    prompt_retomada = formatar_prompt_retomada(prompt_original, motivo)
    return DecisaoRetomada(
        deve_retomar=True,
        tentativa=nova_tentativa,
        max_tentativas=max_tentativas,
        prompt_retomada=prompt_retomada,
        motivo=motivo,
        trocar_modelo=trocar_modelo,
    )


def registrar_retomada(
    missao_id: Optional[str],
    modelo: str,
    tentativa: int,
    motivo: str,
) -> None:
    """Registra evento de retomada no log da missão ou no logger central."""
    msg = f"Auto-retomada tentativa #{tentativa} no modelo {modelo} ({motivo})"
    logger.info(msg)
    if missao_id:
        try:
            m = missoes.carregar(missao_id)
            if m:
                obj = missoes.Missao(**m)
                obj.evento("auto_retomada", True, msg)
        except Exception as exc:
            logger.warning("Falha ao registrar retomada na missão %s: %s", missao_id, exc)
