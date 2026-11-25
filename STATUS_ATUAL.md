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

## 2. O que falta fazer
- Instalar Node.js LTS e os 3 CLIs oficiais via OAuth (**Claude Code**, **OpenAI Codex** e **Gemini CLI**) para operar 100% nas assinaturas mensais Pro do usuário sem gastar API paga (aguardando comando "executar" do usuário).
- Ajustar `arquiteto.py` para não classificar autorizações diretas contendo a palavra "planos" como modo planejamento.
- Monitorar o consumo de cota e validar `/status_ia` no Telegram.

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
