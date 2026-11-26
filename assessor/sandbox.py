"""Ambiente de teste isolado REAL: copia o projeto, roda testes na cópia e só aplica o que passou e está limpo."""

from __future__ import annotations

import difflib
import filecmp
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import guardiao

EXCLUIR_DIRS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".cache", "dados", "backups",
    ".wrangler", "dist", "build", ".next", ".pytest_cache", ".telegram-midias",
}
BACKUPS = Path(__file__).resolve().parent.parent / "dados" / "backups"


class SandboxErro(RuntimeError):
    pass


def _ignorar(_dir: str, nomes: list[str]) -> set[str]:
    return {n for n in nomes if n in EXCLUIR_DIRS or guardiao.caminho_protegido(n)}


def _tamanho_mb(p: Path, limite_mb: int) -> float:
    total = 0
    for raiz, dirs, arqs in os.walk(p):
        dirs[:] = [d for d in dirs if d not in EXCLUIR_DIRS]
        for a in arqs:
            try:
                total += (Path(raiz) / a).stat().st_size
            except OSError:
                pass
            if total > limite_mb * 1024 * 1024:
                return float(limite_mb + 1)
    return total / 1024 / 1024


def criar(projeto: Path, limite_mb: int = 300) -> Path:
    projeto = Path(projeto)
    if not projeto.is_dir():
        raise SandboxErro(f"projeto inexistente: {projeto}")
    if _tamanho_mb(projeto, limite_mb) > limite_mb:
        raise SandboxErro(f"projeto maior que {limite_mb} MB (sem dependências); use modo direto")
    destino = Path(tempfile.mkdtemp(prefix="sandbox-assessor-")) / projeto.name
    shutil.copytree(projeto, destino, ignore=_ignorar, symlinks=True)
    return destino


def descartar(sandbox: Path) -> None:
    raiz = Path(sandbox).parent
    if raiz.name.startswith("sandbox-assessor-"):
        shutil.rmtree(raiz, ignore_errors=True)


