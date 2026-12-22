"""Three ways to find passages: by words, by meaning, and both."""
from __future__ import annotations

import re
import sqlite3
from functools import lru_cache

import numpy as np

from . import index, sec

STOP = set(
    "a an and are as at be by did do does for from had has have how in is it its much many of on or "
    "that the their this to was were what when which who will with according say says describe".split()
)


def _where(tickers: list[str] | None, year: int | None) -> tuple[str, list]:
    sql, args = "", []
    if tickers:
        sql += f" and c.ticker in ({','.join('?' * len(tickers))})"
        args += tickers
    if year:
        sql += " and c.fiscal_year=?"
        args.append(year)
    return sql, args


def keyword(db: sqlite3.Connection, q: str, k: int = 8, tickers=None, year=None) -> list[int]:
    words = [w for w in re.findall(r"[A-Za-z0-9]+", q) if w.lower() not in STOP]
    if not words:
        return []
    where, args = _where(tickers, year)
    rows = db.execute(
        "select c.id from chunks_fts join chunks c on c.id=chunks_fts.rowid "
        f"where chunks_fts match ?{where} order by bm25(chunks_fts) limit ?",
        [" OR ".join(f'"{w}"' for w in words), *args, k],
    )
    return [r[0] for r in rows]


@lru_cache(1)
def _vectors():
    return np.load(sec.DATA / "vectors.npy", mmap_mode="r"), index.embedder()


def vector(db: sqlite3.Connection, q: str, k: int = 8, tickers=None, year=None) -> list[int]:
    vecs, model = _vectors()
    scores = vecs @ next(iter(model.query_embed(q)))
    if tickers or year:
        where, args = _where(tickers, year)
        keep = np.array([r[0] - 1 for r in db.execute(f"select c.id from chunks c where 1{where}", args)], dtype=int)
        order = keep[np.argsort(-scores[keep])[:k]]
    else:
        order = np.argsort(-scores)[:k]
    return [int(i) + 1 for i in order]  # chunk ids start at 1


def hybrid(db: sqlite3.Connection, q: str, k: int = 8, tickers=None, year=None) -> list[int]:
    """Reciprocal rank fusion, the standard way to merge two ranked lists."""
    score: dict[int, float] = {}
    for method in (keyword, vector):
        for rank, i in enumerate(method(db, q, 40, tickers, year)):
            score[i] = score.get(i, 0) + 1 / (60 + rank)
    return sorted(score, key=score.get, reverse=True)[:k]


def passages(db: sqlite3.Connection, ids: list[int]) -> str:
    out = []
    for i in ids:
        r = db.execute(
            "select c.*, f.company, f.period_end from chunks c join filings f on f.id=c.filing where c.id=?", (i,)
        ).fetchone()
        out.append(
            f"[{i}] {r['company']} 10-K for fiscal {r['fiscal_year']} (year ended {r['period_end']}), "
            f"{r['section'] or 'front matter'}\n{r['text']}"
        )
    return "\n\n".join(out) or "Nothing found."
