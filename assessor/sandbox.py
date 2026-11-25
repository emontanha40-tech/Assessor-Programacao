"""Ambiente de teste isolado REAL: copia o projeto, roda testes na cópia e só aplica o que passou e está limpo."""

from __future__ import annotations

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
            if a.endswith((".pyc", ".pyo")):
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