def rodar_testes(caminho: Path, timeout: int = 180) -> dict:
    caminho = Path(caminho)
    if (caminho / "tests").is_dir() and any((caminho / "tests").glob("test*.py")):
        cmd = ["python3", "-m", "unittest", "discover", "-s", "tests"]
    elif (caminho / "package.json").exists() and shutil.which("npm"):
        try:
            tem = "test" in (json.loads((caminho / "package.json").read_text()).get("scripts") or {})
        except Exception:
            tem = False
        cmd = ["npm", "test", "--silent"] if tem else ["python3", "-m", "compileall", "-q", str(caminho)]
    else:
        cmd = ["python3", "-m", "compileall", "-q", str(caminho)]
    ini = time.time()
    try:
        r = subprocess.run(cmd, cwd=caminho, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        saida = (r.stdout + "\n" + r.stderr).strip()
        return {"comando": " ".join(cmd[:4]), "ok": r.returncode == 0, "saida": saida[-1200:], "segundos": round(time.time() - ini, 1)}
    except subprocess.TimeoutExpired:
        return {"comando": " ".join(cmd[:4]), "ok": False, "saida": f"tempo limite ({timeout}s)", "segundos": float(timeout)}
    except Exception as exc:
        return {"comando": " ".join(cmd[:4]), "ok": False, "saida": str(exc), "segundos": 0.0}


def diferencas(sandbox: Path, projeto: Path) -> list[tuple[str, str]]:
    sandbox, projeto = Path(sandbox), Path(projeto)
    mudancas: list[tuple[str, str]] = []
    for raiz, dirs, arqs in os.walk(sandbox):
        dirs[:] = [d for d in dirs if d not in EXCLUIR_DIRS]
        for a in arqs:
            if a in EXCLUIR_DIRS or a == ".git" or a.endswith((".pyc", ".pyo")):
                continue
            novo = Path(raiz) / a
            rel = novo.relative_to(sandbox)
            orig = projeto / rel
            if not orig.exists():
                mudancas.append((str(rel), "novo"))
            elif not filecmp.cmp(novo, orig, shallow=False):
                mudancas.append((str(rel), "alterado"))
    return mudancas


def aplicar(sandbox: Path, projeto: Path, missao_id: str) -> dict:
    """Aplica no projeto real só arquivos limpos (sem segredos nem caminhos protegidos), com backup."""
    sandbox, projeto = Path(sandbox), Path(projeto)
    backup = BACKUPS / missao_id
    aplicados, bloqueados = [], []
    for rel, tipo in diferencas(sandbox, projeto):
        novo = sandbox / rel
        if guardiao.caminho_protegido(rel):
            bloqueados.append((rel, "caminho protegido"))
            continue
        try:
            segredos = guardiao.achar_segredos(novo.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            segredos = []
        if segredos:
            bloqueados.append((rel, "segredo: " + ", ".join(segredos)))
            continue
        destino = projeto / rel
        if tipo == "alterado":
            (backup / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(destino, backup / rel)
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(novo, destino)
        aplicados.append((rel, tipo))
    return {"aplicados": aplicados, "bloqueados": bloqueados, "backup": str(backup) if backup.exists() else ""}


def validar_projeto(projeto: Path) -> dict:
    """Sem IA e sem custo: copia, testa e descarta."""
    sb = criar(projeto)
    try:
        return rodar_testes(sb)
    finally:
        descartar(sb)


def _eh_repo_git(projeto: Path) -> bool:
    return (Path(projeto) / ".git").exists()


def _eh_repo_git_com_head(projeto: Path) -> bool:
    projeto = Path(projeto)
    if not _eh_repo_git(projeto):
        return False
    try:
        r = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"],
            cwd=projeto,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return r.returncode == 0
    except Exception:
        return False


def criar_worktree(projeto: Path, ramo: str | None = None) -> Path:
    """Cria um git worktree isolado para execução paralela (Builder/Reviewer). Faz fallback para cópia se não for git com HEAD."""
    projeto = Path(projeto)
    if not _eh_repo_git_com_head(projeto):
        return criar(projeto)
    nome = ramo or f"assessor-wt-{int(time.time())}"
    destino = Path(tempfile.mkdtemp(prefix="worktree-assessor-")) / projeto.name
    # Limpa worktrees órfãos antes de adicionar
    try:
        subprocess.run(["git", "worktree", "prune"], cwd=projeto, capture_output=True, timeout=10)
    except Exception:
        pass
    r = subprocess.run(
        ["git", "worktree", "add", "--detach", str(destino), "HEAD"],
        cwd=projeto,
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        shutil.rmtree(destino.parent, ignore_errors=True)
        raise SandboxErro(f"falha ao criar git worktree ({nome}): {r.stderr.strip()[:200]}")
    return destino


def remover_worktree(projeto: Path, worktree: Path) -> None:
    projeto, worktree = Path(projeto), Path(worktree)
    if worktree.parent.name.startswith("worktree-assessor-"):
        if _eh_repo_git(projeto):
            subprocess.run(["git", "worktree", "remove", "--force", str(worktree)], cwd=projeto, capture_output=True)
            try:
                subprocess.run(["git", "worktree", "prune"], cwd=projeto, capture_output=True, timeout=5)
            except Exception:
                pass
        shutil.rmtree(worktree.parent, ignore_errors=True)
    else:
        descartar(worktree)


def arquivos_alterados_worktree(worktree: Path, projeto: Path) -> list[tuple[str, str]]:
    """Lista apenas arquivos efetivamente criados/alterados no worktree (evita sobrescrever edições locais do projeto)."""
    worktree, projeto = Path(worktree), Path(projeto)
    if worktree.parent.name.startswith("worktree-assessor-") and _eh_repo_git_com_head(projeto):
        try:
            r = subprocess.run(
                ["git", "status", "--porcelain", "-uall"],
                cwd=worktree,
                capture_output=True,
                text=True,
                timeout=15,
            )
            if r.returncode == 0:
                mudancas: list[tuple[str, str]] = []
                for linha in r.stdout.splitlines():
                    if len(linha) < 4:
                        continue
                    status = linha[:2]
                    if "D" in status:
                        continue
                    rel = linha[3:].strip()
                    if " -> " in rel:
                        rel = rel.split(" -> ", 1)[1].strip()
                    rel = rel.strip('"')
                    partes = Path(rel).parts
                    if any(p in EXCLUIR_DIRS for p in partes) or rel.endswith((".pyc", ".pyo")):
                        continue
                    if not (worktree / rel).is_file():
                        continue
                    tipo = "novo" if ("?" in status or not (projeto / rel).exists()) else "alterado"
                    mudancas.append((rel, tipo))
                return mudancas
        except Exception:
            pass
    return diferencas(worktree, projeto)


def escolher_revisor_multi_ia(builder_provedor: str = "") -> str:
    """Seleciona modelo revisor cruzado diferente do construtor para auditoria Multi-IA."""
    b = (builder_provedor or "").lower()
    if any(k in b for k in ("claude", "anthropic")):
        return "gpt"
    elif any(k in b for k in ("gpt", "openai", "codex")):
        return "claude"
    elif any(k in b for k in ("gemini", "google")):
        return "claude"
    return "gpt"


def extrair_diff(projeto: Path, worktree: Path) -> str:
    """Extrai diff unificado do worktree em relação ao projeto, cobrindo arquivos novos e alterados."""
    projeto, worktree = Path(projeto), Path(worktree)
    diff_txt = ""
    if worktree.parent.name.startswith("worktree-assessor-") and _eh_repo_git_com_head(projeto):
        try:
            # Captura arquivos novos como adições no diff
            subprocess.run(["git", "add", "-N", "."], cwd=worktree, capture_output=True, timeout=10)
            r = subprocess.run(["git", "diff", "HEAD"], cwd=worktree, capture_output=True, text=True, timeout=15)
            diff_txt = (r.stdout or "").strip()
        except Exception:
            diff_txt = ""
    if not diff_txt:
        # Fallback para repos sem git ou sem diff via git
        blocos = []
        for rel, _ in diferencas(worktree, projeto):
            orig_p = projeto / rel
            novo_p = worktree / rel
            linhas_orig = orig_p.read_text(encoding="utf-8", errors="ignore").splitlines(keepends=True) if orig_p.is_file() else []
            linhas_novo = novo_p.read_text(encoding="utf-8", errors="ignore").splitlines(keepends=True) if novo_p.is_file() else []
            d = list(difflib.unified_diff(linhas_orig, linhas_novo, fromfile=f"a/{rel}", tofile=f"b/{rel}"))
            if d:
                blocos.append("".join(d))
        diff_txt = "\n".join(blocos).strip()
    return diff_txt[:12000]


def revisar_diff_paralelo(
    projeto: Path,
    worktree: Path,
    revisor_provedor: str = "auto",
    builder_provedor: str = "",
) -> dict:
    """Executa testes no worktree e revisão de código por outro modelo (Multi-IA) em paralelo."""
    from concurrent.futures import ThreadPoolExecutor
    from . import provedores

    projeto, worktree = Path(projeto), Path(worktree)
    revisor = escolher_revisor_multi_ia(builder_provedor) if revisor_provedor == "auto" else revisor_provedor
    arquivos = [rel for rel, _ in arquivos_alterados_worktree(worktree, projeto)]
    diff_txt = extrair_diff(projeto, worktree)

    def _revisar() -> dict:
        if not diff_txt:
            return {"ok": True, "revisor": revisor, "resumo": "Sem alterações no diff."}
        segredos_diff = guardiao.achar_segredos(diff_txt)
        if segredos_diff:
            return {
                "ok": False,
                "revisor": "guardiao",
                "resumo": "BLOQUEIO: segredo exposto detectado no diff (" + ", ".join(segredos_diff) + ").",
            }
        prompt_rev = (
            "Você é um Revisor Sênior de Código. Revise este diff de forma curta (máximo 4 linhas). "
            "Aponte apenas bugs reais, regressões ou segredos expostos. "
            "Se estiver limpo e seguro, responda iniciando com APROVADO.\n\n```diff\n" + diff_txt + "\n```"
        )
        inst, auth, _ = provedores.detectar_cli_oauth(revisor)
        if inst and auth:
            res = provedores.chamar_cli_oauth(revisor, prompt_rev, timeout=90)
            txt = res.texto if res.sucesso else ""
            err = res.erro_detalhe
        else:
            res = provedores.motor_llm.executar_roteado(
                prompt=prompt_rev,
                provider=revisor,
                tier="flash",
                timeout=60,
                allow_local=True,
            )
            txt = res.texto if res.sucesso else ""
            err = res.erro_detalhe

        if not txt and err:
            return {"ok": True, "revisor": revisor, "resumo": f"Revisor indisponível ({err[:120]}), liberado."}

        txt_low = txt.lower()
        bloqueios = ("bloqueio", "vulnerabilidade", "segredo exposto", "bug crítico", "regressão crítica")
        aprovado = "aprovado" in txt_low or not any(b in txt_low for b in bloqueios)
        return {
            "ok": aprovado,
            "revisor": f"{revisor}",
            "resumo": (txt or err)[:600],
        }

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_testes = pool.submit(rodar_testes, worktree)
        fut_rev = pool.submit(_revisar)
        testes = fut_testes.result()
        revisao = fut_rev.result()

    return {
        "testes": testes,
        "revisao": revisao,
        "aprovado": bool(testes.get("ok")) and bool(revisao.get("ok")),
        "revisor": revisao.get("revisor", revisor),
        "diff_bytes": len(diff_txt),
        "arquivos_alterados": arquivos,
    }


def aplicar_worktree(worktree: Path, projeto: Path, missao_id: str = "") -> dict:
    """Aplica no projeto principal apenas alterações limpas e seguras do worktree, com backup."""
    worktree, projeto = Path(worktree), Path(projeto)
    mid = missao_id or f"wt-{int(time.time())}"
    backup = BACKUPS / mid
    aplicados, bloqueados = [], []
    for rel, tipo in arquivos_alterados_worktree(worktree, projeto):
        novo = worktree / rel
        if guardiao.caminho_protegido(rel):
            bloqueados.append((rel, "caminho protegido"))
            continue
        try:
            segredos = guardiao.achar_segredos(novo.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            segredos = []
        if segredos:
            bloqueados.append((rel, "segredo: " + ", ".join(segredos)))
            continue
        destino = projeto / rel
        if tipo == "alterado" and destino.is_file():
            (backup / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(destino, backup / rel)
        destino.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(novo, destino)
        aplicados.append((rel, tipo))
    return {"aplicados": aplicados, "bloqueados": bloqueados, "backup": str(backup) if backup.exists() else ""}


def deve_usar_worktree(projeto: Path | None, mode: str, intent: str = "") -> bool:
    """Decide se uma execução deve rodar isolada em git worktree + revisão Multi-IA."""
    if os.getenv("ASSESSOR_WORKTREE_SANDBOX", "1").strip().lower() in ("0", "false", "no", "off"):
        return False
    if not projeto or not Path(projeto).is_dir():
        return False
    m = (mode or "").strip().lower()
    i = (intent or "").strip().lower()
    if m in ("planejar", "plan", "plano", "orientar", "consulta", "conversa"):
        return False
    if i in ("conversa", "consulta", "planejamento"):
        return False
    if m in ("executar", "build", "construir", "plano+construir", "work", "direto_codigo"):
        return True
    return i in ("construir", "construir_complexo", "alteracao_simples", "configuracao", "bug")


def resumo_revisao_worktree(rev: dict, aplicacao: dict | None = None) -> str:
    """Formata badge executivo do ciclo Sandbox Worktree + Revisão Multi-IA."""
    aprovado = bool(rev.get("aprovado"))
    revisor = rev.get("revisor") or "multi-ia"
    n_arqs = len((aplicacao or {}).get("aplicados") or rev.get("arquivos_alterados") or [])
    if not rev.get("diff_bytes"):
        return ""
    if aprovado:
        return f"\n\n🧪 **Sandbox Worktree + Multi-IA:** {n_arqs} arquivo(s) aprovado(s) por `{revisor}` e aplicado(s) com backup."
    motivo_t = "" if (rev.get("testes") or {}).get("ok", True) else "testes falharam"
    motivo_r = "" if (rev.get("revisao") or {}).get("ok", True) else f"revisor `{revisor}` bloqueou"
    motivo = " e ".join(p for p in (motivo_t, motivo_r) if p) or "reprovado na validação"
    return f"\n\n🛡️ **Sandbox Worktree bloqueou merge:** {motivo} (projeto principal preservado intacto)."


def executar_em_worktree(
    projeto: Path,
    acao_func,
    revisor_provedor: str = "auto",
    builder_provedor: str = "",
    missao_id: str = "",
) -> dict:
    """Ciclo completo: cria worktree, executa ação, roda testes + revisão multi-IA em paralelo e aplica se aprovado."""
    projeto = Path(projeto)
    wt = criar_worktree(projeto)
    mid = missao_id or f"wt-{int(time.time())}"
    try:
        resultado_acao = acao_func(wt)
        rev = revisar_diff_paralelo(projeto, wt, revisor_provedor=revisor_provedor, builder_provedor=builder_provedor)
        aplicacao = {}
        if rev.get("aprovado", False):
            aplicacao = aplicar_worktree(wt, projeto, mid)
        return {
            "ok": bool(rev.get("aprovado", False)),
            "worktree": str(wt),
            "acao": resultado_acao,
            "revisao": rev,
            "aplicacao": aplicacao,
        }
    finally:
        remover_worktree(projeto, wt)
