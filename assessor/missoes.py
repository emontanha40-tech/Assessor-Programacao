"""Orquestrador de Missões: define as etapas de cada pedido e guarda o histórico (qualquer projeto)."""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

PASTA = Path(__file__).resolve().parent.parent / "dados" / "missoes"

ETAPAS = {
    "plano+construir": ["plano", "construir_em_copia", "testar", "auditar", "aplicar", "salvar"],
    "plano": ["plano"],
    "direto_codigo": ["construir_em_copia", "testar", "auditar", "aplicar"],
    "direto": ["executar"],
}


@dataclass
class Missao:
    id: str
    projeto: str
    pedido: str
    intent: str
    etapas: list[str]
    criada: float = field(default_factory=time.time)
    log: list[dict] = field(default_factory=list)
    estado: str = "em_andamento"

    def evento(self, etapa: str, ok: bool, detalhe: str = "") -> None:
        self.log.append({"ts": round(time.time(), 1), "etapa": etapa, "ok": ok, "detalhe": detalhe[:300]})
        self.salvar()

    def encerrar(self, estado: str) -> None:
        self.estado = estado
        self.salvar()

    def salvar(self) -> None:
        PASTA.mkdir(parents=True, exist_ok=True)
        (PASTA / f"{self.id}.json").write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")


def nova(projeto: str, pedido: str, intent: str, modo: str, em_copia: bool) -> Missao:
    chave = "plano+construir" if modo == "plano+construir" else ("plano" if modo == "plano" else ("direto_codigo" if em_copia else "direto"))
    m = Missao(uuid.uuid4().hex[:10], projeto or "(workspace)", pedido[:400], intent, list(ETAPAS[chave]))
    m.salvar()
    return m


def recentes(n: int = 5) -> list[dict]:
    if not PASTA.exists():
        return []
    arqs = sorted(PASTA.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:n]
    return [json.loads(a.read_text(encoding="utf-8")) for a in arqs]


def carregar(id: str) -> dict | None:
    p = PASTA / f"{id}.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None
