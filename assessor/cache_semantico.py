"""Cache semântico leve (0 token, sem dependências) para respostas LLM sem estado.

Chave exata (hash do prompt normalizado) + similaridade por Jaccard de tokens.
Persistido em dados/cache_semantico.json com TTL e limite de entradas.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Optional

ARQ = Path(__file__).resolve().parent.parent / "dados" / "cache_semantico.json"
TTL_S = int(os.getenv("CACHE_SEMANTICO_TTL", "86400"))
MAX_ENTRADAS = 300
LIMIAR = float(os.getenv("CACHE_SEMANTICO_LIMIAR", "0.92"))
MIN_CHARS, MAX_CHARS = 12, 4000
_lock = threading.Lock()


def _norm(txt: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (txt or "").lower())).strip()


def _tokens(txt: str) -> set[str]:
    return set(_norm(txt).split())


def _hash(txt: str) -> str:
    return hashlib.sha256(_norm(txt).encode()).hexdigest()[:24]


def _ler(arq: Path) -> dict:
    try:
        return json.loads(arq.read_text("utf-8"))
    except Exception:
        return {}


def elegivel(prompt: str) -> bool:
    return MIN_CHARS <= len((prompt or "").strip()) <= MAX_CHARS


def buscar(prompt: str, arq: Optional[Path] = None) -> Optional[dict]:
    arq = arq or ARQ
    if not elegivel(prompt):
        return None
    agora = time.time()
    with _lock:
        dados = _ler(arq)
    ent = dados.get(_hash(prompt))
    if ent and agora - ent["ts"] <= TTL_S:
        return {**ent, "similaridade": 1.0}
    alvo = _tokens(prompt)
    if len(alvo) < 4:
        return None
    melhor, sim_m = None, 0.0
    for e in dados.values():
        if agora - e["ts"] > TTL_S:
            continue
        t = set(e.get("tokens", []))
        if not t:
            continue
        sim = len(alvo & t) / len(alvo | t)
        if sim > sim_m:
            melhor, sim_m = e, sim
    if melhor and sim_m >= LIMIAR:
        return {**melhor, "similaridade": round(sim_m, 3)}
    return None


def guardar(prompt: str, texto: str, modelo: str = "", arq: Optional[Path] = None) -> None:
    arq = arq or ARQ
    if not elegivel(prompt) or not (texto or "").strip():
        return
    with _lock:
        dados = _ler(arq)
        agora = time.time()
        dados = {k: v for k, v in dados.items() if agora - v["ts"] <= TTL_S}
        dados[_hash(prompt)] = {"ts": agora, "texto": texto, "modelo": modelo, "tokens": sorted(_tokens(prompt))}
        if len(dados) > MAX_ENTRADAS:
            for k in sorted(dados, key=lambda k: dados[k]["ts"])[: len(dados) - MAX_ENTRADAS]:
                dados.pop(k)
        try:
            arq.parent.mkdir(parents=True, exist_ok=True)
            tmp = arq.with_suffix(".tmp")
            tmp.write_text(json.dumps(dados, ensure_ascii=False), "utf-8")
            os.replace(tmp, arq)
        except OSError:
            pass
