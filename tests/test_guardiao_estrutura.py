import tempfile
import unittest
from pathlib import Path

from assessor import guardiao


class TestGuardiaoEstrutura(unittest.TestCase):
    def test_projeto_limpo_retorna_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "MAPA.md").write_text("# Mapa\n", encoding="utf-8")
            (p / "STATUS_ATUAL.md").write_text("# Status\n", encoding="utf-8")
            (p / "README.md").write_text("# Readme\n", encoding="utf-8")
            v = guardiao.auditar_estrutura_projeto(p)
            self.assertEqual(v.nivel, "ok")
            self.assertEqual(v.motivos, [])

    def test_detecta_md_solto_e_falta_mapa(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "IDEIAS.md").write_text("solto\n", encoding="utf-8")
            v = guardiao.auditar_estrutura_projeto(p)
            self.assertEqual(v.nivel, "aviso")
            texto = " | ".join(v.motivos)
            self.assertIn("MAPA.md", texto)
            self.assertIn("STATUS_ATUAL.md", texto)
            self.assertIn("IDEIAS.md", texto)


if __name__ == "__main__":
    unittest.main()
