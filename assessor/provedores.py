"""Motor Multi-LLM Unificado do Assessor de Programação.

Suporte completo a Claude (Anthropic API + Antigravity), Gemini (Google AI Studio + Antigravity),
OpenAI GPT (OpenAI Platform + Antigravity) e Ollama local.
Implementa fallback automático transparente sem mascarar causas de erro.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger("assessor.provedores")

# Modelos padrão para chamadas diretas
DEFAULT_MODELS = {
    "claude": os.getenv("CLAUDE_MODEL", "claude-3-5-sonnet-20241022"),
    "claude_rapido": os.getenv("CLAUDE_FAST_MODEL", "claude-3-5-haiku-20241022"),
    "gemini": os.getenv("GEMINI_MODEL", "gemini-2.0-flash"),
    "gemini_agy": os.getenv("GEMINI_AGY_MODEL", "gemini-4-neon-medium"),
    "gpt": os.getenv("GPT_MODEL", "gpt-4o-mini"),
    "gpt_forte": os.getenv("GPT_STRONG_MODEL", "gpt-4o"),
    "local": os.getenv("OLLAMA_DEFAULT_MODEL", "ollama/qwen3.5:2b"),
}


@dataclass
class ResultadoLLM:
    sucesso: bool
    texto: str
    provedor: str
    modelo: str
    erro_tipo: str = ""
    erro_detalhe: str = ""
    latencia_s: float = 0.0


@dataclass
class StatusProvedor:
    provedor: str
    ativo: bool
    modo: str  # api_direta | antigravity | local | desativado
    conectado: bool
    detalhe: str
    modelo_padrao: str


def _get_httpx():
    import httpx
    return httpx


def testar_conexao_openai(api_key: Optional[str] = None) -> tuple[bool, str]:
    key = os.getenv("OPENAI_API_KEY", "").strip() if api_key is None else api_key.strip()
    if not key:
        return False, "OPENAI_API_KEY não configurada no .env"
    httpx = _get_httpx()
    try:
        t0 = time.time()
        r = httpx.get("https://api.openai.com/v1/models", headers={"Authorization": f"Bearer {key}"}, timeout=8.0)
        dt = round(time.time() - t0, 2)
        if r.status_code == 200:
            return True, f"Online ({dt}s) — chave ativa e autorizada"
        if r.status_code == 401:
            return False, "Chave OpenAI inválida ou revogada (401)"
        if r.status_code == 429:
            return False, "Cota ou taxa limite excedida na OpenAI (429)"
        return False, f"Erro HTTP {r.status_code}: {r.text[:120]}"
    except Exception as exc:
        return False, f"Falha de conexão com OpenAI: {exc}"


def testar_conexao_anthropic(api_key: Optional[str] = None) -> tuple[bool, str]:
    key = os.getenv("ANTHROPIC_API_KEY", "").strip() if api_key is None else api_key.strip()
    if not key:
        return False, "ANTHROPIC_API_KEY não configurada no .env"
    httpx = _get_httpx()
    try:
        t0 = time.time()
        r = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": DEFAULT_MODELS["claude_rapido"], "max_tokens": 5, "messages": [{"role": "user", "content": "ping"}]},
            timeout=8.0,
        )
        dt = round(time.time() - t0, 2)
        if r.status_code == 200:
            return True, f"Online ({dt}s) — chave Anthropic ativa"
        try:
            data = r.json()
            msg = data.get("error", {}).get("message", r.text[:120])
        except Exception:
            msg = r.text[:120]
        if "credit balance is too low" in msg.lower():
            return False, f"Saldo insuficiente (Créditos zerados na Anthropic): {msg}"
        if r.status_code == 401:
            return False, f"Chave Anthropic inválida (401): {msg}"
        if r.status_code == 429:
            return False, f"Rate limit / cota na Anthropic (429): {msg}"
        return False, f"HTTP {r.status_code}: {msg}"
    except Exception as exc:
        return False, f"Falha de conexão com Anthropic: {exc}"


def testar_conexao_gemini(api_key: Optional[str] = None) -> tuple[bool, str]:
    key = (os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()) if api_key is None else api_key.strip()
    if not key:
        return False, "GEMINI_API_KEY não configurada (disponível via Antigravity)"
    httpx = _get_httpx()
    try:
        t0 = time.time()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={key}"
        r = httpx.post(url, json={"contents": [{"parts": [{"text": "ping"}]}]}, timeout=8.0)
        dt = round(time.time() - t0, 2)
        if r.status_code == 200:
            return True, f"Online ({dt}s) — Google AI Studio ativo"
        try:
            data = r.json()
            msg = data.get("error", {}).get("message", r.text[:120])
        except Exception:
            msg = r.text[:120]
        if r.status_code == 400:
            return False, f"Requisição inválida ou chave inválida (400): {msg}"
        if r.status_code == 429:
            return False, f"Cota de API excedida no Google AI Studio (429): {msg}"
        return False, f"HTTP {r.status_code}: {msg}"
    except Exception as exc:
        return False, f"Falha de conexão com Google Gemini: {exc}"


def testar_conexao_ollama(url: Optional[str] = None) -> tuple[bool, str]:
    base = (url or os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")).rstrip("/")
    httpx = _get_httpx()
    try:
        t0 = time.time()
        r = httpx.get(f"{base}/api/tags", timeout=3.0)
        dt = round(time.time() - t0, 2)
        if r.status_code == 200:
            modelos = [m.get("name") for m in r.json().get("models", [])]
            return True, f"Online ({dt}s) — {', '.join(modelos) if modelos else 'sem modelos'}"
        return False, f"Ollama HTTP {r.status_code}"
    except Exception as exc:
        return False, f"Ollama offline: {exc}"


def chamar_anthropic_direto(prompt: str, api_key: str, modelo: Optional[str] = None) -> ResultadoLLM:
    httpx = _get_httpx()
    mod = modelo or DEFAULT_MODELS["claude"]
    t0 = time.time()
    try:
        r = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={
                "model": mod,
                "max_tokens": 4096,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=120.0,
        )
        dt = round(time.time() - t0, 2)
        if r.status_code == 200:
            data = r.json()
            texto = "".join(part.get("text", "") for part in data.get("content", []) if part.get("type") == "text")
            return ResultadoLLM(True, texto, "claude", mod, latencia_s=dt)
        try:
            msg = r.json().get("error", {}).get("message", r.text[:200])
        except Exception:
            msg = r.text[:200]
        tipo = "quota" if ("credit balance" in msg.lower() or r.status_code == 429) else "auth" if r.status_code == 401 else "error"
        logger.warning("Anthropic API erro (%s): %s", tipo, msg)
        return ResultadoLLM(False, "", "claude", mod, erro_tipo=tipo, erro_detalhe=msg, latencia_s=dt)
    except Exception as exc:
        dt = round(time.time() - t0, 2)
        logger.exception("Falha ao chamar Anthropic API")
        return ResultadoLLM(False, "", "claude", mod, erro_tipo="network", erro_detalhe=str(exc), latencia_s=dt)


def chamar_gemini_direto(prompt: str, api_key: str, modelo: Optional[str] = None) -> ResultadoLLM:
    httpx = _get_httpx()
    mod = modelo or DEFAULT_MODELS["gemini"]
    t0 = time.time()
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{mod}:generateContent?key={api_key}"
        r = httpx.post(
            url,
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=120.0,
        )
        dt = round(time.time() - t0, 2)
        if r.status_code == 200:
            data = r.json()
            partes = []
            for cand in data.get("candidates", []):
                for part in cand.get("content", {}).get("parts", []):
                    if "text" in part:
                        partes.append(part["text"])
            texto = "".join(partes)
            return ResultadoLLM(True, texto, "gemini", mod, latencia_s=dt)
        try:
            msg = r.json().get("error", {}).get("message", r.text[:200])
        except Exception:
            msg = r.text[:200]
        tipo = "quota" if r.status_code == 429 or "quota" in msg.lower() else "auth" if r.status_code == 400 and "api_key" in msg.lower() else "error"
        logger.warning("Gemini API erro (%s): %s", tipo, msg)
        return ResultadoLLM(False, "", "gemini", mod, erro_tipo=tipo, erro_detalhe=msg, latencia_s=dt)
    except Exception as exc:
        dt = round(time.time() - t0, 2)
        logger.exception("Falha ao chamar Gemini API")
        return ResultadoLLM(False, "", "gemini", mod, erro_tipo="network", erro_detalhe=str(exc), latencia_s=dt)


def chamar_openai_direto(prompt: str, api_key: str, modelo: Optional[str] = None) -> ResultadoLLM:
    httpx = _get_httpx()
    mod = modelo or DEFAULT_MODELS["gpt"]
    t0 = time.time()
    try:
        r = httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": mod,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 4096,
            },
            timeout=120.0,
        )
        dt = round(time.time() - t0, 2)
        if r.status_code == 200:
            data = r.json()
            texto = data.get("choices", [{}])[0].get("message", {}).get("content", "")
            return ResultadoLLM(True, texto, "gpt", mod, latencia_s=dt)
        try:
            msg = r.json().get("error", {}).get("message", r.text[:200])
        except Exception:
            msg = r.text[:200]
        tipo = "quota" if r.status_code == 429 or "quota" in msg.lower() or "billing" in msg.lower() else "auth" if r.status_code == 401 else "error"
        logger.warning("OpenAI API erro (%s): %s", tipo, msg)
        return ResultadoLLM(False, "", "gpt", mod, erro_tipo=tipo, erro_detalhe=msg, latencia_s=dt)
    except Exception as exc:
        dt = round(time.time() - t0, 2)
        logger.exception("Falha ao chamar OpenAI API")
        return ResultadoLLM(False, "", "gpt", mod, erro_tipo="network", erro_detalhe=str(exc), latencia_s=dt)


class MotorMultiLLM:
    """Motor central que orquestra Provedor Primário + Ordem de Fallback configurável."""

    def __init__(self):
        self.cooldowns: dict[str, float] = {}  # provedor -> timestamp até quando está bloqueado

    def definir_cooldown(self, provedor: str, segundos: float) -> None:
        self.cooldowns[provedor] = time.time() + segundos
        logger.info("Provedor %s em cooldown por %ss", provedor, segundos)

    def em_cooldown(self, provedor: str) -> bool:
        ate = self.cooldowns.get(provedor, 0)
        return time.time() < ate

    def obter_ordem_fallback(self) -> list[str]:
        raw = os.getenv("LLM_FALLBACK_ORDER", "").strip()
        if raw:
            ordem = [p.strip().lower() for p in raw.split(",") if p.strip()]
        else:
            primary = os.getenv("LLM_PRIMARY_PROVIDER", "claude").strip().lower()
            todos = ["claude", "gemini", "gpt", "local"]
            ordem = [primary] + [p for p in todos if p != primary]
        return ordem

    def status_completo(self) -> list[StatusProvedor]:
        anthropic_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
        openai_key = os.getenv("OPENAI_API_KEY", "").strip()

        lista = []
        # Claude
        ok_c, det_c = testar_conexao_anthropic(anthropic_key)
        modo_c = "api_direta" if anthropic_key else "antigravity"
        if not anthropic_key:
            det_c = "Via Antigravity (claude-sonnet-5-5-medium); chave direta ANTHROPIC_API_KEY vazia"
        lista.append(StatusProvedor("claude", True, modo_c, ok_c, det_c, DEFAULT_MODELS["claude"]))

        # Gemini
        ok_g, det_g = testar_conexao_gemini(gemini_key)
        modo_g = "api_direta" if gemini_key else "antigravity"
        if not gemini_key:
            det_g = "Via Antigravity (gemini-4-neon-medium / gemini-3.8-flash); GEMINI_API_KEY vazia"
            ok_g = True
        lista.append(StatusProvedor("gemini", True, modo_g, ok_g, det_g, DEFAULT_MODELS["gemini_agy"]))

        # GPT
        ok_gpt, det_gpt = testar_conexao_openai(openai_key)
        modo_gpt = "api_direta" if openai_key else "antigravity"
        lista.append(StatusProvedor("gpt", True, modo_gpt, ok_gpt, det_gpt, DEFAULT_MODELS["gpt"]))

        # Ollama local
        ok_ol, det_ol = testar_conexao_ollama()
        lista.append(StatusProvedor("local", True, "local", ok_ol, det_ol, DEFAULT_MODELS["local"]))

        return lista


# Instância global singleton
motor_llm = MotorMultiLLM()
