"""Testes automatizados completos para o pacote Assessor de Programação."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from assessor import arquiteto, guardiao, mentalista, missoes, projetos, provedores, retomador, sandbox, seletor


class TestGuardiao(unittest.TestCase):
    def test_bloqueio_destrutivo(self):
        v1 = guardiao.verificar_pedido("execute rm -rf / agora")
        self.assertEqual(v1.nivel, "bloqueado")
        self.assertEqual(v1.risco, "critico")

        v2 = guardiao.verificar_pedido("rode drop database producao")
        self.assertEqual(v2.nivel, "bloqueado")

        v3 = guardiao.verificar_pedido("git push --force origin main")
        self.assertEqual(v3.nivel, "bloqueado")

    def test_pedidos_seguros(self):
        v = guardiao.verificar_pedido("crie uma tela de login simples com css")
        self.assertEqual(v.nivel, "ok")
        self.assertEqual(v.risco, "baixo")

    def test_deteccao_segredos(self):
        seg = guardiao.achar_segredos("minha chave é sk-abcdef123456789012345678 e nada mais")
        self.assertIn("chave OpenAI", seg)

        seg2 = guardiao.achar_segredos("texto sem nada suspeito")
        self.assertEqual(len(seg2), 0)

    def test_caminhos_protegidos(self):
        self.assertTrue(guardiao.caminho_protegido(".env"))
        self.assertTrue(guardiao.caminho_protegido(".env.production"))
        self.assertTrue(guardiao.caminho_protegido("chaves/id_rsa"))
        self.assertTrue(guardiao.caminho_protegido("dados/banco.sqlite"))
        self.assertFalse(guardiao.caminho_protegido("src/app.py"))


class TestSeletor(unittest.TestCase):
    def test_escolher_tier(self):
        # Baixa complexidade
        s1 = seletor.escolher("local", 2, "baixo", verificar_saude=False)
        self.assertEqual(s1.tier, "local")

        # Alta complexidade eleva tier (garante saldo para o teste)
        with patch.object(seletor, "restante", return_value=800):
            s2 = seletor.escolher("local", 5, "baixo", verificar_saude=False)
            self.assertEqual(s2.tier, "claude")
            self.assertEqual(s2.decisao, "elevado")

    def test_ledger_gasto(self):
        antes = seletor.gasto_hoje()["total"]
        seletor.registrar("flash", 12)
        depois = seletor.gasto_hoje()["total"]
        self.assertEqual(depois, antes + 12)
        self.assertTrue(isinstance(seletor.resumo(), str))


class TestMentalista(unittest.TestCase):
    def test_anotar_e_buscar(self):
        ideia_txt = "Testar orquestrador de missões em paralelo"
        nid = mentalista.anotar(ideia_txt, tipo="ideia", projeto="TesteProj")
        self.assertGreater(nid, 0)

        rec = mentalista.recentes(5, projeto="TesteProj")
        self.assertTrue(any(n["id"] == nid for n in rec))

        busc = mentalista.buscar("orquestrador de missões")
        self.assertTrue(any(n["id"] == nid for n in busc))

    def test_memoria_executiva(self):
        did = mentalista.registrar_decisao("ProjetoAlpha", "Adotar PostgreSQL", "Decisão de migrar SQLite para PostgreSQL no Cuidar")
        self.assertGreater(did, 0)
        decs = mentalista.obter_decisoes_projeto("ProjetoAlpha")
        self.assertTrue(any(d["id"] == did for d in decs))
        txt = mentalista.consolidar_memoria_executiva("ProjetoAlpha")
        self.assertIn("Adotar PostgreSQL", txt)
        self.assertIn("MEMÓRIA EXECUTIVA DE LONGO PRAZO", txt)


class TestProjetos(unittest.TestCase):
    def test_listar_e_resolver(self):
        lista = projetos.listar()
        self.assertGreater(len(lista), 0)

        # Resolver projeto existente
        p = projetos.resolver("Assessor-Programacao", lista)
        self.assertIsNotNone(p)
        self.assertEqual(p.nome, "Assessor-Programacao")

        # Fuzzy resolver
        p_fuzzy = projetos.resolver("assessor", lista)
        self.assertIsNotNone(p_fuzzy)

    def test_diagnostico(self):
        lista = projetos.listar()
        p = projetos.resolver("Assessor-Programacao", lista)
        self.assertIsNotNone(p)
        diag = projetos.diagnostico_estrutura(p)
        self.assertIsInstance(diag, list)


class TestArquiteto(unittest.TestCase):
    def test_classificacao(self):
        # Conversa -> Local
        r1 = arquiteto.classify("olá tudo bem?")
        self.assertEqual(r1.intent, "conversa")
        self.assertEqual(r1.tier, arquiteto.TIER_LOCAL)

        # Bug/conserto -> Flash
        r2 = arquiteto.classify("corrige este erro de sintaxe no arquivo app.py")
        self.assertIn(r2.tier, (arquiteto.TIER_FLASH, arquiteto.TIER_NEON))

        # Arquitetura nova -> Claude
        r3 = arquiteto.classify("crie do zero uma nova arquitetura completa de microsserviços")
        self.assertEqual(r3.tier, arquiteto.TIER_CLAUDE)

        # Autorização direta mesmo com menção a "plano" no histórico colado -> construir (não planejamento)
        r4 = arquiteto.classify("Resumo do plano anterior\nPode executar esses passos")
        self.assertEqual(r4.intent, "construir")
        self.assertEqual(r4.mode, arquiteto.MODE_DIRECT)

        # Menção a "planos pro" não cai em planejamento
        r5 = arquiteto.classify("instalar os CLIs dos planos pro agora")
        self.assertNotEqual(r5.mode, arquiteto.MODE_PLAN)

    def test_refinar_prompt(self):
        r = arquiteto.classify("crie a tela de relatórios")
        p_plan = arquiteto.refine_prompt(r, "crie a tela", "plan")
        self.assertIn("MODO PLANEJAMENTO", p_plan)

        p_build = arquiteto.refine_prompt(r, "crie a tela", "build")
        self.assertIn("MODO CONSTRUIR", p_build)


class TestMissoes(unittest.TestCase):
    def test_ciclo_missao(self):
        m = missoes.nova("TesteProj", "Ajustar teste", "alteracao_simples", "direto_codigo", em_copia=True)
        self.assertEqual(m.estado, "em_andamento")
        self.assertGreater(len(m.etapas), 0)

        m.evento("construir_em_copia", True, "arquivos clonados")
        self.assertEqual(len(m.log), 1)

        m.encerrar("concluida")
        self.assertEqual(m.estado, "concluida")

        carregada = missoes.carregar(m.id)
        self.assertIsNotNone(carregada)
        self.assertEqual(carregada["estado"], "concluida")
        self.assertEqual(carregada["projeto"], "TesteProj")


class TestSandbox(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="test-proj-"))
        (self.tmp_dir / "app.py").write_text("print('hello world')\n", encoding="utf-8")
        (self.tmp_dir / "README.md").write_text("# Test Proj\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_sandbox_ciclo(self):
        sb = sandbox.criar(self.tmp_dir)
        try:
            self.assertTrue(sb.is_dir())
            (sb / "app.py").write_text("print('hello sandbox')\n", encoding="utf-8")
            (sb / "novo.py").write_text("x = 1\n", encoding="utf-8")

            diffs = dict(sandbox.diferencas(sb, self.tmp_dir))
            self.assertEqual(diffs.get("app.py"), "alterado")
            self.assertEqual(diffs.get("novo.py"), "novo")

            resultado = sandbox.aplicar(sb, self.tmp_dir, "missao-teste")
            self.assertEqual(len(resultado["aplicados"]), 2)
            self.assertEqual((self.tmp_dir / "novo.py").read_text(), "x = 1\n")
            self.assertEqual((self.tmp_dir / "app.py").read_text(), "print('hello sandbox')\n")
        finally:
            sandbox.descartar(sb)

    def test_escolher_revisor_multi_ia(self):
        self.assertEqual(sandbox.escolher_revisor_multi_ia("claude-3-7-sonnet"), "gpt")
        self.assertEqual(sandbox.escolher_revisor_multi_ia("gpt-4o"), "claude")
        self.assertEqual(sandbox.escolher_revisor_multi_ia("gemini-2.5-flash"), "claude")
        self.assertEqual(sandbox.escolher_revisor_multi_ia(""), "gpt")

    def test_worktree_fallback_nao_git(self):
        wt = sandbox.criar_worktree(self.tmp_dir)
        self.assertTrue(wt.is_dir())
        (wt / "teste.py").write_text("x = 42\n", encoding="utf-8")
        diff = sandbox.extrair_diff(self.tmp_dir, wt)
        self.assertIn("x = 42", diff)
        sandbox.remover_worktree(self.tmp_dir, wt)
        self.assertFalse(wt.exists())

    def test_worktree_git_real_e_revisao(self):
        git_dir = Path(tempfile.mkdtemp(prefix="test-git-proj-"))
        try:
            subprocess.run(["git", "init"], cwd=git_dir, capture_output=True, check=True)
            subprocess.run(["git", "config", "user.email", "test@connect.test"], cwd=git_dir, capture_output=True, check=True)
            subprocess.run(["git", "config", "user.name", "Tester"], cwd=git_dir, capture_output=True, check=True)
            (git_dir / "main.py").write_text("def run():\n    return 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=git_dir, capture_output=True, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=git_dir, capture_output=True, check=True)

            wt = sandbox.criar_worktree(git_dir)
            self.assertTrue(wt.is_dir())
            (wt / "main.py").write_text("def run():\n    return 2\n", encoding="utf-8")
            (wt / "novo_modulo.py").write_text("VALOR = 100\n", encoding="utf-8")

            diff = sandbox.extrair_diff(git_dir, wt)
            self.assertIn("return 2", diff)
            self.assertIn("VALOR = 100", diff)

            from unittest.mock import patch
            fake_res = provedores.ResultadoLLM(
                sucesso=True,
                texto="APROVADO: alterações limpas sem bugs.",
                provedor="gpt",
                modelo="gpt-4o",
            )
            with patch("assessor.provedores.chamar_cli_oauth", return_value=fake_res), \
                 patch("assessor.provedores.detectar_cli_oauth", return_value=(True, True, "ok")):
                rev = sandbox.revisar_diff_paralelo(git_dir, wt, revisor_provedor="gpt")
                self.assertTrue(rev["aprovado"])
                self.assertTrue(rev["testes"]["ok"])
                self.assertTrue(rev["revisao"]["ok"])

            app_res = sandbox.aplicar_worktree(wt, git_dir, "teste-wt-01")
            self.assertEqual(len(app_res["aplicados"]), 2)
            self.assertEqual((git_dir / "novo_modulo.py").read_text(), "VALOR = 100\n")

            sandbox.remover_worktree(git_dir, wt)
            self.assertFalse(wt.exists())
        finally:
            shutil.rmtree(git_dir, ignore_errors=True)

    def test_revisar_diff_paralelo_bloqueio(self):
        from unittest.mock import patch
        fake_res = provedores.ResultadoLLM(
            sucesso=True,
            texto="BLOQUEIO: detectado segredo exposto e vulnerabilidade crítica.",
            provedor="claude",
            modelo="claude-3-5",
        )
        with patch("assessor.provedores.chamar_cli_oauth", return_value=fake_res), \
             patch("assessor.provedores.detectar_cli_oauth", return_value=(True, True, "ok")):
            rev = sandbox.revisar_diff_paralelo(self.tmp_dir, self.tmp_dir, revisor_provedor="claude")
            # Sem diff retorna aprovado
            self.assertTrue(rev["aprovado"])

        # Com diff e resposta de bloqueio
        wt = sandbox.criar_worktree(self.tmp_dir)
        try:
            (wt / "segredo.py").write_text("API_KEY = 'sk-12345'\n", encoding="utf-8")
            with patch("assessor.provedores.chamar_cli_oauth", return_value=fake_res), \
                 patch("assessor.provedores.detectar_cli_oauth", return_value=(True, True, "ok")):
                rev = sandbox.revisar_diff_paralelo(self.tmp_dir, wt, revisor_provedor="claude")
                self.assertFalse(rev["aprovado"])
                self.assertFalse(rev["revisao"]["ok"])
        finally:
            sandbox.remover_worktree(self.tmp_dir, wt)

    def test_executar_em_worktree_ciclo(self):
        from unittest.mock import patch
        fake_res = provedores.ResultadoLLM(
            sucesso=True,
            texto="APROVADO: código conciso e correto.",
            provedor="gpt",
            modelo="gpt-4o",
        )
        def acao(wt_path):
            (wt_path / "app.py").write_text("print('alterado via worktree')\n", encoding="utf-8")
            return "acao_ok"

        with patch("assessor.provedores.chamar_cli_oauth", return_value=fake_res), \
             patch("assessor.provedores.detectar_cli_oauth", return_value=(True, True, "ok")):
            res = sandbox.executar_em_worktree(self.tmp_dir, acao, revisor_provedor="gpt")
            self.assertTrue(res["ok"])
            self.assertEqual(res["acao"], "acao_ok")
            self.assertEqual((self.tmp_dir / "app.py").read_text(), "print('alterado via worktree')\n")

    def test_worktree_preserva_edicao_local_nao_commitada(self):
        git_dir = Path(tempfile.mkdtemp(prefix="test-git-dirty-"))
        try:
            subprocess.run(["git", "init"], cwd=git_dir, capture_output=True, check=True)
            subprocess.run(["git", "config", "user.email", "test@connect.test"], cwd=git_dir, capture_output=True, check=True)
            subprocess.run(["git", "config", "user.name", "Tester"], cwd=git_dir, capture_output=True, check=True)
            (git_dir / "base.py").write_text("V = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=git_dir, capture_output=True, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=git_dir, capture_output=True, check=True)

            # Edição local não commitada no projeto principal
            (git_dir / "base.py").write_text("V = 999  # edicao local\n", encoding="utf-8")

            wt = sandbox.criar_worktree(git_dir)
            try:
                (wt / "feature.py").write_text("OK = True\n", encoding="utf-8")
                alterados = dict(sandbox.arquivos_alterados_worktree(wt, git_dir))
                self.assertIn("feature.py", alterados)
                self.assertNotIn("base.py", alterados)

                app_res = sandbox.aplicar_worktree(wt, git_dir, "teste-dirty-01")
                self.assertEqual(len(app_res["aplicados"]), 1)
                self.assertEqual((git_dir / "feature.py").read_text(), "OK = True\n")
                self.assertEqual((git_dir / "base.py").read_text(), "V = 999  # edicao local\n")
            finally:
                sandbox.remover_worktree(git_dir, wt)
        finally:
            shutil.rmtree(git_dir, ignore_errors=True)

    def test_revisar_diff_bloqueia_segredo_deterministico(self):
        wt = sandbox.criar_worktree(self.tmp_dir)
        try:
            (wt / "vazamento.py").write_text("OPENAI_KEY = 'sk-abcdef123456789012345678'\n", encoding="utf-8")
            with patch("assessor.provedores.chamar_cli_oauth") as mock_cli:
                rev = sandbox.revisar_diff_paralelo(self.tmp_dir, wt, revisor_provedor="gpt")
                self.assertFalse(rev["aprovado"])
                self.assertFalse(rev["revisao"]["ok"])
                self.assertEqual(rev["revisao"]["revisor"], "guardiao")
                mock_cli.assert_not_called()
        finally:
            sandbox.remover_worktree(self.tmp_dir, wt)

    def test_deve_usar_worktree_e_resumo(self):
        self.assertTrue(sandbox.deve_usar_worktree(self.tmp_dir, "executar", "construir"))
        self.assertTrue(sandbox.deve_usar_worktree(self.tmp_dir, "work", "alteracao_simples"))
        self.assertFalse(sandbox.deve_usar_worktree(self.tmp_dir, "planejar", "planejamento"))
        self.assertFalse(sandbox.deve_usar_worktree(self.tmp_dir, "orientar", "consulta"))

        badge_ok = sandbox.resumo_revisao_worktree(
            {"aprovado": True, "revisor": "gpt", "diff_bytes": 40, "arquivos_alterados": ["a.py"]},
            {"aplicados": [("a.py", "novo")]},
        )
        self.assertIn("aprovado(s)", badge_ok)

        badge_blk = sandbox.resumo_revisao_worktree(
            {"aprovado": False, "revisor": "claude", "diff_bytes": 40, "testes": {"ok": True}, "revisao": {"ok": False}}
        )
        self.assertIn("bloqueou merge", badge_blk)


class TestRetomador(unittest.TestCase):
    def test_retomada_timeout(self):
        d = retomador.avaliar_retomada("timeout", "tempo limite excedido", "criar app de tarefas", tentativas_atuais=0)
        self.assertTrue(d.deve_retomar)
        self.assertEqual(d.tentativa, 1)
        self.assertIn("[AUTO-RETOMADA] Continuar", d.prompt_retomada)
        self.assertFalse(d.trocar_modelo)

    def test_retomada_interrupt(self):
        d = retomador.avaliar_retomada("interrupt", "interrompida por reinício", "criar app de tarefas", tentativas_atuais=1)
        self.assertTrue(d.deve_retomar)
        self.assertEqual(d.tentativa, 2)
        self.assertTrue(d.trocar_modelo)

    def test_limite_maximo(self):
        d = retomador.avaliar_retomada("timeout", "tempo limite", "tarefa", tentativas_atuais=3, max_tentativas=3)
        self.assertFalse(d.deve_retomar)
        self.assertIn("limite", d.motivo)

    def test_erro_nao_recuperavel(self):
        d = retomador.avaliar_retomada("fatal_syntax", "erro de sintaxe no script", "tarefa", tentativas_atuais=0)
        self.assertFalse(d.deve_retomar)


class TestProvedoresMultiLLM(unittest.TestCase):
    def test_ordem_fallback(self):
        motor = provedores.MotorMultiLLM()
        ordem = motor.obter_ordem_fallback()
        self.assertIn("claude", ordem)
        self.assertIn("gemini", ordem)
        self.assertIn("gpt", ordem)
        self.assertIn("local", ordem)

    def test_cooldown(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:  # isolado: nunca toca o circuit breaker de produção
            self._cooldown(provedores.MotorMultiLLM(Path(tmp) / "cb.json"))

    def _cooldown(self, motor):
        self.assertFalse(motor.em_cooldown("claude"))
        motor.definir_cooldown("claude", 30.0)
        self.assertTrue(motor.em_cooldown("claude"))

    def test_testar_conexao_chaves_vazias(self):
        ok_a, msg_a = provedores.testar_conexao_anthropic(api_key="")
        self.assertFalse(ok_a)
        self.assertIn("ANTHROPIC_API_KEY", msg_a)

        ok_g, msg_g = provedores.testar_conexao_gemini(api_key="")
        self.assertFalse(ok_g)
        self.assertIn("GEMINI_API_KEY", msg_g)

        ok_o, msg_o = provedores.testar_conexao_openai(api_key="")
        self.assertFalse(ok_o)
        self.assertIn("OPENAI_API_KEY", msg_o)

    def test_status_completo(self):
        motor = provedores.MotorMultiLLM()
        status = motor.status_completo()
        nomes = [s.provedor for s in status]
        self.assertIn("claude", nomes)
        self.assertIn("gemini", nomes)
        self.assertIn("gpt", nomes)
        self.assertIn("local", nomes)

    def test_detectar_cli_oauth_estrutura(self):
        for prov in ("claude", "gpt", "gemini"):
            inst, auth, det = provedores.detectar_cli_oauth(prov)
            self.assertIsInstance(inst, bool)
            self.assertIsInstance(auth, bool)
            self.assertIsInstance(det, str)
            self.assertTrue(len(det) > 0)


if __name__ == "__main__":
    unittest.main()
