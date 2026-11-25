"""Mentalista: memória de ideias, decisões e contexto compartilhada entre todos os projetos."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "dados" / "mentalista.db"


def _con() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=10)
    c.execute(
        "CREATE TABLE IF NOT EXISTS notas (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
        "projeto TEXT NOT NULL DEFAULT '', tipo TEXT NOT NULL, texto TEXT NOT NULL)"
    )
    return c


def anotar(texto: str, tipo: str = "ideia", projeto: str = "") -> int:
    with _con() as c:
        cur = c.execute("INSERT INTO notas (ts, projeto, tipo, texto) VALUES (?,?,?,?)",
                        (time.time(), projeto, tipo, texto.strip()[:2000]))
        return int(cur.lastrowid)


def recentes(n: int = 8, projeto: str | None = None, tipo: str | None = None) -> list[dict]:
    sql, args = "SELECT id, ts, projeto, tipo, texto FROM notas WHERE 1=1", []
    if projeto:
        sql += " AND projeto = ?"; args.append(projeto)
    if tipo:
        sql += " AND tipo = ?"; args.append(tipo)
    sql += " ORDER BY id DESC LIMIT ?"; args.append(n)
    with _con() as c:
        return [dict(zip(("id", "ts", "projeto", "tipo", "texto"), r)) for r in c.execute(sql, args)]


def buscar(termo: str, n: int = 8) -> list[dict]:
    with _con() as c:
        rows = c.execute("SELECT id, ts, projeto, tipo, texto FROM notas WHERE texto LIKE ? ORDER BY id DESC LIMIT ?",
                         (f"%{termo}%", n))
        return [dict(zip(("id", "ts", "projeto", "tipo", "texto"), r)) for r in rows]
