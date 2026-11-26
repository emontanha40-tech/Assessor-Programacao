"""Guardião Matrix (versão do Assessor): bloqueia ações destrutivas, protege segredos e arquivos sensíveis."""

from __future__ import annotations

import py_compile
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

BLOQUEIOS = (
    (r"rm\s+-[a-z]*r[a-z]*f?\s+(/|~|\$home)(\s|$)", "apagar raiz/home"),
    (r"drop\s+(database|schema)", "apagar banco de dados"),
    (r"git\s+push\s+(--force|-f)\b", "push forçado"),
    (r"\bmkfs\b", "formatar disco"),
    (r"\bdd\s+if=", "escrita bruta em disco"),
    (r"chmod\s+-r\s+777\s+/", "permissão aberta na raiz"),
    (r":\(\)\s*\{\s*:\|:&\s*\};:", "fork bomb"),
    (r">\s*/dev/sd[a-z]", "sobrescrever disco"),
)
AVISOS = (
    (r"\bdeploy\b|produção|producao", "toca produção"),
    (r"git\s+push\b", "publica no remoto"),
    (r"\b(apagar|excluir|deletar|remover)\b", "remoção de dados"),
    (r"\b(senha|password|token|chave)\b", "envolve credenciais"),
)
SEGREDOS = (
    (r"sk-[A-Za-z0-9_\-]{20,}", "chave OpenAI"),
    (r"AKIA[0-9A-Z]{16}", "chave AWS"),
    (r"gh[pousr]_[A-Za-z0-9]{30,}", "token GitHub"),
    (r"AIza[0-9A-Za-z_\-]{30,}", "chave Google"),
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----", "chave privada"),
    (r"xox[abprs]-[A-Za-z0-9\-]{10,}", "token Slack"),
    (r"\b\d{8,10}:[A-Za-z0-9_\-]{35}\b", "token de bot Telegram"),
)
PROTEGIDOS = (".env", ".pem", ".key", "id_rsa", "id_ed25519", ".db", ".sqlite", "credentials")
MD_PERMITIDOS_RAIZ = frozenset({
    "README.md", "MAPA.md", "STATUS_ATUAL.md", "CLAUDE.md", "GEMINI.md", "AGENTS.md",
    "CHANGELOG.md", "LICENSE.md", "STATUS.md",
})


def auditar_estrutura_projeto(projeto: str | Path) -> Veredito:
    """Valida higiene da raiz (0 tokens): exige MAPA.md/STATUS_ATUAL.md e bloqueia .md soltos na raiz."""
    raiz = Path(projeto)
    if not raiz.is_dir():
        return Veredito("aviso", [f"projeto inexistente: {raiz}"])
    avisos: list[str] = []
    for obrigatorio in ("MAPA.md", "STATUS_ATUAL.md"):
        if not (raiz / obrigatorio).exists():
            avisos.append(f"falta {obrigatorio} na raiz")
    extras = sorted(
        p.name for p in raiz.iterdir()
        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() == ".md" and p.name not in MD_PERMITIDOS_RAIZ
    )
    if extras:
        avisos.append(f".md soltos na raiz (mover para docs/): {', '.join(extras)}")
    return Veredito("aviso" if avisos else "ok", avisos)


def validar_projeto_pos_edicao(projeto: str | Path, auto_rollback: bool = False) -> dict:
    """Valida sintaxe de arquivos .py/.js modificados no git (0 tokens) e opcionalmente faz rollback dos quebrados."""
    raiz = Path(projeto)
    if not (raiz / ".git").exists():
        return {"ok": True, "checked": 0, "errors": [], "rolled_back": []}
    proc = subprocess.run(
        ["git", "-C", str(raiz), "status", "--porcelain"],
        capture_output=True, text=True, timeout=10,
    )
    if proc.returncode != 0:
        return {"ok": True, "checked": 0, "errors": [], "rolled_back": []}

    modificados: list[Path] = []
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        rel = line[3:].strip().split(" -> ")[-1].strip('"')
        p = raiz / rel
        if p.is_file() and p.suffix.lower() in {".py", ".js", ".mjs", ".cjs"}:
            modificados.append(p)

    errors: list[str] = []
    quebrados: list[str] = []
    has_node = shutil.which("node") is not None
    for p in modificados:
        rel = str(p.relative_to(raiz))
        if p.suffix.lower() == ".py":
            try:
                py_compile.compile(str(p), doraise=True)
            except py_compile.PyCompileError as exc:
                errors.append(f"{rel}: {exc.msg}")
                quebrados.append(rel)
        elif has_node:
            chk = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True, timeout=10)
            if chk.returncode != 0:
                msg = (chk.stderr or chk.stdout or "erro de sintaxe JS").strip().splitlines()[0]
                errors.append(f"{rel}: {msg}")
                quebrados.append(rel)

    rolled_back: list[str] = []
    if quebrados and auto_rollback:
        rb = subprocess.run(
            ["git", "-C", str(raiz), "checkout", "--", *quebrados],
            capture_output=True, text=True, timeout=10,
        )
        if rb.returncode == 0:
            rolled_back = list(quebrados)

    return {"ok": not errors, "checked": len(modificados), "errors": errors, "rolled_back": rolled_back}


@dataclass
class Veredito:
    nivel: str  # ok | aviso | bloqueado
    motivos: list[str] = field(default_factory=list)

    @property
    def risco(self) -> str:
        return {"ok": "baixo", "aviso": "alto", "bloqueado": "critico"}[self.nivel]


def verificar_pedido(texto: str) -> Veredito:
    low = (texto or "").lower()
    bloq = [m for rx, m in BLOQUEIOS if re.search(rx, low)]
    if bloq:
        return Veredito("bloqueado", bloq)
    avisos = [m for rx, m in AVISOS if re.search(rx, low)]
    return Veredito("aviso" if avisos else "ok", avisos)


def achar_segredos(texto: str) -> list[str]:
    return sorted({nome for rx, nome in SEGREDOS if re.search(rx, texto or "")})


def caminho_protegido(path: str | Path) -> bool:
    p = str(path).lower()
    nome = Path(p).name
    return any(nome == s or nome.endswith(s) or nome.startswith(".env") for s in PROTEGIDOS)
