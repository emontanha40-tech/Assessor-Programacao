import tempfile
import unittest
from pathlib import Path

from assessor import cache_semantico as cs


class TestCache(unittest.TestCase):
    def test_exato_e_similar(self):
        a = Path(tempfile.mkdtemp()) / "c.json"
        p = "Como reiniciar o serviço nginx no servidor ubuntu agora?"
        self.assertIsNone(cs.buscar(p, a))
        cs.guardar(p, "systemctl restart nginx", "m", a)
        self.assertEqual(cs.buscar(p.upper(), a)["texto"], "systemctl restart nginx")
        self.assertIsNone(cs.buscar("Qual a capital da França e sua população total?", a))

    def test_inelegivel(self):
        a = Path(tempfile.mkdtemp()) / "c.json"
        cs.guardar("oi", "x", "m", a)
        self.assertFalse(a.exists())


if __name__ == "__main__":
    unittest.main()
