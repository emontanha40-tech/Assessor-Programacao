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
    c.execute(
        "CREATE TABLE IF NOT EXISTS telemetria_ia (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
        "intent TEXT NOT NULL, tier TEXT NOT NULL, modelo TEXT NOT NULL, sucesso INTEGER NOT NULL, "
        "tentativas INTEGER NOT NULL DEFAULT 1, latencia_s REAL NOT NULL DEFAULT 0.0)"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS decisoes_executivas (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
        "projeto TEXT NOT NULL DEFAULT '', titulo TEXT NOT NULL, resumo TEXT NOT NULL, impacto TEXT NOT NULL DEFAULT 'alto')"
    )
    # Índice FTS5 para busca rápida ranqueada (BM25) em notas
    c.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS notas_fts USING fts5("
        "texto, projeto, tipo, content='notas', content_rowid='id')"
    )
    c.execute(
        "CREATE TRIGGER IF NOT EXISTS notas_ai AFTER INSERT ON notas BEGIN "
        "INSERT INTO notas_fts(rowid, texto, projeto, tipo) VALUES (new.id, new.texto, new.projeto, new.tipo); END;"
    )
    c.execute(
        "CREATE TRIGGER IF NOT EXISTS notas_ad AFTER DELETE ON notas BEGIN "
        "INSERT INTO notas_fts(notas_fts, rowid, texto, projeto, tipo) VALUES('delete', old.id, old.texto, old.projeto, old.tipo); END;"
    )
    c.execute(
        "CREATE TRIGGER IF NOT EXISTS notas_au AFTER UPDATE ON notas BEGIN "
        "INSERT INTO notas_fts(notas_fts, rowid, texto, projeto, tipo) VALUES('delete', old.id, old.texto, old.projeto, old.tipo); "
        "INSERT INTO notas_fts(rowid, texto, projeto, tipo) VALUES (new.id, new.texto, new.projeto, new.tipo); END;"
    )
    # Sincroniza notas antigas se o índice FTS5 estiver vazio
    cnt_n = c.execute("SELECT COUNT(*) FROM notas").fetchone()[0]
    cnt_f = c.execute("SELECT COUNT(*) FROM notas_fts").fetchone()[0]
    if cnt_n > 0 and cnt_f == 0:
        c.execute("INSERT INTO notas_fts(notas_fts) VALUES('rebuild')")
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


def buscar(termo: str, n: int = 8, projeto: str | None = None) -> list[dict]:
    """Busca ranqueada via SQLite FTS5 (BM25) com fallback automático para LIKE."""
    termo_limpo = (termo or "").strip()
    if not termo_limpo:
        return recentes(n=n, projeto=projeto)
    tokens = ["".join(ch for ch in w if ch.isalnum() or ch in "_-") for w in termo_limpo.split()]
    tokens = [t for t in tokens if len(t) >= 2]
    with _con() as c:
        if tokens:
            fts_q = " OR ".join(f'"{t}"*' for t in tokens[:8])
            try:
                sql = (
                    "SELECT n.id, n.ts, n.projeto, n.tipo, n.texto "
                    "FROM notas_fts f JOIN notas n ON n.id = f.rowid "
                    "WHERE notas_fts MATCH ?"
                )
                args: list = [fts_q]
                if projeto:
                    sql += " AND n.projeto = ?"
                    args.append(projeto)
                sql += " ORDER BY bm25(notas_fts), n.id DESC LIMIT ?"
                args.append(n)
                rows = c.execute(sql, args).fetchall()
                if rows:
                    return [dict(zip(("id", "ts", "projeto", "tipo", "texto"), r)) for r in rows]
            except sqlite3.OperationalError:
                pass
        sql = "SELECT id, ts, projeto, tipo, texto FROM notas WHERE texto LIKE ?"
        args_like: list = [f"%{termo_limpo}%"]
        if projeto:
            sql += " AND projeto = ?"
            args_like.append(projeto)
        sql += " ORDER BY id DESC LIMIT ?"
        args_like.append(n)
        rows = c.execute(sql, args_like).fetchall()
        return [dict(zip(("id", "ts", "projeto", "tipo", "texto"), r)) for r in rows]


def buscar_semantica(termo: str, projeto: str | None = None, n: int = 6) -> dict:
    """Busca híbrida unificada em notas (FTS5) e decisões executivas."""
    notas = buscar(termo, n=n, projeto=projeto)
    termo_low = (termo or "").strip().lower()
    decisoes = [
        d for d in obter_decisoes_projeto(projeto or "", limite=20)
        if not termo_low or termo_low in (d["titulo"] + " " + d["resumo"]).lower()
    ][:n]
    return {"notas": notas, "decisoes": decisoes}


def registrar_execucao(
    intent: str,
    tier: str,
    modelo: str,
    sucesso: bool,
    tentativas: int = 1,
    latencia_s: float = 0.0,
) -> int:
    with _con() as c:
        cur = c.execute(
            "INSERT INTO telemetria_ia (ts, intent, tier, modelo, sucesso, tentativas, latencia_s) VALUES (?,?,?,?,?,?,?)",
            (time.time(), intent or "geral", tier or "neon", modelo or "", 1 if sucesso else 0, max(1, int(tentativas)), float(latencia_s)),
        )
        return int(cur.lastrowid)


def taxa_acerto(intent: str | None = None, limite_dias: int = 30) -> dict[str, dict]:
    """Retorna estatísticas agregadas por tier: {tier: {total, sucessos, taxa, latencia_media}}."""
    corte = time.time() - limite_dias * 86400
    sql = "SELECT tier, COUNT(*), SUM(sucesso), AVG(latencia_s) FROM telemetria_ia WHERE ts >= ?"
    args: list = [corte]
    if intent:
        sql += " AND intent = ?"
        args.append(intent)
    sql += " GROUP BY tier"
    with _con() as c:
        rows = c.execute(sql, args).fetchall()
    out: dict[str, dict] = {}
    for tier, total, suc, lat in rows:
        tot = int(total or 0)
        ok = int(suc or 0)
        out[str(tier)] = {
            "total": tot,
            "sucessos": ok,
            "taxa": round(ok / tot, 3) if tot else 0.0,
            "latencia_media": round(float(lat or 0.0), 2),
        }
    return out


def registrar_decisao(projeto: str, titulo: str, resumo: str, impacto: str = "alto") -> int:
    """Registra uma decisão técnica ou arquitetural de longo prazo."""
    with _con() as c:
        cur = c.execute(
            "INSERT INTO decisoes_executivas (ts, projeto, titulo, resumo, impacto) VALUES (?,?,?,?,?)",
            (time.time(), (projeto or "").strip(), titulo.strip()[:200], resumo.strip()[:2500], impacto.strip()[:50]),
        )
        return int(cur.lastrowid)


def obter_decisoes_projeto(projeto: str, limite: int = 6) -> list[dict]:
    """Retorna as decisões mais recentes de um projeto."""
    proj = (projeto or "").strip()
    with _con() as c:
        cur = c.execute(
            "SELECT id, ts, projeto, titulo, resumo, impacto FROM decisoes_executivas "
            "WHERE projeto = ? OR projeto = '' ORDER BY id DESC LIMIT ?",
            (proj, limite),
        )
        return [dict(zip(("id", "ts", "projeto", "titulo", "resumo", "impacto"), r)) for r in cur.fetchall()]


def consolidar_memoria_executiva(projeto: str) -> str:
    """Retorna texto estruturado pronto para injeção no prompt do Programador Sênior."""
    decisoes = obter_decisoes_projeto(projeto, limite=6)
    if not decisoes:
        return ""
    linhas = [f"• [{time.strftime('%Y-%m-%d', time.gmtime(d['ts']))}] **{d['titulo']}:** {d['resumo']}" for d in decisoes]
    return "[MEMÓRIA EXECUTIVA DE LONGO PRAZO — DECISÕES HISTÓRICAS DO PROJETO]\n" + "\n".join(linhas)

