# STATUS_ATUAL — Assessor de Programação

## 1. Concluído
- Arquitetura central do **Assessor de Programação** construída como pacote independente em `Assessor-Programacao/`.
- **Arquiteto Matrix** (`assessor/arquiteto.py`): classificação determinística de intenção, divisão em etapas (`plano`, `construir`, `plano+construir`), refinamento dinâmico de prompts com custo zero.
- **AI Selector** (`assessor/seletor.py`): seleção da camada de menor custo (local/flash/neon/claude), controle de orçamento diário (800 créditos) com ledger de gastos em `dados/custos.json`.
- **Guardião Matrix v2** (`assessor/guardiao.py`): bloqueio preventivo de comandos destrutivos (`rm -rf`, `drop database`, `git push --force`), detecção de segredos e proteção de credenciais.
- **Mentalista** (`assessor/mentalista.py`): memória compartilhada entre projetos com SQLite (`dados/mentalista.db`).
- **Orquestrador de Missões** (`assessor/missoes.py`): criação, acompanhamento e histórico de missões em `dados/missoes/`.
- **Sandbox Real** (`assessor/sandbox.py`): clonagem isolada em diretório temporário, execução de suíte de testes, cálculo de diff e aplicação atômica com backup em `dados/backups/`.
- **Índice Multi-Projetos** (`assessor/projetos.py`): mapeamento de pastas do workspace, repositórios Git e projetos do VS Code.
- **Auto-Retomador** (`assessor/retomador.py` e `agentes/auto-retomador/`): watchdog de continuidade que detecta timeouts e reinícios transitórios, reenviando 'continuar' automaticamente sem parar a missão do usuário (até 3 tentativas com chaveamento de modelo se necessário).
- **Motor Multi-LLM Unificado** (`assessor/provedores.py`): suporte a Claude (Anthropic API + Antigravity), Gemini (Google AI Studio + Antigravity), OpenAI GPT (OpenAI Platform + Antigravity) e Ollama local, com controle de cooldowns e fallback transparente sem mascarar causas.
- **Integração no Telegram Bot** (`/srv/antigravity-telegram-bot/bot.py`):
  - Roteador-Arquiteto ativo por padrão.
  - Novos comandos expostos: `/projeto [nome]`, `/custo`, `/ideia <texto>`, `/ideias`, `/status_ia` (diagnóstico em tempo real dos provedores).
  - Cascata com economia de cota, isolamento seguro do cofre GPT e Auto-Retomador integrado.
- Suíte de testes automatizados (`tests/test_assessor.py`) cobrindo 21 cenários de ponta a ponta com 100% de sucesso.

- **Logins OAuth Pro concluídos (2026-11-26):** Claude Code CLI (`~/.claude/.credentials.json`), OpenAI Codex CLI (`~/.codex/auth.json`) e Gemini CLI (`~/.gemini/oauth_creds.json`) autenticados e validados via `detectar_cli_oauth`.
- **Upgrades de Engenharia (2026-11-26):**
  - Rota `cli_oauth` priorizada antes da cota Antigravity em `/srv/antigravity-telegram-bot/bot.py` (`ASSESSOR_OAUTH_FIRST=1`).
  - Execução isolada com `git worktree` + revisão de diff paralela por outro modelo OAuth em `assessor/sandbox.py` (`criar_worktree`, `remover_worktree`, `revisar_diff_paralelo`).
  - Telemetria de taxa de acerto por `intent`/`tier` no SQLite do `assessor/mentalista.py` integrada à decisão automática do `assessor/seletor.py` e ao `bot.py`.
  - **Modo Engenheiro Sênior (9,5/10):** validação 0-token de sintaxe `.py`/`.js` pós-edição com rollback automático (`guardiao.validar_projeto_pos_edicao`), postura crítica construtiva e inspeção automática de logs reais em relatos de bug ativos no `bot.py`.

- **Regras de Engenheiro Sênior embutidas no Assessor (2026-11-26):** fonte única `assessor/regras.py` → `docs/REGRAS_ENGENHEIRO_SENIOR.md`, `CLAUDE.md`, `GEMINI.md`, `AGENTS.md`; usada pelo bot Telegram e pelo Assessor-Studio. Testes em `tests/test_regras.py`.
- **Conector Antigravity CLI (`agy`) em `assessor/provedores.py` (2026-11-26):** adicionadas `detectar_antigravity_cli` e `chamar_antigravity_cli` (com suporte a `--mode plan` e `cwd`) consumidas pelo Assessor Studio.
- **Classificação de Autonomia Total no Arquiteto (`assessor/arquiteto.py`):** suporte nativo a comandos de planejamento (`/plan`, modo planejamento), verbos imperativos (`execute`, `criação`) e suporte a ciclo completo (planejar, orientar e construir) sem controles manuais.
- **Memória Executiva de Longo Prazo (`assessor/mentalista.py`):** tabela `decisoes_executivas`, funções `registrar_decisao`, `obter_decisoes_projeto` e `consolidar_memoria_executiva` integradas ao contexto do Assessor Studio.

## 2. O que falta fazer
- Monitorar o consumo de cota e validar `/status_ia` no Telegram em uso real.

## 3. Arquivos Principais Envolvidos
- `Assessor-Programacao/assessor/arquiteto.py`
- `Assessor-Programacao/assessor/seletor.py`
- `Assessor-Programacao/assessor/guardiao.py`
- `Assessor-Programacao/assessor/sandbox.py`
- `Assessor-Programacao/assessor/projetos.py`
- `Assessor-Programacao/assessor/mentalista.py`
- `Assessor-Programacao/assessor/missoes.py`
- `Assessor-Programacao/tests/test_assessor.py`
- `/srv/antigravity-telegram-bot/bot.py`
- `/srv/antigravity-telegram-bot/router.py`


## Fatia 1 — Núcleo Único + Roteamento Real (2026-11-26)
- Concluído: Seletor→modelo real + circuit breaker persistente compartilhado (Studio/Bot) validado.
- Corrigido: testes isolados do breaker de produção (antes poluíam `circuit_breaker.json`). 30/30 OK; Studio 8/8 OK.

## Fatia 2 — Sandbox Worktree + Revisão Multi-IA (2026-11-26)
- Concluído: `arquivos_alterados_worktree` (preserva edições locais), bloqueio 0-token de segredos no diff e ciclo completo integrado no Assessor Studio e Bot Telegram.
- Validado: 38/38 testes no Assessor + 9/9 testes no Studio (47/47 OK).
- Falta: Fatia 3 (Streaming Real + Jobs Persistentes).
- Arquivos: `assessor/sandbox.py`, `tests/test_assessor.py`, `Assessor-Studio/app/main.py`, `Assessor-Studio/tests/test_studio.py`, `/srv/antigravity-telegram-bot/bot.py`

## Fatia 6 (mcp_hub conectado)
- Concluído: `mcp_hub` no Studio (`/api/mcp/tools`, `/api/mcp/call`, autenticado) e Bot (`/mcp`); 45 + 10 testes OK; commit local consolidado.
- Falta: reiniciar bot/studio e smoke test em produção.
