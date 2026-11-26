import subprocess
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

    def test_validar_pos_edicao_faz_rollback_de_py_quebrado(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=p, check=True)
            subprocess.run(["git", "config", "user.email", "t@t.local"], cwd=p, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=p, check=True)
            app = p / "app.py"
            app.write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "app.py"], cwd=p, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=p, check=True)

            app.write_text("def quebrado(:\n", encoding="utf-8")
            res = guardiao.validar_projeto_pos_edicao(p, auto_rollback=True)
            self.assertFalse(res["ok"])
            self.assertEqual(res["rolled_back"], ["app.py"])
            self.assertEqual(app.read_text(encoding="utf-8"), "x = 1\n")


if __name__ == "__main__":
    unittest.main()
