"""Agente Roteador-Arquiteto (determinístico, custo zero).

Classifica cada pedido, escolhe a IA mais barata que dá conta, define o modo
(direto, plano, plano+construir) e refaz o prompt antes de enviar.
Não chama nenhuma IA: a decisão é instantânea e não gasta cota.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Camadas de custo -> resolvidas para nomes reais de modelo no bot.py
TIER_LOCAL = "local"
TIER_FLASH = "flash"
TIER_NEON = "neon"
TIER_CLAUDE = "claude"

MODE_DIRECT = "direto"
MODE_PLAN = "plano"
MODE_PLAN_BUILD = "plano+construir"

_GREETINGS = (
    "oi", "olá", "ola", "bom dia", "boa tarde", "boa noite", "obrigado", "obrigada",
    "valeu", "ok", "certo", "beleza", "show", "entendi", "perfeito", "legal", "blz",
)
_RESUME = ("continuar", "continue", "segue", "pode seguir", "prossiga", "retome", "retomar")
_EXECUTE_HINTS = (
    "executar", "executa", "execute", "pode executar", "executar agora", "rodar agora", "pode rodar",
    "manda ver", "aprovado", "pode aplicar", "aplicar agora", "pode fazer", "faça agora",
)
_READ_HINTS = (
    "listar", "lista de", "quais", "qual é", "qual o", "o que tem", "onde está", "onde fica",
    "mostrar", "mostre", "ver ", "status", "git status", "git log", "git diff", "git branch",
    "resumo", "me explica", "explique", "o que é", "como funciona", "qual modelo",
)
_MGMT_HINTS = (
    "salvar o projeto", "salve o projeto", "salvar projeto", "commit", "comita", "limpar",
    "limpe a sessão", "resetar", "trocar de ia", "troque de ia", "troca de modelo",
)
_CONFIG_HINTS = (
    "configur", "instal", "systemd", "serviço", "servico", "variável", "variavel", ".env",
    "token", "porta", "dns", "tailscale", "funnel", "docker", "reiniciar", "restart",
)
_PLAN_HINTS = (
    "plano", "planej", "arquitetura", "arquiteto", "estratégia", "estrategia", "roadmap",
    "ideia", "ideias", "como fazer", "como montar", "melhorias", "sugest", "viabilidade",
)
_AUDIT_HINTS = ("audit", "revis", "verific", "valid", "diagnóstic", "diagnostic", "conferir", "checar")
_BUILD_HINTS = (
    "criar", "crie", "criação", "criacao", "construir", "construa", "montar", "monte", "desenvolv", "implement",
    "gerar", "gere", "refator", "integrar", "integre", "migrar", "migre", "protótipo", "prototipo",
)
_EDIT_HINTS = (
    "alter", "mudar", "mude", "trocar", "troque", "ajust", "corrig",
    "remover", "remova", "adicionar", "adicione", "incluir", "inclua", "renomear", "modific",
)
_BIG_SCOPE = (
    "app", "aplicativo", "sistema", "plataforma", "banco de dados", "schema", "api", "backend",
    "frontend", "integração", "integracao", "arquitetura", "módulo", "modulo", "pipeline", "painel",
)


@dataclass
class Route:
    intent: str
    tier: str | None  # None = manter o modelo ativo
    mode: str
    audit: bool
    reason: str
    complexity: int  # 1..5

    def label(self) -> str:
        nomes = {TIER_LOCAL: "IA local (grátis)", TIER_FLASH: "Gemini Flash", TIER_NEON: "Gemini Neon", TIER_CLAUDE: "Claude"}
        return nomes.get(self.tier or "", "modelo ativo")


def _has(low: str, words: tuple[str, ...]) -> bool:
    return any(w in low for w in words)


def _has_plan_intent(low: str) -> bool:
    # Remove menções a planos de assinatura (ex.: "planos pro", "plano mensal") para evitar falso positivo
    limpo = re.sub(r"\bplanos?\s+(pro|mensa(?:l|is)|anua(?:l|is)|assinatura)\b", "", low)
    return _has(limpo, _PLAN_HINTS)


def classify(prompt: str, is_media: bool = False) -> Route:
    p = (prompt or "").strip()
    low = p.lower()
    n = len(p)
    linhas = [ln.strip().lower() for ln in p.splitlines() if ln.strip()]
    ultima_linha = linhas[-1] if linhas else low

    if is_media:
        return Route("imagem", TIER_FLASH, MODE_DIRECT, False, "análise de imagem precisa de modelo com visão", 2)

    if low.startswith("/plan") or "[modo planejamento" in low:
        return Route("planejamento", TIER_NEON, MODE_PLAN, False, "pedido explícito de planejamento", 3)

    if low.startswith("?"):
        return Route("consulta", TIER_LOCAL, MODE_DIRECT, False, "pergunta rápida com '?'", 1)

    if low.rstrip("!. ") in _GREETINGS or (n <= 40 and _has(low, _GREETINGS) and not _has(low, _BUILD_HINTS + _EDIT_HINTS + _EXECUTE_HINTS)):
        return Route("conversa", TIER_LOCAL, MODE_DIRECT, False, "conversa curta", 1)

    if n <= 60 and _has(low, _RESUME):
        return Route("retomada", None, MODE_DIRECT, False, "continua a tarefa no modelo atual", 2)

    if _has(ultima_linha, _EXECUTE_HINTS) and "não execute" not in ultima_linha and "nao execute" not in ultima_linha:
        tier_exec = TIER_FLASH if n <= 120 else TIER_CLAUDE
        return Route("construir", tier_exec, MODE_DIRECT, True, "autorização direta para execução", 3)

    if _has(low, _MGMT_HINTS) and n <= 200:
        return Route("gestao", TIER_FLASH, MODE_DIRECT, False, "salvar/commit/limpar usa ferramentas, tarefa barata", 2)

    structured = n > 1500 or p.count("\n") > 25 or len(re.findall(r"(?m)^\s*(\d+[.)]|#{1,3}\s|[-•]\s)", p)) >= 8
    big = _has(low, _BIG_SCOPE)
    build = _has(low, _BUILD_HINTS) or _has(low, _EXECUTE_HINTS)
    edit = _has(low, _EDIT_HINTS)
    config = _has(low, _CONFIG_HINTS)
    plan = _has_plan_intent(low)
    audit = _has(low, _AUDIT_HINTS)

    if structured and (build or big):
        return Route("construir_complexo", TIER_CLAUDE, MODE_PLAN_BUILD, True,
                     "pedido grande/estruturado: planejar barato, construir forte, auditar", 5)
    if build and big:
        return Route("construir_complexo", TIER_CLAUDE, MODE_PLAN_BUILD, True,
                     "criação de sistema: plano antes da construção", 4)
    if plan and not build:
        return Route("planejamento", TIER_NEON, MODE_PLAN, False, "só planejamento, sem editar arquivos", 3)
    if audit and not build:
        return Route("auditoria", TIER_NEON, MODE_DIRECT, True, "revisão/validação", 3)
    if config and n <= 600:
        return Route("configuracao", TIER_FLASH, MODE_DIRECT, True, "configuração objetiva", 2)
    if (edit or build) and n <= 300:
        return Route("alteracao_simples", TIER_FLASH, MODE_DIRECT, True, "alteração pequena e localizada", 2)
    if build or edit or structured:
        return Route("construir", TIER_CLAUDE, MODE_DIRECT, True, "alteração média/grande", 4)
    if _has(low, _READ_HINTS) and n <= 200:
        return Route("consulta", TIER_LOCAL, MODE_DIRECT, False, "leitura/consulta simples", 1)
    if n <= 120:
        return Route("conversa", TIER_LOCAL, MODE_DIRECT, False, "mensagem curta sem ação", 1)
    return Route("geral", TIER_FLASH, MODE_DIRECT, False, "caso ambíguo: opção barata primeiro", 2)


_PLAN_HEADER = (
    "[MODO PLANEJAMENTO — NÃO edite nem crie arquivos]\n"
    "Entregue: objetivo, arquitetura em passos numerados, arquivos/serviços que serão tocados, riscos e "
    "como validar. No máximo 8 bullets objetivos. Não execute nada ainda.\n\n"
)
_BUILD_HEADER = (
    "[MODO CONSTRUIR — execute até o fim com o plano acima]\n"
    "Regras: 1) faça backup antes de alterar arquivos existentes; 2) teste primeiro em cópia/pasta temporária "
    "ou com a suíte de testes antes de aplicar em produção; 3) valide sintaxe e rode os testes; "
    "4) só reinicie serviços depois de validar; 5) faça auditoria final de segredos e erros.\n\n"
)
_AUDIT_FOOTER = (
    "\n\n[AUDITORIA OBRIGATÓRIA ao final] Confirme: sintaxe válida, testes passando, nenhum segredo exposto, "
    "e informe só o resultado resumido."
)


def refine_prompt(route: Route, prompt: str, stage: str = "single") -> str:
    """Refaz o prompt conforme a etapa (plano / construir / único)."""
    if stage == "plan":
        return _PLAN_HEADER + f"Pedido do usuário: {prompt}"
    if stage == "build":
        return _BUILD_HEADER + f"Pedido original do usuário: {prompt}\nExecute agora o plano aprovado acima."
    if route.intent in ("construir", "construir_complexo", "alteracao_simples", "configuracao"):
        base = _BUILD_HEADER + f"Pedido do usuário: {prompt}"
    elif route.mode == MODE_PLAN:
        base = _PLAN_HEADER + f"Pedido do usuário: {prompt}"
    else:
        base = prompt
    if route.audit and route.mode != MODE_PLAN:
        base += _AUDIT_FOOTER
    return base


AGENTES_INVENTARIO = (
    ("Guardião Matrix (Meu Assessor)", "consultivo", "ambiente, Git e checkpoints do repositório", "meu-assessor/scripts/ma.py"),
    ("Guardian Matrix v2 + Mission Orchestrator", "implementado", "valida operações contra contrato de missão", "dev-manager (Node, roda no Mac)"),
    ("AI Selector (dev-manager)", "implementado", "escolhe ferramenta por objetivo, complexidade, risco e orçamento", "dev-manager/ai-selector.mjs"),
    ("Agent Preflight / Prepared Agent", "implementado", "checagem antes de rodar agente", "dev-manager/agent-preflight.mjs"),
    ("Matrix Voice: AgentReasoner + Mentalista", "parcial", "coordenador por intenção; Mentalista só leitura de ideias/missões", "meu-assessor (mmcore/agent.py, tools_matrix.py)"),
    ("Arquiteto Matrix", "não encontrado", "só menções em documentos; sem código executável", "—"),
    ("Skills matrix-* (8)", "implementado", "diagnóstico, git/docker/AWS seguros, credenciais, autocorreção", "meu-assessor/skills"),
    ("Skills Pastor One / Studio Visual Pro", "implementado", "design system, QA visual, acervo Infograficompanies", "Pastor-One/.agents, studio-visual-pro/.agents"),
    ("Roteador-Arquiteto (novo)", "ativo agora", "escolhe IA, modo e refaz o prompt sem gastar cota", "bot do Telegram (router.py)"),
)


# Time de programação (substitui o inventário anterior; mantém compatibilidade com o bot)
AGENTES_INVENTARIO = (
    ("Assessor de Programação", "ativo", "líder do time; fala com você e coordena todos", "Assessor-Programacao + bot Telegram"),
    ("Arquiteto Matrix", "ativo", "classifica o pedido, monta etapas e refaz o prompt", "assessor/arquiteto.py"),
    ("AI Selector", "ativo", "escolhe a IA pelo menor custo, com orçamento diário", "assessor/seletor.py"),
    ("Orquestrador de Missões", "ativo", "plano → cópia de teste → testes → auditoria → aplicar", "assessor/missoes.py"),
    ("Guardião Matrix v2", "ativo", "bloqueia destrutivo, barra segredos e arquivos sensíveis", "assessor/guardiao.py"),
    ("Mentalista", "ativo", "memória de ideias e decisões de todos os projetos", "assessor/mentalista.py"),
    ("Sandbox", "ativo", "cópia isolada real para testar antes de aplicar", "assessor/sandbox.py"),
    ("Índice de Projetos", "ativo", "pastas, Git e VS Code em um só mapa", "assessor/projetos.py"),
    ("Auto-Retomador", "ativo", "monitora timeouts/reinícios e envia continuar automaticamente", "assessor/retomador.py"),
)
