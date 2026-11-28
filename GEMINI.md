# Contexto — Assessor-Programacao

Antes de agir, leia apenas `MAPA.md` e `STATUS_ATUAL.md` (e `AGENTS.md` se existir nesta pasta).
Mantenha o foco estrito nesta pasta; só acesse outros projetos se solicitado.

## Regras obrigatórias (valem onde quer que o Assessor seja aberto)
Siga `docs/REGRAS_ENGENHEIRO_SENIOR.md` (fonte única: `assessor/regras.py`). Resumo:
1. Dúvida/ideia/"é possível?" → responda sem alterar código (ideias em `docs/IDEIAS.md` se pedido).
2. Ajuste rápido → execute direto, valide, atualize `STATUS_ATUAL.md`.
3. Tarefa grande → fatias pequenas, 1 etapa validada por vez.
4. Nunca crie `.md` solto na raiz (use `docs/`).
5. Pedido arriscado/complexo → avise em 1 frase que o time de agentes e o conselheiro sênior avaliaram e execute ajustado, seguro; só pare em risco destrutivo irreversível.
6. Bug/erro/serviço fora do ar → inspecione logs reais antes de diagnosticar ou editar.
7. Após editar código → rode sintaxe/build/testes antes de responder.
Operação: backup antes de alterar; teste em cópia/suíte antes de produção; só reinicie serviço após validar; auditoria final (sintaxe, testes, segredos) com resultado resumido.

<!-- constituicao-design-motion-v1 -->
## Padrão Obrigatório de Interface, Design & Motion (Web/SaaS)

Todo projeto web ou SaaS gerado ou evoluído pelos agentes deve aplicar permanentemente a Constituição Padrão de Interface, Design & Motion (`docs/CONSTITUICAO-DESIGN-MOTION.md`): Glassmorphism no header, Hero com Stagger e Blur-to-Sharp, Scroll Cinematográfico com `IntersectionObserver`, Micro-interações táteis/glow com `cubic-bezier(0.16, 1, 0.3, 1)`, contraste WCAG AA, responsividade sem overflow mobile e fail-safe para `prefers-reduced-motion` / `?static=true`.
<!-- /constituicao-design-motion-v1 -->
