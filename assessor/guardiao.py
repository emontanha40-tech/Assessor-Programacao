"""Guardião Matrix (versão do Assessor): bloqueia ações destrutivas, protege segredos e arquivos sensíveis."""

from __future__ import annotations

import re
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
