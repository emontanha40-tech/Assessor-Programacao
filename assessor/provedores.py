"""Motor Multi-LLM Unificado do Assessor de Programação.

Fonte única de verdade compartilhada entre Assessor Studio e Bot Telegram:
- Mapa unificado de camadas (local, flash, neon, claude, gpt) -> modelos reais;
- Circuit Breaker persistente em disco (compartilhado entre processos via flock + atomic replace);
- Suporte a Antigravity CLI (agy), CLIs OAuth Pro (Claude, Codex, Gemini), APIs diretas e Ollama local;
- Roteamento real conectado ao AI Selector e fallback automático transparente.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("assessor.provedores")

DADOS_DIR = Path(__file__).resolve().parent.parent / "dados"
CIRCUIT_BREAKER_FILE = DADOS_DIR / "circuit_breaker.json"

OLLAMA_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "4096"))
OLLAMA_DEFAULT_MODEL = os.getenv("OLLAMA_DEFAULT_MODEL", "ollama/qwen3.5:2b").strip()
GPT_VAULT_MODEL = os.getenv("GPT_VAULT_MODEL", "gpt-oss-120b-medium").strip()

# Mapa dos CLIs oficiais via OAuth (assinaturas Pro sem custo de API)
CLI_OAUTH_SPEC = {
    "claude": {
        "bin": "claude",
        "nome": "Claude Code CLI",
        "auth_files": ("~/.claude/.credentials.json", "~/.claude.json"),
    },
    "gpt": {
        "bin": "codex",
        "nome": "OpenAI Codex CLI",
        "auth_files": ("~/.codex/auth.json",),
    },
    "gemini": {
        "bin": "gemini",
        "nome": "Gemini CLI",
        "auth_files": ("~/.gemini/oauth_creds.json", "~/.gemini/google_accounts.json"),
    },
}

# Modelos padrão para chamadas diretas via API
DEFAULT_MODELS = {
    "claude": os.getenv("CLAUDE_MODEL", "claude-3-5-sonnet-20241022"),
    "claude_rapido": os.getenv("CLAUDE_FAST_MODEL", "claude-3-5-haiku-20241022"),
    "gemini": os.getenv("GEMINI_MODEL", "gemini-2.0-flash"),
    "gemini_agy": os.getenv("GEMINI_AGY_MODEL", "gemini-4-neon-medium"),
    "gpt": os.getenv("GPT_MODEL", "gpt-4o-mini"),
    "gpt_forte": os.getenv("GPT_STRONG_MODEL", "gpt-4o"),
    "local": OLLAMA_DEFAULT_MODEL,
}

# Mapa único Camada (AI Selector) -> Modelo real no Antigravity / Local
TIER_MODEL_MAP: dict[str, str] = {
    "local": OLLAMA_DEFAULT_MODEL,
    "flash": os.getenv("TIER_FLASH_MODEL", "gemini-3.8-flash-high").strip(),
    "neon": os.getenv("TIER_NEON_MODEL", "gemini-4-neon-medium").strip(),
    "claude": os.getenv("TIER_CLAUDE_MODEL", "claude-sonnet-5-5-medium").strip(),
    "gpt": GPT_VAULT_MODEL,
}

DEFAULT_MODEL_CHAIN: list[str] = [
    TIER_MODEL_MAP["claude"],
    TIER_MODEL_MAP["neon"],
    TIER_MODEL_MAP["flash"],
    GPT_VAULT_MODEL,
    OLLAMA_DEFAULT_MODEL,
]

PROVIDER_MODEL_MAP: dict[str, list[str]] = {
    "claude": [TIER_MODEL_MAP["claude"]],
    "gemini": [TIER_MODEL_MAP["neon"], TIER_MODEL_MAP["flash"]],
    "gpt": [GPT_VAULT_MODEL],
    "local": [OLLAMA_DEFAULT_MODEL],
}

MODEL_ALIASES: dict[str, str] = {
    "claude": TIER_MODEL_MAP["claude"],
    "claude-sonnet": TIER_MODEL_MAP["claude"],
    "sonnet": TIER_MODEL_MAP["claude"],
    "sonnet-high": "claude-sonnet-5-5-high",
    "opus": "claude-opus-5-5-low",
    "gemini": TIER_MODEL_MAP["flash"],
    "flash": TIER_MODEL_MAP["flash"],
    "gemini-3.8-flash": TIER_MODEL_MAP["flash"],
    "gemini-reserva": TIER_MODEL_MAP["neon"],
    "gemini-3.6-flash": TIER_MODEL_MAP["neon"],
    "neon": TIER_MODEL_MAP["neon"],
    "neon-high": "gemini-4-neon-high",
    "carbon": "gemini-4-carbon-medium",
    "argon": "gemini-4-argon-medium",
    "local": OLLAMA_DEFAULT_MODEL,
    "ollama": OLLAMA_DEFAULT_MODEL,
    "qwen": OLLAMA_DEFAULT_MODEL,
    "qwen3.5": OLLAMA_DEFAULT_MODEL,
    "ollama/qwen3.5": OLLAMA_DEFAULT_MODEL,
    "gpt": GPT_VAULT_MODEL,
    "openai": GPT_VAULT_MODEL,
}

QUOTA_PATTERNS = (
    "quota reached",
    "individual quota",
    "quota exceeded",
    "rate limit",
    "rate_limit",
    "resource_exhausted",
    "too many requests",
    "429",
    "credit balance",
    "overloaded",
    "limit exceeded",
    "limit reached",
    "exhausted",
)


def is_quota_error(text: str) -> bool:
    low = (text or "").lower()
    return any(pat in low for pat in QUOTA_PATTERNS)


def is_ollama_model(model_name: str) -> bool:
    return (model_name or "").strip().lower().startswith("ollama/")


def is_gpt_model(model_name: str) -> bool:
    low = (model_name or "").strip().lower()
    return "gpt" in low or "codex" in low


def ollama_tag_from_name(model_name: str) -> str:
    if is_ollama_model(model_name):
        return model_name.split("/", 1)[1].strip()
    return OLLAMA_DEFAULT_MODEL.split("/", 1)[1].strip()


def get_configured_model_chain() -> list[str]:
    raw = os.getenv("LLM_FALLBACK_ORDER", "").strip() or os.getenv("MODEL_CHAIN", "").strip()
    if not raw:
        return list(DEFAULT_MODEL_CHAIN)
    chain: list[str] = []
    for prov in raw.split(","):
        p = prov.strip().lower()
        if p in PROVIDER_MODEL_MAP:
            for m in PROVIDER_MODEL_MAP[p]:
                if m not in chain:
                    chain.append(m)
        elif p in MODEL_ALIASES:
            m = MODEL_ALIASES[p]
            if m not in chain:
                chain.append(m)
        elif p:
            chain.append(p)
    return chain or list(DEFAULT_MODEL_CHAIN)


def resolve_model_name(raw_name: str) -> str:
    key = (raw_name or "").strip()
    chain = get_configured_model_chain()
    if not key:
        return chain[0]
    low = key.lower()
    if low in MODEL_ALIASES:
        return MODEL_ALIASES[low]
    return key


def obter_mapa_tiers() -> dict[str, str]:
    return dict(TIER_MODEL_MAP)


def tier_to_model(tier: Optional[str], fallback: Optional[str] = None) -> str:
    key = (tier or "").strip().lower()
    if key in TIER_MODEL_MAP:
        return TIER_MODEL_MAP[key]
    if fallback:
        return fallback
    return get_configured_model_chain()[0]


def model_to_tier(model_name: str) -> str:
    low = (model_name or "").strip().lower()
    if is_ollama_model(low) or low == "local":
        return "local"
    if "flash" in low:
        return "flash"
    if "claude" in low or "sonnet" in low or "opus" in low:
        return "claude"
    if "gpt" in low or "codex" in low:
        return "neon"
    return "neon"


def model_to_provider(model_name: str) -> str:
    low = (model_name or "").strip().lower()
    if is_ollama_model(low) or low == "local":
        return "local"
    if "claude" in low or "sonnet" in low or "opus" in low:
        return "claude"
    if "gpt" in low or "codex" in low:
        return "gpt"
    if "gemini" in low or "flash" in low or "neon" in low or "carbon" in low or "argon" in low:
        return "gemini"
    return "antigravity"


def obter_cadeia_modelos(
    tier: Optional[str] = None,
    provider: str = "auto",
    start_model: Optional[str] = None,
    include_local: bool = True,
    exclude_gpt: bool = False,
) -> list[str]:
    """Monta fila ordenada de modelos reais respeitando camada (tier), provedor e fallback."""
    base = get_configured_model_chain()
    if exclude_gpt:
        base = [m for m in base if not is_gpt_model(m)]

    pref = (provider or "auto").strip().lower()
    chain: list[str] = []

    def _add(m: Optional[str]) -> None:
        if not m:
            return
        if exclude_gpt and is_gpt_model(m):
            return
        if not include_local and is_ollama_model(m):
            return
        if m not in chain:
            chain.append(m)

    if start_model:
        resolved = resolve_model_name(start_model)
        _add(resolved)
        if resolved in base:
            idx = base.index(resolved)
            for m in base[idx + 1:]:
                _add(m)
            for m in base[:idx]:
                _add(m)
        else:
            for m in base:
                _add(m)
    elif pref in PROVIDER_MODEL_MAP:
        for m in PROVIDER_MODEL_MAP[pref]:
            _add(m)
        if tier:
            _add(tier_to_model(tier))
        for m in base:
            _add(m)
    else:
        if tier:
            t_key = tier.strip().lower()
            tier_order_map = {
                "local": ["local", "flash", "neon", "claude"],
                "flash": ["flash", "neon", "claude", "local"],
                "neon": ["neon", "flash", "claude", "local"],
                "claude": ["claude", "neon", "flash", "local"],
                "gpt": ["gpt", "claude", "neon", "flash", "local"],
            }
            for t in tier_order_map.get(t_key, [t_key]):
                _add(TIER_MODEL_MAP.get(t))
        for m in base:
            _add(m)

    if include_local and not any(is_ollama_model(m) for m in chain):
        chain.append(OLLAMA_DEFAULT_MODEL)
    return chain


@dataclass
class ResultadoLLM:
    sucesso: bool
    texto: str
    provedor: str
    modelo: str
    erro_tipo: str = ""
    erro_detalhe: str = ""
    latencia_s: float = 0.0
    conversation_id: str = ""
    camada: str = ""
    tentativas: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class StatusProvedor:
    provedor: str
    ativo: bool
    modo: str  # api_direta | antigravity | local | cli_oauth | cli_oauth_pendente | desativado
    conectado: bool
    detalhe: str
    modelo_padrao: str


def _get_httpx():
    try:
        import httpx
        return httpx
    except ImportError:
        return None


def _http_request(
    method: str,
    url: str,
    headers: Optional[dict[str, str]] = None,
    json_body: Optional[dict[str, Any]] = None,
    timeout: float = 8.0,
) -> tuple[int, str]:
    """Executa requisição HTTP usando httpx quando disponível, com fallback nativo em urllib."""
    httpx = _get_httpx()
    if httpx is not None:
        if method.upper() == "GET":
            r = httpx.get(url, headers=headers, timeout=timeout)
        else:
            r = httpx.post(url, headers=headers, json=json_body, timeout=timeout)
        return r.status_code, r.text

    req_headers = dict(headers or {})
    data_bytes = None
    if json_body is not None:
        data_bytes = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        return int(exc.code), body


def testar_conexao_openai(api_key: Optional[str] = None) -> tuple[bool, str]:
    key = os.getenv("OPENAI_API_KEY", "").strip() if api_key is None else api_key.strip()
    if not key:
        return False, "OPENAI_API_KEY não configurada no .env"
    try:
        t0 = time.time()
        status, text = _http_request("GET", "https://api.openai.com/v1/models", headers={"Authorization": f"Bearer {key}"}, timeout=8.0)
        dt = round(time.time() - t0, 2)
        if status == 200:
            return True, f"Online ({dt}s) — chave ativa e autorizada"
        if status == 401:
            return False, "Chave OpenAI inválida ou revogada (401)"
        if status == 429:
            return False, "Cota ou taxa limite excedida na OpenAI (429)"
        return False, f"Erro HTTP {status}: {text[:120]}"
    except Exception as exc:
        return False, f"Falha de conexão com OpenAI: {exc}"


def testar_conexao_anthropic(api_key: Optional[str] = None) -> tuple[bool, str]:
    key = os.getenv("ANTHROPIC_API_KEY", "").strip() if api_key is None else api_key.strip()
    if not key:
        return False, "ANTHROPIC_API_KEY não configurada no .env"
    try:
        t0 = time.time()
        status, text = _http_request(
            "POST",
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json_body={"model": DEFAULT_MODELS["claude_rapido"], "max_tokens": 5, "messages": [{"role": "user", "content": "ping"}]},
            timeout=8.0,
        )
        dt = round(time.time() - t0, 2)
        if status == 200:
            return True, f"Online ({dt}s) — chave Anthropic ativa"
        try:
            msg = json.loads(text).get("error", {}).get("message", text[:120])
        except Exception:
            msg = text[:120]
        if "credit balance is too low" in msg.lower():
            return False, f"Saldo insuficiente (Créditos zerados na Anthropic): {msg}"
        if status == 401:
            return False, f"Chave Anthropic inválida (401): {msg}"
        if status == 429:
            return False, f"Rate limit / cota na Anthropic (429): {msg}"
        return False, f"HTTP {status}: {msg}"
    except Exception as exc:
        return False, f"Falha de conexão com Anthropic: {exc}"


def testar_conexao_gemini(api_key: Optional[str] = None) -> tuple[bool, str]:
    key = (os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()) if api_key is None else api_key.strip()
    if not key:
        return False, "GEMINI_API_KEY não configurada (disponível via Antigravity)"
    try:
        t0 = time.time()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={key}"
        status, text = _http_request("POST", url, json_body={"contents": [{"parts": [{"text": "ping"}]}]}, timeout=8.0)
        dt = round(time.time() - t0, 2)
        if status == 200:
            return True, f"Online ({dt}s) — Google AI Studio ativo"
        try:
            msg = json.loads(text).get("error", {}).get("message", text[:120])
        except Exception:
            msg = text[:120]
        if status == 400:
            return False, f"Requisição inválida ou chave inválida (400): {msg}"
        if status == 429:
            return False, f"Cota de API excedida no Google AI Studio (429): {msg}"
        return False, f"HTTP {status}: {msg}"
    except Exception as exc:
        return False, f"Falha de conexão com Google Gemini: {exc}"


def testar_conexao_ollama(url: Optional[str] = None) -> tuple[bool, str]:
    base = (url or os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")).rstrip("/")
    try:
        t0 = time.time()
        status, text = _http_request("GET", f"{base}/api/tags", timeout=3.0)
        dt = round(time.time() - t0, 2)
        if status == 200:
            modelos = [m.get("name") for m in json.loads(text).get("models", []) if m.get("name")]
            return True, f"Online ({dt}s) — {', '.join(modelos) if modelos else 'sem modelos'}"
        return False, f"Ollama HTTP {status}"
    except Exception as exc:
        return False, f"Ollama offline: {exc}"


def chamar_ollama_local(
    prompt: str,
    modelo: Optional[str] = None,
    timeout: int = 120,
    system_prompt: Optional[str] = None,
    history: Optional[list[dict[str, str]]] = None,
    url: Optional[str] = None,
) -> ResultadoLLM:
    """Executa inferência no Ollama local (zero cota cloud)."""
    base = (url or os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")).rstrip("/")
    mod_full = modelo or OLLAMA_DEFAULT_MODEL
    tag = ollama_tag_from_name(mod_full)
    t0 = time.time()
    try:
        st_tags, txt_tags = _http_request("GET", f"{base}/api/tags", timeout=3.0)
        if st_tags != 200:
            return ResultadoLLM(False, "", "local", mod_full, erro_tipo="network", erro_detalhe=f"Ollama HTTP {st_tags}", latencia_s=round(time.time() - t0, 2), camada="local")
        installed = [m.get("name", "") for m in json.loads(txt_tags).get("models", []) if m.get("name")]
        if not installed:
            return ResultadoLLM(False, "", "local", mod_full, erro_tipo="unavailable", erro_detalhe="Nenhum modelo instalado no Ollama", latencia_s=round(time.time() - t0, 2), camada="local")
        if tag not in installed:
            match = next((m for m in installed if m.startswith(tag)), None)
            tag = match or installed[0]
            mod_full = f"ollama/{tag}"

        # Evita estouro de contexto (HTTP 400): ~1.5 chars/token (pior caso), reserva p/ resposta
        orcamento = max(800, int((OLLAMA_NUM_CTX - 700) * 1.5))
        if len(prompt) > orcamento:
            metade = orcamento // 2
            prompt = prompt[:metade] + "\n[...truncado...]\n" + prompt[-metade:]
        if system_prompt and len(system_prompt) > orcamento // 3:
            system_prompt = system_prompt[: orcamento // 3]
        if history:
            history = history[-4:]

        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        if history:
            messages.extend(history)
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": tag,
            "messages": messages,
            "stream": False,
            "think": False,
            "options": {"temperature": 0.3, "num_ctx": OLLAMA_NUM_CTX, "num_predict": 512},
        }
        status, text = _http_request("POST", f"{base}/api/chat", json_body=payload, timeout=float(timeout))
        dt = round(time.time() - t0, 2)
        if status != 200:
            return ResultadoLLM(False, "", "local", mod_full, erro_tipo="error", erro_detalhe=f"HTTP {status}: {text[:200]}", latencia_s=dt, camada="local")
        reply = ((json.loads(text).get("message") or {}).get("content") or "").strip()
        if not reply:
            return ResultadoLLM(False, "", "local", mod_full, erro_tipo="error", erro_detalhe="Resposta vazia do Ollama", latencia_s=dt, camada="local")
        return ResultadoLLM(True, reply, "local", mod_full, latencia_s=dt, camada="local")
    except Exception as exc:
        dt = round(time.time() - t0, 2)
        return ResultadoLLM(False, "", "local", mod_full, erro_tipo="network", erro_detalhe=str(exc)[:240], latencia_s=dt, camada="local")


def chamar_anthropic_direto(prompt: str, api_key: str, modelo: Optional[str] = None) -> ResultadoLLM:
    mod = modelo or DEFAULT_MODELS["claude"]
    t0 = time.time()
    try:
        status, text = _http_request(
            "POST",
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json_body={
                "model": mod,
                "max_tokens": 4096,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=120.0,
        )
        dt = round(time.time() - t0, 2)
        if status == 200:
            data = json.loads(text)
            texto = "".join(part.get("text", "") for part in data.get("content", []) if part.get("type") == "text")
            return ResultadoLLM(True, texto, "claude", mod, latencia_s=dt, camada="claude")
        try:
            msg = json.loads(text).get("error", {}).get("message", text[:200])
        except Exception:
            msg = text[:200]
        tipo = "quota" if ("credit balance" in msg.lower() or status == 429 or is_quota_error(msg)) else "auth" if status == 401 else "error"
        logger.warning("Anthropic API erro (%s): %s", tipo, msg)
        return ResultadoLLM(False, "", "claude", mod, erro_tipo=tipo, erro_detalhe=msg, latencia_s=dt, camada="claude")
    except Exception as exc:
        dt = round(time.time() - t0, 2)
        logger.exception("Falha ao chamar Anthropic API")
        return ResultadoLLM(False, "", "claude", mod, erro_tipo="network", erro_detalhe=str(exc), latencia_s=dt, camada="claude")


def chamar_gemini_direto(prompt: str, api_key: str, modelo: Optional[str] = None) -> ResultadoLLM:
    mod = modelo or DEFAULT_MODELS["gemini"]
    t0 = time.time()
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{mod}:generateContent?key={api_key}"
        status, text = _http_request(
            "POST",
            url,
            json_body={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=120.0,
        )
        dt = round(time.time() - t0, 2)
        if status == 200:
            data = json.loads(text)
            partes = []
            for cand in data.get("candidates", []):
                for part in cand.get("content", {}).get("parts", []):
                    if "text" in part:
                        partes.append(part["text"])
            texto = "".join(partes)
            return ResultadoLLM(True, texto, "gemini", mod, latencia_s=dt, camada=model_to_tier(mod))
        try:
            msg = json.loads(text).get("error", {}).get("message", text[:200])
        except Exception:
            msg = text[:200]
        tipo = "quota" if status == 429 or is_quota_error(msg) else "auth" if status == 400 and "api_key" in msg.lower() else "error"
        logger.warning("Gemini API erro (%s): %s", tipo, msg)
        return ResultadoLLM(False, "", "gemini", mod, erro_tipo=tipo, erro_detalhe=msg, latencia_s=dt, camada=model_to_tier(mod))
    except Exception as exc:
        dt = round(time.time() - t0, 2)
        logger.exception("Falha ao chamar Gemini API")
        return ResultadoLLM(False, "", "gemini", mod, erro_tipo="network", erro_detalhe=str(exc), latencia_s=dt, camada=model_to_tier(mod))


def chamar_openai_direto(prompt: str, api_key: str, modelo: Optional[str] = None) -> ResultadoLLM:
    mod = modelo or DEFAULT_MODELS["gpt"]
    t0 = time.time()
    try:
        status, text = _http_request(
            "POST",
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json_body={
                "model": mod,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 4096,
            },
            timeout=120.0,
        )
        dt = round(time.time() - t0, 2)
        if status == 200:
            data = json.loads(text)
            texto = data.get("choices", [{}])[0].get("message", {}).get("content", "")
            return ResultadoLLM(True, texto, "gpt", mod, latencia_s=dt, camada="neon")
        try:
            msg = json.loads(text).get("error", {}).get("message", text[:200])
        except Exception:
            msg = text[:200]
        tipo = "quota" if status == 429 or is_quota_error(msg) or "billing" in msg.lower() else "auth" if status == 401 else "error"
        logger.warning("OpenAI API erro (%s): %s", tipo, msg)
        return ResultadoLLM(False, "", "gpt", mod, erro_tipo=tipo, erro_detalhe=msg, latencia_s=dt, camada="neon")
    except Exception as exc:
        dt = round(time.time() - t0, 2)
        logger.exception("Falha ao chamar OpenAI API")
        return ResultadoLLM(False, "", "gpt", mod, erro_tipo="network", erro_detalhe=str(exc), latencia_s=dt, camada="neon")


def _resolver_binario(nome_bin: str) -> Optional[str]:
    caminho = shutil.which(nome_bin)
    if caminho:
        return caminho
    extras = (
        Path("/usr/local/bin") / nome_bin,
        Path("/usr/bin") / nome_bin,
        Path.home() / ".local/bin" / nome_bin,
        Path.home() / ".npm-global/bin" / nome_bin,
    )
    for cand in extras:
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def _arquivo_tem_sessao_oauth(caminho: Path, provedor: str) -> bool:
    if not caminho.is_file() or caminho.stat().st_size == 0:
        return False
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except Exception:
        return False
    if not isinstance(dados, dict) or not dados:
        return False
    if provedor == "claude" and caminho.name == ".claude.json":
        return bool(dados.get("oauthAccount"))
    if provedor == "gemini" and caminho.name == "google_accounts.json":
        return bool(dados.get("active"))
    return True


def detectar_cli_oauth(provedor: str) -> tuple[bool, bool, str]:
    """Retorna (instalado, autenticado, detalhe) para o CLI OAuth do provedor."""
    spec = CLI_OAUTH_SPEC.get(provedor)
    if not spec:
        return False, False, "Provedor sem CLI OAuth configurado"
    binario = _resolver_binario(spec["bin"])
    if not binario:
        return False, False, f"{spec['nome']} não instalado"
    for arq in spec["auth_files"]:
        if _arquivo_tem_sessao_oauth(Path(arq).expanduser(), provedor):
            return True, True, f"{spec['nome']} autenticado via OAuth (assinatura Pro)"
    return True, False, f"{spec['nome']} instalado — aguardando login OAuth"


def chamar_cli_oauth(provedor: str, prompt: str, timeout: int = 180, cwd: Optional[str | Path] = None) -> ResultadoLLM:
    """Executa prompt em modo não-interativo no CLI OAuth oficial do provedor."""
    spec = CLI_OAUTH_SPEC.get(provedor)
    if not spec:
        return ResultadoLLM(False, "", provedor, "cli_oauth", erro_tipo="not_supported", erro_detalhe="Provedor sem CLI OAuth")
    binario = _resolver_binario(spec["bin"])
    if not binario:
        return ResultadoLLM(False, "", provedor, "cli_oauth", erro_tipo="not_installed", erro_detalhe=f"{spec['nome']} não instalado")

    env_exec = os.environ.copy()
    if provedor == "claude":
        # Remove a chave de API direta para forçar o uso da assinatura Pro via login OAuth do claude.ai
        env_exec.pop("ANTHROPIC_API_KEY", None)
        cmd = [binario, "--dangerously-skip-permissions", "-p", prompt]
    elif provedor == "gpt":
        cmd = [binario, "exec", "--dangerously-bypass-approvals-and-sandbox", "--skip-git-repo-check", prompt]
    else:
        env_exec["GEMINI_CLI_TRUST_WORKSPACE"] = "true"
        cmd = [binario, "--yolo", "-p", prompt]

    t0 = time.time()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env_exec,
            cwd=str(cwd) if cwd else None,
        )
        dt = round(time.time() - t0, 2)
        saida = (proc.stdout or "").strip()
        erro = (proc.stderr or "").strip()
        if proc.returncode == 0 and saida:
            if provedor == "gpt" and "--------" in saida:
                partes = saida.split("--------")
                texto_final = partes[-1].strip()
                if "tokens used" in texto_final:
                    texto_final = texto_final.split("tokens used")[0].strip()
                if texto_final.startswith("codex\n"):
                    texto_final = texto_final[6:].strip()
                saida = texto_final or saida
            if is_quota_error(saida) and len(saida) < 350:
                return ResultadoLLM(False, "", provedor, f"{spec['bin']}-oauth", erro_tipo="quota", erro_detalhe=saida[:240], latencia_s=dt)
            return ResultadoLLM(True, saida, provedor, f"{spec['bin']}-oauth", latencia_s=dt, camada=model_to_tier(provedor))
        low_err = (erro or saida).lower()
        if any(k in low_err for k in ("login", "auth", "unauthenticated", "sign in", "credential")):
            tipo = "auth"
        elif is_quota_error(low_err):
            tipo = "quota"
        else:
            tipo = "error"
        detalhe = (erro or saida or f"exit code {proc.returncode}")[:240]
        return ResultadoLLM(False, "", provedor, f"{spec['bin']}-oauth", erro_tipo=tipo, erro_detalhe=detalhe, latencia_s=dt)
    except subprocess.TimeoutExpired:
        dt = round(time.time() - t0, 2)
        return ResultadoLLM(False, "", provedor, f"{spec['bin']}-oauth", erro_tipo="timeout", erro_detalhe=f"Timeout após {timeout}s", latencia_s=dt)
    except Exception as exc:
        dt = round(time.time() - t0, 2)
        return ResultadoLLM(False, "", provedor, f"{spec['bin']}-oauth", erro_tipo="error", erro_detalhe=str(exc), latencia_s=dt)


def detectar_antigravity_cli() -> tuple[bool, bool, str]:
    """Retorna (instalado, disponivel, detalhe) para o Antigravity CLI (agy)."""
    bin_cfg = os.getenv("AGY_BIN", "agy").strip() or "agy"
    binario = bin_cfg if (os.path.isfile(bin_cfg) and os.access(bin_cfg, os.X_OK)) else _resolver_binario(Path(bin_cfg).name)
    if not binario:
        return False, False, "Antigravity CLI (agy) não instalado"
    return True, True, "Antigravity CLI (agy) ativo"


def chamar_antigravity_cli(
    prompt: str,
    timeout: int = 420,
    cwd: Optional[str | Path] = None,
    agy_mode: Optional[str] = None,
    model: Optional[str] = None,
    conversation_id: Optional[str] = None,
) -> ResultadoLLM:
    """Executa prompt em modo não-interativo no Antigravity CLI (agy)."""
    bin_cfg = os.getenv("AGY_BIN", "agy").strip() or "agy"
    binario = bin_cfg if (os.path.isfile(bin_cfg) and os.access(bin_cfg, os.X_OK)) else _resolver_binario(Path(bin_cfg).name)
    if not binario:
        return ResultadoLLM(False, "", "antigravity", model or "agy", erro_tipo="not_installed", erro_detalhe="Antigravity CLI (agy) não instalado")

    cmd = [
        binario,
        "--output-format",
        "json",
        "--dangerously-skip-permissions",
        "--print-timeout",
        f"{int(timeout)}s",
    ]
    if model and not is_ollama_model(model):
        cmd.extend(["--model", model])
    if agy_mode in ("plan", "auto", "accept-edits"):
        cmd.extend(["--mode", agy_mode])
    if conversation_id:
        cmd.extend(["--conversation", conversation_id])
    cmd.append(f"--print={prompt}")

    env_exec = os.environ.copy()
    env_exec["PATH"] = f"{Path.home() / '.local/bin'}:{env_exec.get('PATH', '')}"

    modelo_label = model or "antigravity-agy"
    camada_label = model_to_tier(modelo_label)
    t0 = time.time()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout + 15,
            env=env_exec,
            cwd=str(cwd) if cwd else None,
        )
        dt = round(time.time() - t0, 2)
        saida = (proc.stdout or "").strip()
        erro = (proc.stderr or "").strip()
        for line in reversed(saida.splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    data = json.loads(line)
                    resp = (data.get("response") or "").strip()
                    new_cid = str(data.get("conversation_id") or conversation_id or "")
                    status = (data.get("status") or "").upper()
                    err_msg = (data.get("error") or "").strip()
                    low_e = (err_msg or resp).lower()
                    is_q = is_quota_error(low_e)
                    if err_msg and is_q:
                        return ResultadoLLM(False, "", "antigravity", modelo_label, erro_tipo="quota", erro_detalhe=err_msg[:240], latencia_s=dt, conversation_id=new_cid, camada=camada_label)
                    if resp and not (status == "ERROR" and is_q):
                        return ResultadoLLM(True, resp, "antigravity", modelo_label, latencia_s=dt, conversation_id=new_cid, camada=camada_label)
                    if status == "ERROR" or err_msg:
                        tipo = "quota" if is_q else ("timeout" if "timeout" in low_e or "timed out" in low_e else "error")
                        return ResultadoLLM(False, "", "antigravity", modelo_label, erro_tipo=tipo, erro_detalhe=(err_msg or "erro interno")[:240], latencia_s=dt, conversation_id=new_cid, camada=camada_label)
                except json.JSONDecodeError:
                    continue
        low_err = (erro or saida).lower()
        tipo = "quota" if is_quota_error(low_err) else ("timeout" if "timeout" in low_err or "timed out" in low_err else "error")
        detalhe = (erro or saida or f"exit code {proc.returncode}")[:240]
        return ResultadoLLM(False, "", "antigravity", modelo_label, erro_tipo=tipo, erro_detalhe=detalhe, latencia_s=dt, conversation_id=conversation_id or "", camada=camada_label)
    except subprocess.TimeoutExpired:
        dt = round(time.time() - t0, 2)
        return ResultadoLLM(False, "", "antigravity", modelo_label, erro_tipo="timeout", erro_detalhe=f"Timeout após {timeout}s", latencia_s=dt, conversation_id=conversation_id or "", camada=camada_label)
    except Exception as exc:
        dt = round(time.time() - t0, 2)
        return ResultadoLLM(False, "", "antigravity", modelo_label, erro_tipo="error", erro_detalhe=str(exc), latencia_s=dt, conversation_id=conversation_id or "", camada=camada_label)


class CircuitBreakerPersistente:
    """Circuit breaker persistente em JSON compartilhado entre Studio e Bot Telegram."""

    def __init__(self, arquivo: Optional[Path] = None):
        env_path = os.getenv("ASSESSOR_CIRCUIT_BREAKER_FILE", "").strip()
        self.arquivo = Path(arquivo) if arquivo else (Path(env_path) if env_path else CIRCUIT_BREAKER_FILE)
        self._lock_file = self.arquivo.with_suffix(".lock")

    def _ler_dados(self) -> dict[str, dict[str, Any]]:
        if not self.arquivo.is_file():
            return {}
        try:
            data = json.loads(self.arquivo.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _gravar_dados(self, data: dict[str, dict[str, Any]]) -> None:
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.arquivo.with_name(f".{self.arquivo.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.arquivo)

    def _com_lock(self, fn):
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        with open(self._lock_file, "a+", encoding="utf-8") as lf:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
            try:
                return fn()
            finally:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

    @staticmethod
    def _norm(chave: str) -> str:
        return (chave or "").strip().lower()

    def esta_aberto(self, chave: str) -> bool:
        k = self._norm(chave)
        if not k:
            return False
        data = self._ler_dados()
        entry = data.get(k)
        if not isinstance(entry, dict):
            return False
        bloqueado_ate = float(entry.get("bloqueado_ate") or 0)
        return time.time() < bloqueado_ate

    def tempo_restante(self, chave: str) -> float:
        k = self._norm(chave)
        if not k:
            return 0.0
        entry = self._ler_dados().get(k) or {}
        rest = float(entry.get("bloqueado_ate") or 0) - time.time()
        return round(max(0.0, rest), 1)

    def definir_cooldown(
        self,
        chave: str,
        segundos: float,
        motivo: str = "cooldown manual",
        tipo: str = "quota",
    ) -> dict[str, Any]:
        k = self._norm(chave)
        if not k:
            return {}

        def _op() -> dict[str, Any]:
            data = self._ler_dados()
            atual = data.get(k) if isinstance(data.get(k), dict) else {}
            now = time.time()
            entry = {
                "estado": "open" if segundos > 0 else "closed",
                "falhas_consecutivas": int(atual.get("falhas_consecutivas", 0)) + (1 if segundos > 0 else 0),
                "bloqueado_ate": (now + float(segundos)) if segundos > 0 else 0.0,
                "ultimo_erro_tipo": tipo,
                "ultimo_erro_detalhe": (motivo or "")[:200],
                "atualizado_em": now,
            }
            data[k] = entry
            self._gravar_dados(data)
            return entry

        return self._com_lock(_op)

    def registrar_sucesso(self, chave: str) -> None:
        k = self._norm(chave)
        if not k:
            return

        def _op() -> None:
            data = self._ler_dados()
            atual = data.get(k)
            if isinstance(atual, dict) and (atual.get("estado") != "closed" or atual.get("falhas_consecutivas", 0) > 0):
                data[k] = {
                    "estado": "closed",
                    "falhas_consecutivas": 0,
                    "bloqueado_ate": 0.0,
                    "ultimo_erro_tipo": "",
                    "ultimo_erro_detalhe": "",
                    "atualizado_em": time.time(),
                }
                self._gravar_dados(data)

        self._com_lock(_op)

    def registrar_falha(
        self,
        chave: str,
        erro_tipo: str = "error",
        detalhe: str = "",
        cooldown_s: Optional[float] = None,
    ) -> dict[str, Any]:
        k = self._norm(chave)
        if not k:
            return {}

        def _op() -> dict[str, Any]:
            data = self._ler_dados()
            atual = data.get(k) if isinstance(data.get(k), dict) else {}
            falhas = int(atual.get("falhas_consecutivas", 0)) + 1
            now = time.time()
            tipo = (erro_tipo or "error").strip().lower()

            if cooldown_s is not None:
                dur = float(cooldown_s)
            elif tipo == "quota":
                dur = min(900.0, 300.0 * falhas)
            elif tipo == "auth":
                dur = 600.0
            elif tipo in ("not_installed", "not_supported"):
                dur = 300.0
            elif falhas >= 2:
                dur = min(300.0, 120.0 * (falhas - 1))
            else:
                dur = 0.0

            entry = {
                "estado": "open" if dur > 0 else "closed",
                "falhas_consecutivas": falhas,
                "bloqueado_ate": (now + dur) if dur > 0 else float(atual.get("bloqueado_ate") or 0.0),
                "ultimo_erro_tipo": tipo,
                "ultimo_erro_detalhe": (detalhe or "")[:200],
                "atualizado_em": now,
            }
            data[k] = entry
            self._gravar_dados(data)
            return entry

        return self._com_lock(_op)

    def resetar(self, chave: Optional[str] = None) -> None:
        def _op() -> None:
            if chave is None:
                self._gravar_dados({})
                return
            data = self._ler_dados()
            if data.pop(self._norm(chave), None) is not None:
                self._gravar_dados(data)

        self._com_lock(_op)

    def resumo(self) -> dict[str, dict[str, Any]]:
        now = time.time()
        data = self._ler_dados()
        out: dict[str, dict[str, Any]] = {}
        for k, entry in data.items():
            if not isinstance(entry, dict):
                continue
            ate = float(entry.get("bloqueado_ate") or 0.0)
            rest = round(max(0.0, ate - now), 1)
            estado = "open" if rest > 0 else ("half_open" if entry.get("estado") == "open" else "closed")
            out[k] = {
                "estado": estado,
                "restante_s": rest,
                "falhas": int(entry.get("falhas_consecutivas", 0)),
                "ultimo_erro_tipo": entry.get("ultimo_erro_tipo", ""),
                "ultimo_erro_detalhe": entry.get("ultimo_erro_detalhe", ""),
            }
        return out


class MotorMultiLLM:
    """Motor central unificado: roteamento por camada + fallback + circuit breaker persistente."""

    def __init__(self, circuit_file: Optional[Path] = None):
        self.circuit_breaker = CircuitBreakerPersistente(circuit_file)

    def definir_cooldown(
        self,
        provedor: str,
        segundos: float,
        motivo: str = "cooldown",
        tipo: str = "quota",
    ) -> None:
        self.circuit_breaker.definir_cooldown(provedor, segundos, motivo=motivo, tipo=tipo)
        logger.info("Circuit breaker aberto para %s por %ss (%s)", provedor, segundos, tipo)

    def em_cooldown(self, provedor: str) -> bool:
        return self.circuit_breaker.esta_aberto(provedor)

    def registrar_sucesso(self, chave: str) -> None:
        self.circuit_breaker.registrar_sucesso(chave)

    def registrar_falha(
        self,
        chave: str,
        erro_tipo: str = "error",
        detalhe: str = "",
        cooldown_s: Optional[float] = None,
    ) -> dict[str, Any]:
        entry = self.circuit_breaker.registrar_falha(chave, erro_tipo=erro_tipo, detalhe=detalhe, cooldown_s=cooldown_s)
        if entry.get("estado") == "open":
            logger.warning("Circuit breaker ABERTO para %s (%s): %s", chave, erro_tipo, detalhe[:140])
        return entry

    def modelo_disponivel(self, modelo: str) -> bool:
        if not modelo:
            return True
        if self.em_cooldown(modelo):
            return False
        prov = model_to_provider(modelo)
        if prov == "local" and self.em_cooldown("local"):
            return False
        return True

    def tier_disponivel(self, tier: Optional[str]) -> bool:
        if not tier:
            return True
        mod = tier_to_model(tier)
        if not self.modelo_disponivel(mod):
            return False
        if tier in ("claude", "local") and self.em_cooldown(tier):
            return False
        return True

    def estado_circuit_breaker(self) -> dict[str, dict[str, Any]]:
        return self.circuit_breaker.resumo()

    def obter_ordem_fallback(self) -> list[str]:
        raw = os.getenv("LLM_FALLBACK_ORDER", "").strip()
        if raw:
            ordem = [p.strip().lower() for p in raw.split(",") if p.strip()]
        else:
            primary = os.getenv("LLM_PRIMARY_PROVIDER", "claude").strip().lower()
            todos = ["claude", "gemini", "gpt", "local"]
            ordem = [primary] + [p for p in todos if p != primary]
        return ordem

    def executar_com_fallback(self, prompt: str, ordem: Optional[list[str]] = None, cwd: Optional[str | Path] = None) -> ResultadoLLM:
        fila = ordem or self.obter_ordem_fallback()
        ultimo = ResultadoLLM(False, "", "nenhum", "", erro_tipo="unavailable", erro_detalhe="Nenhum provedor disponível")
        for prov in fila:
            if self.em_cooldown(prov):
                continue
            if prov == "local":
                res = chamar_ollama_local(prompt)
                if res.sucesso:
                    self.registrar_sucesso("local")
                    return res
                ultimo = res
                self.registrar_falha("local", res.erro_tipo, res.erro_detalhe)
                continue
            if prov in CLI_OAUTH_SPEC:
                inst, auth, _ = detectar_cli_oauth(prov)
                if inst and auth:
                    res = chamar_cli_oauth(prov, prompt, cwd=cwd)
                    if res.sucesso:
                        self.registrar_sucesso(prov)
                        return res
                    ultimo = res
                    self.registrar_falha(prov, res.erro_tipo, res.erro_detalhe)
                    continue
            if prov == "claude" and os.getenv("ANTHROPIC_API_KEY", "").strip():
                res = chamar_anthropic_direto(prompt, os.getenv("ANTHROPIC_API_KEY", "").strip())
            elif prov == "gemini" and os.getenv("GEMINI_API_KEY", "").strip():
                res = chamar_gemini_direto(prompt, os.getenv("GEMINI_API_KEY", "").strip())
            elif prov == "gpt" and os.getenv("OPENAI_API_KEY", "").strip():
                res = chamar_openai_direto(prompt, os.getenv("OPENAI_API_KEY", "").strip())
            else:
                continue
            if res.sucesso:
                self.registrar_sucesso(prov)
                return res
            ultimo = res
            self.registrar_falha(prov, res.erro_tipo, res.erro_detalhe)
        return ultimo

    def executar_roteado(self, prompt: str, *args: Any, **kw: Any) -> ResultadoLLM:
        """Wrapper com cache semântico para chamadas sem estado (sem cwd/agy_mode/conversa)."""
        from . import cache_semantico as _cs

        usa = not (kw.get("cwd") or kw.get("agy_mode") or kw.get("conversation_id")) and not args
        if usa and os.getenv("CACHE_SEMANTICO", "1") != "0":
            hit = _cs.buscar(prompt)
            if hit:
                return ResultadoLLM(True, hit["texto"], "cache", hit.get("modelo", ""), camada="cache",
                                    tentativas=[{"via": "cache", "ok": True, "sim": hit["similaridade"]}])
        res = self._executar_roteado_impl(prompt, *args, **kw)
        if usa and res.sucesso and res.texto and res.provedor != "cache":
            _cs.guardar(prompt, res.texto, res.modelo)
        return res

    def _executar_roteado_impl(
        self,
        prompt: str,
        tier: Optional[str] = None,
        provider: str = "auto",
        cwd: Optional[str | Path] = None,
        agy_mode: Optional[str] = None,
        timeout: int = 420,
        prefer_oauth: bool = False,
        allow_local: bool = True,
        model_override: Optional[str] = None,
        conversation_id: Optional[str] = None,
        exclude_gpt: bool = False,
    ) -> ResultadoLLM:
        """Executa conectando a camada escolhida pelo Seletor ao modelo real com circuit breaker persistente."""
        pref = (provider or "auto").strip().lower()
        tentativas: list[dict[str, Any]] = []
        oauth_tentados: set[str] = set()
        ultimo = ResultadoLLM(
            False,
            "",
            "nenhum",
            model_override or tier_to_model(tier),
            erro_tipo="unavailable",
            erro_detalhe="Nenhum provedor disponível",
            camada=tier or "",
        )

        # 1) Provedor explícito OAuth (claude / gemini / gpt) quando não está em agy plan
        if pref in CLI_OAUTH_SPEC and agy_mode != "plan":
            cb_oauth = f"oauth:{pref}"
            if not self.em_cooldown(cb_oauth) and not self.em_cooldown(pref):
                inst, auth, _ = detectar_cli_oauth(pref)
                if inst and auth:
                    oauth_tentados.add(pref)
                    res = chamar_cli_oauth(pref, prompt, timeout=timeout, cwd=cwd)
                    tentativas.append({"via": "cli_oauth", "alvo": pref, "ok": res.sucesso, "erro": res.erro_tipo})
                    if res.sucesso and res.texto and not is_quota_error(res.texto[:300]):
                        self.registrar_sucesso(cb_oauth)
                        self.registrar_sucesso(pref)
                        res.camada = tier or model_to_tier(res.modelo)
                        res.tentativas = tentativas
                        return res
                    self.registrar_falha(cb_oauth, res.erro_tipo or "error", res.erro_detalhe)
                    if res.erro_tipo == "quota":
                        self.registrar_falha(pref, "quota", res.erro_detalhe)
                    ultimo = res

        # 2) Fila ordenada de modelos reais pela camada do Seletor
        cadeia = obter_cadeia_modelos(
            tier=tier,
            provider=pref,
            start_model=model_override,
            include_local=allow_local or pref == "local",
            exclude_gpt=exclude_gpt,
        )

        _inst_ag, agy_ok, _det_ag = detectar_antigravity_cli()
        modelos_abertos: list[str] = []

        def _executar_candidato(model: str) -> Optional[ResultadoLLM]:
            nonlocal ultimo
            if is_ollama_model(model):
                res_loc = chamar_ollama_local(prompt, modelo=model, timeout=min(timeout, 120))
                tentativas.append({"via": "ollama", "alvo": model, "ok": res_loc.sucesso, "erro": res_loc.erro_tipo})
                if res_loc.sucesso and res_loc.texto:
                    self.registrar_sucesso("local")
                    self.registrar_sucesso(model)
                    res_loc.tentativas = tentativas
                    return res_loc
                self.registrar_falha("local", res_loc.erro_tipo, res_loc.erro_detalhe)
                self.registrar_falha(model, res_loc.erro_tipo, res_loc.erro_detalhe)
                ultimo = res_loc
                return None

            prov = model_to_provider(model)
            # Opcional: OAuth prioritário antes do agy
            if prefer_oauth and agy_mode is None and prov in CLI_OAUTH_SPEC and prov not in oauth_tentados:
                cb_oauth = f"oauth:{prov}"
                if not self.em_cooldown(cb_oauth) and not self.em_cooldown(prov):
                    inst_o, auth_o, _ = detectar_cli_oauth(prov)
                    if inst_o and auth_o:
                        oauth_tentados.add(prov)
                        res_o = chamar_cli_oauth(prov, prompt, timeout=timeout, cwd=cwd)
                        tentativas.append({"via": "cli_oauth", "alvo": prov, "ok": res_o.sucesso, "erro": res_o.erro_tipo})
                        if res_o.sucesso and res_o.texto and not is_quota_error(res_o.texto[:300]):
                            self.registrar_sucesso(cb_oauth)
                            self.registrar_sucesso(prov)
                            res_o.camada = tier or model_to_tier(model)
                            res_o.tentativas = tentativas
                            return res_o
                        self.registrar_falha(cb_oauth, res_o.erro_tipo or "error", res_o.erro_detalhe)
                        if res_o.erro_tipo == "quota":
                            self.registrar_falha(prov, "quota", res_o.erro_detalhe)
                        ultimo = res_o

            # Chamada principal via Antigravity CLI com --model explícito da camada
            if agy_ok:
                res_ag = chamar_antigravity_cli(
                    prompt,
                    timeout=timeout,
                    cwd=cwd,
                    agy_mode=agy_mode,
                    model=model,
                    conversation_id=conversation_id,
                )
                tentativas.append({"via": "antigravity", "alvo": model, "ok": res_ag.sucesso, "erro": res_ag.erro_tipo})
                if res_ag.sucesso and res_ag.texto and not (len(res_ag.texto) < 350 and is_quota_error(res_ag.texto)):
                    self.registrar_sucesso(model)
                    self.registrar_sucesso(prov)
                    res_ag.camada = model_to_tier(model)
                    res_ag.tentativas = tentativas
                    return res_ag
                err_t = res_ag.erro_tipo or ("quota" if is_quota_error(res_ag.erro_detalhe or res_ag.texto) else "error")
                self.registrar_falha(model, err_t, res_ag.erro_detalhe)
                ultimo = res_ag

            # Fallback OAuth do mesmo provedor se Antigravity falhou
            if prov in CLI_OAUTH_SPEC and prov not in oauth_tentados and agy_mode != "plan":
                cb_oauth = f"oauth:{prov}"
                if not self.em_cooldown(cb_oauth):
                    inst_o, auth_o, _ = detectar_cli_oauth(prov)
                    if inst_o and auth_o:
                        oauth_tentados.add(prov)
                        res_o = chamar_cli_oauth(prov, prompt, timeout=timeout, cwd=cwd)
                        tentativas.append({"via": "cli_oauth_fallback", "alvo": prov, "ok": res_o.sucesso, "erro": res_o.erro_tipo})
                        if res_o.sucesso and res_o.texto and not is_quota_error(res_o.texto[:300]):
                            self.registrar_sucesso(cb_oauth)
                            self.registrar_sucesso(prov)
                            res_o.camada = model_to_tier(model)
                            res_o.tentativas = tentativas
                            return res_o
                        self.registrar_falha(cb_oauth, res_o.erro_tipo or "error", res_o.erro_detalhe)
                        ultimo = res_o
            return None

        for model in cadeia:
            if not self.modelo_disponivel(model):
                modelos_abertos.append(model)
                tentativas.append({"via": "circuit_breaker", "alvo": model, "ok": False, "erro": "open"})
                continue
            ok_res = _executar_candidato(model)
            if ok_res is not None:
                return ok_res

        # 3) Fallback para APIs diretas / OAuth remanescentes
        ordem_fb = [p for p in self.obter_ordem_fallback() if p not in oauth_tentados and (allow_local or p != "local")]
        if ordem_fb:
            res_fb = self.executar_com_fallback(prompt, ordem=ordem_fb, cwd=cwd)
            if res_fb.sucesso and res_fb.texto:
                res_fb.tentativas = tentativas + [{"via": "fallback_api", "alvo": res_fb.modelo, "ok": True, "erro": ""}]
                return res_fb
            if res_fb.erro_detalhe and ultimo.erro_tipo == "unavailable":
                ultimo = res_fb

        # 4) Última tentativa de emergência se TODOS os modelos estavam em circuit breaker aberto
        if modelos_abertos and not any(t.get("via") in ("antigravity", "cli_oauth", "ollama") for t in tentativas):
            melhor = min(modelos_abertos, key=lambda m: self.circuit_breaker.tempo_restante(m))
            ok_res = _executar_candidato(melhor)
            if ok_res is not None:
                return ok_res

        ultimo.tentativas = tentativas
        return ultimo

    def status_completo(self) -> list[StatusProvedor]:
        anthropic_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
        openai_key = os.getenv("OPENAI_API_KEY", "").strip()

        lista = []
        # Claude
        inst_c, auth_c, det_cli_c = detectar_cli_oauth("claude")
        if inst_c and auth_c:
            lista.append(StatusProvedor("claude", True, "cli_oauth", True, det_cli_c, "claude-oauth"))
        else:
            ok_c, det_c = testar_conexao_anthropic(anthropic_key)
            modo_c = "api_direta" if anthropic_key else ("cli_oauth_pendente" if inst_c else "antigravity")
            if not anthropic_key:
                det_c = f"{det_cli_c}; fallback via Antigravity" if inst_c else f"Via Antigravity ({TIER_MODEL_MAP['claude']}); chave direta ANTHROPIC_API_KEY vazia"
            lista.append(StatusProvedor("claude", True, modo_c, ok_c, det_c, DEFAULT_MODELS["claude"]))

        # Gemini
        inst_g, auth_g, det_cli_g = detectar_cli_oauth("gemini")
        if inst_g and auth_g:
            lista.append(StatusProvedor("gemini", True, "cli_oauth", True, det_cli_g, "gemini-oauth"))
        else:
            ok_g, det_g = testar_conexao_gemini(gemini_key)
            modo_g = "api_direta" if gemini_key else ("cli_oauth_pendente" if inst_g else "antigravity")
            if not gemini_key:
                det_g = f"{det_cli_g}; ativo via Antigravity" if inst_g else f"Via Antigravity ({TIER_MODEL_MAP['neon']} / {TIER_MODEL_MAP['flash']}); GEMINI_API_KEY vazia"
                ok_g = True
            lista.append(StatusProvedor("gemini", True, modo_g, ok_g, det_g, DEFAULT_MODELS["gemini_agy"]))

        # GPT
        inst_o, auth_o, det_cli_o = detectar_cli_oauth("gpt")
        if inst_o and auth_o:
            lista.append(StatusProvedor("gpt", True, "cli_oauth", True, det_cli_o, "codex-oauth"))
        else:
            ok_gpt, det_gpt = testar_conexao_openai(openai_key)
            modo_gpt = "api_direta" if openai_key else ("cli_oauth_pendente" if inst_o else "antigravity")
            if not openai_key and inst_o:
                det_gpt = det_cli_o
            lista.append(StatusProvedor("gpt", True, modo_gpt, ok_gpt, det_gpt, DEFAULT_MODELS["gpt"]))

        # Ollama local
        ok_ol, det_ol = testar_conexao_ollama()
        lista.append(StatusProvedor("local", True, "local", ok_ol, det_ol, DEFAULT_MODELS["local"]))

        return lista


# Instância global singleton compartilhada (persistente em disco via circuit_breaker.json)
motor_llm = MotorMultiLLM()
