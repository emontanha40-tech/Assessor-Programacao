import unittest
from pathlib import Path

from assessor import regras

RAIZ = Path(__file__).resolve().parent.parent


class TestRegras(unittest.TestCase):
    def test_prefixo_tem_7_regras(self):
        t = regras.prefixo_projeto("X", "/tmp/x")
        self.assertIn("[PROJETO: X | PASTA: /tmp/x", t)
        for i in range(1, 8):
            self.assertIn(f"({i})", t)

    def test_extras(self):
        self.assertIn("backup", regras.regras_texto(extras=True))

    def test_docs_sincronizados(self):
        self.assertEqual((RAIZ / "docs/REGRAS_ENGENHEIRO_SENIOR.md").read_text(encoding="utf-8"), regras.regras_markdown())

    def test_arquivos_de_contexto_referenciam_regras(self):
        for n in ("CLAUDE.md", "GEMINI.md", "AGENTS.md"):
            self.assertIn("REGRAS_ENGENHEIRO_SENIOR", (RAIZ / n).read_text(encoding="utf-8"))
