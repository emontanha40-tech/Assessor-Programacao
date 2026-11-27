import unittest
from unittest.mock import patch

from assessor import mcp_hub


class TestMcpHub(unittest.TestCase):
    def test_listar(self):
        nomes = {t["nome"] for t in mcp_hub.listar_ferramentas()}
        self.assertEqual(nomes, {"git_status", "systemd_status", "memoria_buscar", "memoria_anotar", "finops_relatorio"})

    def test_desconhecida(self):
        self.assertFalse(mcp_hub.executar_ferramenta("rm_rf")["ok"])

    def test_git_status_bloqueia_traversal(self):
        self.assertFalse(mcp_hub.executar_ferramenta("git_status", {"projeto": "../etc"})["ok"])

    def test_git_status_repo_real(self):
        r = mcp_hub.executar_ferramenta("git_status", {"projeto": "Assessor-Programacao"})
        self.assertTrue(r["ok"])
        self.assertIn("branch", r)

    def test_systemd_whitelist(self):
        self.assertFalse(mcp_hub.executar_ferramenta("systemd_status", {"servico": "sshd.service"})["ok"])

    def test_memoria_anotar_vazio(self):
        self.assertFalse(mcp_hub.executar_ferramenta("memoria_anotar", {"texto": " "})["ok"])

    def test_memoria_buscar_mock(self):
        with patch.object(mcp_hub.mentalista, "buscar_semantica", return_value={"resultados": []}) as m:
            r = mcp_hub.executar_ferramenta("memoria_buscar", {"termo": "x", "limite": 99})
        self.assertTrue(r["ok"])
        self.assertEqual(m.call_args.kwargs["n"], 20)
