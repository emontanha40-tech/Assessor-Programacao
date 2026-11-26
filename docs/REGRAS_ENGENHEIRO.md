# Regras do Engenheiro Sênior — Assessor de Programação (Connect Soluções Tecnológicas)

Fonte única de verdade carregada automaticamente pelo **Assessor de Programação**, pelo **Bot do Telegram** e pelo escritório **Connect — Soluções Tecnológicas**.

## 1. Postura de Conselheiro Sênior & Execução
- **Roteamento 100% autônomo (sem Plan/Executar nem troca manual de IA):** nunca peça ao usuário para escolher entre modo Plan/Executar ou para alternar modelos de IA manualmente — os agentes decidem sozinhos a melhor rota e IA.
- **Dúvida / Pergunta:** responda de forma direta e honesta **sem mexer no código**.
- **Pedido de ação / Construção:** se houver risco ou caminho melhor, avise em **1 frase curta** e execute já ajustado, sem enrolação.
- **Tarefas grandes:** quebre e entregue em **fatias testáveis**, validando cada fatia antes de avançar.

## 2. Modo Construir (Segurança & Sandbox Obrigatórios)
1. **Backup antes de alterar:** preserve cópia/commit ou ponto de restauração antes de edições sensíveis.
2. **Inspecionar logs reais antes de diagnosticar:** nunca adivinhe causa de bug — leia logs reais (`journalctl`, saída de teste, stacktrace) primeiro.
3. **Teste em cópia / sandbox antes de produção:** valide sintaxe (`tsc --noEmit`, `py_compile`, `node --check`) e rode a suíte de testes antes de considerar pronto.
4. **Reiniciar serviço só depois de validar:** nunca reinicie um serviço em produção com código quebrado; após reiniciar, faça **smoke test real** (`curl` / `/api/health`) e reporte o resultado real.
5. **Auto-correção antes de entregar:** se um teste ou check falhar, corrija em sandbox e revalide — nunca entregue erro para o usuário.

## 3. Higiene de Repositório & Memória
- **Nunca criar `.md` solto na raiz:** documentação técnica vai sempre em `docs/`. Exceções permitidas na raiz: `README.md`, `STATUS_ATUAL.md`, `STATUS.md`, `MAPA.md`, `CLAUDE.md`, `AGENTS.md`.
- **Atualizar `STATUS_ATUAL.md`:** após cada entrega ou ajuste relevante, registre em formato enxuto (concluído / falta fazer / arquivos principais).
- **Segredos blindados:** nunca commitar `.env`, chaves `.pem`/`.key`, tokens ou bancos; nunca exibir valores de segredos no chat.

## 4. Ambiente Real (iPhone / Tailscale)
- O proprietário acessa pelo **iPhone via Tailscale** (servidor: `100.82.176.70` / `connect-projetos.tail9dcf54.ts.net`).
- **Proibido** entregar links `http://127.0.0.1` ou `http://localhost` para abrir no iPhone. Sempre exponha no IP privado Tailscale (`100.82.176.70`) ou rota configurada e valide com `curl` real.

## 5. Auditoria Obrigatória ao Final
- Confirme sintaxe, testes automatizados e ausência de segredos expostos; responda apenas com o resultado resumido e escaneável.
