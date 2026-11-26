"""Motor Multi-LLM Unificado do Assessor de Programação.

Suporte completo a Claude (Anthropic API + Antigravity), Gemini (Google AI Studio + Antigravity),
OpenAI GPT (OpenAI Platform + Antigravity) e Ollama local.
Implementa fallback automático transparente sem mascarar causas de erro.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

logger = logging.getLogger("assessor.provedores")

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
                # Remove tokens used footer se houver
                if "tokens used" in texto_final:
                    texto_final = texto_final.split("tokens used")[0].strip()
                if texto_final.startswith("codex\n"):
                    texto_final = texto_final[6:].strip()
                saida = texto_final or saida
            return ResultadoLLM(True, saida, provedor, f"{spec['bin']}-oauth", latencia_s=dt)
        low_err = (erro or saida).lower()
        if any(k in low_err for k in ("login", "auth", "unauthenticated", "sign in", "credential")):
            tipo = "auth"
        elif any(k in low_err for k in ("quota", "rate limit", "limit reached", "429")):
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
) -> ResultadoLLM:
    """Executa prompt em modo não-interativo no Antigravity CLI (agy)."""
    bin_cfg = os.getenv("AGY_BIN", "agy").strip() or "agy"
    binario = bin_cfg if (os.path.isfile(bin_cfg) and os.access(bin_cfg, os.X_OK)) else _resolver_binario(Path(bin_cfg).name)
    if not binario:
        return ResultadoLLM(False, "", "antigravity", "agy", erro_tipo="not_installed", erro_detalhe="Antigravity CLI (agy) não instalado")

    cmd = [
        binario,
        "--output-format",
        "json",
        "--dangerously-skip-permissions",
        "--print-timeout",
        f"{int(timeout)}s",
    ]
    if model:
        cmd.extend(["--model", model])
    if agy_mode in ("plan", "auto", "accept-edits"):
        cmd.extend(["--mode", agy_mode])
    cmd.append(f"--print={prompt}")

    env_exec = os.environ.copy()
    env_exec["PATH"] = f"{Path.home() / '.local/bin'}:{env_exec.get('PATH', '')}"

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
                    status = (data.get("status") or "").upper()
                    err_msg = (data.get("error") or "").strip()
                    low_e = (err_msg or resp).lower()
                    is_q = any(k in low_e for k in ("quota", "rate limit", "limit reached", "429", "exhausted", "overloaded"))
                    if err_msg and is_q:
                        return ResultadoLLM(False, "", "antigravity", model or "antigravity-agy", erro_tipo="quota", erro_detalhe=err_msg[:240], latencia_s=dt)
                    if resp and not (status == "ERROR" and is_q):
                        return ResultadoLLM(True, resp, "antigravity", model or "antigravity-agy", latencia_s=dt)
                    if status == "ERROR" or err_msg:
                        tipo = "quota" if is_q else ("timeout" if "timeout" in low_e or "timed out" in low_e else "error")
                        return ResultadoLLM(False, "", "antigravity", model or "antigravity-agy", erro_tipo=tipo, erro_detalhe=(err_msg or "erro interno")[:240], latencia_s=dt)
                except json.JSONDecodeError:
                    continue
        low_err = (erro or saida).lower()
        tipo = "quota" if any(k in low_err for k in ("quota", "rate limit", "429", "exhausted")) else "error"
        detalhe = (erro or saida or f"exit code {proc.returncode}")[:240]
        return ResultadoLLM(False, "", "antigravity", model or "antigravity-agy", erro_tipo=tipo, erro_detalhe=detalhe, latencia_s=dt)
    except subprocess.TimeoutExpired:
        dt = round(time.time() - t0, 2)
        return ResultadoLLM(False, "", "antigravity", model or "antigravity-agy", erro_tipo="timeout", erro_detalhe=f"Timeout após {timeout}s", latencia_s=dt)
    except Exception as exc:
        dt = round(time.time() - t0, 2)
        return ResultadoLLM(False, "", "antigravity", model or "antigravity-agy", erro_tipo="error", erro_detalhe=str(exc), latencia_s=dt)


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

    def executar_com_fallback(self, prompt: str, ordem: Optional[list[str]] = None) -> ResultadoLLM:
        fila = ordem or self.obter_ordem_fallback()
        ultimo = ResultadoLLM(False, "", "nenhum", "", erro_tipo="unavailable", erro_detalhe="Nenhum provedor disponível")
        for prov in fila:
            if self.em_cooldown(prov):
                continue
            if prov in CLI_OAUTH_SPEC:
                inst, auth, _ = detectar_cli_oauth(prov)
                if inst and auth:
                    res = chamar_cli_oauth(prov, prompt)
                    if res.sucesso:
                        return res
                    ultimo = res
                    if res.erro_tipo == "quota":
                        self.definir_cooldown(prov, 300.0)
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
                return res
            ultimo = res
            if res.erro_tipo == "quota":
                self.definir_cooldown(prov, 300.0)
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
                det_c = f"{det_cli_c}; fallback via Antigravity" if inst_c else "Via Antigravity (claude-sonnet-5-5-medium); chave direta ANTHROPIC_API_KEY vazia"
            lista.append(StatusProvedor("claude", True, modo_c, ok_c, det_c, DEFAULT_MODELS["claude"]))

        # Gemini
        inst_g, auth_g, det_cli_g = detectar_cli_oauth("gemini")
        if inst_g and auth_g:
            lista.append(StatusProvedor("gemini", True, "cli_oauth", True, det_cli_g, "gemini-oauth"))
        else:
            ok_g, det_g = testar_conexao_gemini(gemini_key)
            modo_g = "api_direta" if gemini_key else ("cli_oauth_pendente" if inst_g else "antigravity")
            if not gemini_key:
                det_g = f"{det_cli_g}; ativo via Antigravity" if inst_g else "Via Antigravity (gemini-4-neon-medium / gemini-3.8-flash); GEMINI_API_KEY vazia"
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


# Instância global singleton
motor_llm = MotorMultiLLM()
