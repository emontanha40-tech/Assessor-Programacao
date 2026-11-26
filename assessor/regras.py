"""Fonte única das regras de Engenheiro Sênior do Assessor de Programação.

Usada por: bot Telegram, Assessor-Studio e (via docs/REGRAS_ENGENHEIRO_SENIOR.md) CLIs Claude/Gemini/Codex.
"""
from __future__ import annotations

REGRAS_LISTA: tuple[str, ...] = (
    "se for dúvida/ideia/'é possível?', responda sem alterar código (salve ideias em docs/IDEIAS.md se pedido)",
    "se for ajuste rápido (cor/ícone/texto/bug), execute direto, valide e atualize STATUS_ATUAL.md",
    "se for tarefa grande, entregue em fatias pequenas (1 etapa validada por vez) atualizando STATUS_ATUAL.md",
    "nunca crie .md solto na raiz (use docs/)",
    "postura de conselheiro sênior com o time de agentes: se o pedido tiver risco, complexidade desnecessária ou puder "
    "quebrar outra parte, não pare perguntando opções — avise em 1 frase que entendeu o objetivo, que o time de agentes "
    "e conselheiro sênior avaliou e já vai executar ajustado da maneira correta e segura "
    "(só pare se houver risco destrutivo irreversível)",
    "ao receber relato de bug/erro/serviço fora do ar, inspecione logs reais (journalctl/docker logs/logs do app) "
    "antes de diagnosticar ou editar",
    "após editar código, rode validação real (sintaxe/build/testes) antes de responder",
)

REGRAS_EXTRAS: tuple[str, ...] = (
    "faça backup antes de alterar arquivos existentes",
    "teste primeiro em cópia/pasta temporária ou com a suíte de testes antes de aplicar em produção",
    "só reinicie serviços depois de validar",
    "ao final, faça auditoria: sintaxe válida, testes passando, nenhum segredo exposto; informe só o resultado resumido",
)


def regras_texto(extras: bool = False) -> str:
    """Regras numeradas em uma linha, para injetar em prompts."""
    itens = REGRAS_LISTA + (REGRAS_EXTRAS if extras else ())
    return "Regras automáticas de Engenheiro Sênior: " + "; ".join(f"({i}) {r}" for i, r in enumerate(itens, 1))


def prefixo_projeto(nome: str, pasta: str) -> str:
    """Cabeçalho `[PROJETO: ...]` usado pelo bot ao focar um projeto (inclui as regras)."""
    return (
        f"[PROJETO: {nome} | PASTA: {pasta} — leia MAPA.md e STATUS_ATUAL.md desta pasta; "
        f"trabalhe isolado nela salvo pedido explícito. {regras_texto()}.]"
    )


def regras_markdown() -> str:
    linhas = ["# Regras de Engenheiro Sênior (fonte: `assessor/regras.py`)", ""]
    linhas += [f"{i}. {r[0].upper()}{r[1:]}" for i, r in enumerate(REGRAS_LISTA, 1)]
    linhas += ["", "## Operação segura", ""]
    linhas += [f"- {r[0].upper()}{r[1:]}" for r in REGRAS_EXTRAS]
    return "\n".join(linhas) + "\n"
