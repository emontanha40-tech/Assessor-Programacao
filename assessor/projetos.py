"""Índice multi-projetos: pastas do workspace, repositórios Git e projetos do VS Code."""

from __future__ import annotations

import json
import os
import re
import subprocess
import unicodedata
from dataclasses import dataclass
from pathlib import Path

RAIZ = Path(os.getenv("AGY_WORKDIR", "/home/ubuntu/workspaces/Projetos"))
IGNORAR = {"backups", "plans", "ferramentas-agentes", "node_modules", ".git", ".stfolder"}


@dataclass
class Projeto:
    nome: str
    caminho: str
    git: bool
    branch: str
    pendentes: int
    remoto: str
    stack: str
    tem_status: bool
    origem: str  # pasta | vscode


def _git(p: Path, *args: str) -> str:
    try:
        r = subprocess.run(["git", "-C", str(p), *args], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def _stack(p: Path) -> str:
    marcas = [
        ("package.json", "Node"), ("pyproject.toml", "Python"), ("requirements.txt", "Python"),
        ("Dockerfile", "Docker"), ("docker-compose.yml", "Docker"), ("index.html", "Web"),
    ]
    achados = []
    for arq, nome in marcas:
        if (p / arq).exists() and nome not in achados:
            achados.append(nome)
    if (p / "pulpito").is_dir() or (p / "agiliza").is_dir():
        achados.append("Python")
    return "+".join(dict.fromkeys(achados)) or "—"


def _info(p: Path, origem: str) -> Projeto:
    eh_git = (p / ".git").exists()
    remoto = re.sub(r"//[^@/]+@", "//", _git(p, "remote", "get-url", "origin")) if eh_git else ""
    return Projeto(
        nome=p.name,
        caminho=str(p),
        git=eh_git,
        branch=_git(p, "rev-parse", "--abbrev-ref", "HEAD") if eh_git else "",
        pendentes=len(_git(p, "status", "--porcelain").splitlines()) if eh_git else 0,
        remoto=remoto,
        stack=_stack(p),
        tem_status=(p / "STATUS_ATUAL.md").exists(),
        origem=origem,
    )


def _pastas_vscode(raiz: Path) -> list[Path]:
    achadas: list[Path] = []
    for ws in raiz.glob("*.code-workspace"):
        try:
            texto = re.sub(r"//.*", "", ws.read_text(encoding="utf-8"))
            for f in json.loads(texto).get("folders", []):
                caminho = f.get("path", "")
                p = (raiz / caminho).resolve() if not os.path.isabs(caminho) else Path(caminho)
                if p.is_dir():
                    achadas.append(p)
        except Exception:
            continue
    return achadas


def listar(raiz: Path | None = None) -> list[Projeto]:
    raiz = Path(raiz or RAIZ)
    vistos: dict[str, Projeto] = {}
    candidatos: list[tuple[Path, str]] = []
    if raiz.is_dir():
        for d in sorted(raiz.iterdir()):
            if d.is_dir() and not d.name.startswith(".") and d.name not in IGNORAR:
                candidatos.append((d, "pasta"))
                if d.name == "CRM":
                    candidatos += [(c, "pasta") for c in sorted(d.iterdir()) if c.is_dir() and not c.name.startswith(".")]
    candidatos += [(p, "vscode") for p in _pastas_vscode(raiz)]
    for p, origem in candidatos:
        real = str(p.resolve())
        if real not in vistos and p.name not in IGNORAR:
            vistos[real] = _info(p.resolve(), origem)
    return list(vistos.values())


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", s)


def resolver(nome: str, projetos: list[Projeto] | None = None) -> Projeto | None:
    projetos = projetos if projetos is not None else listar()
    alvo = _norm(nome)
    if not alvo:
        return None
    for crit in (lambda n: n == alvo, lambda n: n.startswith(alvo), lambda n: alvo in n):
        for p in projetos:
            if crit(_norm(p.nome)):
                return p
    return None


def diagnostico_estrutura(p: Projeto) -> list[str]:
    """Só leitura: lista o que falta para o projeto seguir o padrão da empresa."""
    base = Path(p.caminho)
    faltas = []
    if not p.git:
        faltas.append("sem repositório Git")
    for arq, texto in (("README.md", "sem README"), ("STATUS_ATUAL.md", "sem checkpoint STATUS_ATUAL.md"), (".gitignore", "sem .gitignore")):
        if not (base / arq).exists():
            faltas.append(texto)
    if not ((base / "tests").exists() or (base / "test").exists()):
        faltas.append("sem pasta de testes")
    return faltas
