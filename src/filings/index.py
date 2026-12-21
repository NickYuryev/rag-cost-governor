"""Build and open the local index: facts and text in SQLite, vectors in one numpy file."""
from __future__ import annotations

import logging
import re
import sqlite3

import numpy as np

from . import sec

log = logging.getLogger("filings")

# Chosen for spread: year ends in seven different months, and recent splits at
# NVIDIA, Broadcom, Walmart and Netflix.
TICKERS = (
    "AAPL MSFT GOOGL NVDA AMZN META TSLA ORCL CRM ADBE AMD INTC CSCO AVGO NFLX WMT COST NKE DIS SBUX"
).split()
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
CHUNK_CHARS = 1800  # about 450 tokens; bge-small cuts off at 512

SCHEMA = """
create table filings(id text primary key, ticker, company, cik int, accession, filed, period_end,
                     fiscal_year int, url);
create table facts(filing text, ticker, concept, segment, axis, start, end, unit, value real, anchor);
create index facts_key on facts(ticker, concept, end);
create table chunks(id integer primary key, filing text, ticker, fiscal_year int, section, text);
create virtual table chunks_fts using fts5(head, text, tokenize='porter unicode61');
"""
ITEM = re.compile(r"^(?:part i+ ?,? ?)?item\s+(\d{1,2}[a-c]?)\b[ .|:—–-]*(.{0,80})", re.I)


def chunk(lines: list[str]) -> list[tuple[str, str]]:
    """Cut at line ends so a table row is never split; repeat a little for context."""
    out: list[tuple[str, str]] = []
    section, buf, size = "", [], 0

    def flush():
        if sum(map(len, buf)) > 200:
            out.append((section, "\n".join(buf)))

    for line in lines:
        m = ITEM.match(line)
        if m and len(line) < 130:
            flush()
            buf, size = [], 0
            section = f"Item {m[1].upper()} {m[2].strip(' .|')}".strip()
        for piece in re.findall(rf".{{1,{CHUNK_CHARS}}}(?:\s|$)|.{{1,{CHUNK_CHARS}}}", line):
            if size + len(piece) > CHUNK_CHARS and buf:
                flush()
                buf = [x for x in buf[-3:] if len(x) < 250]
                size = sum(map(len, buf))
            buf.append(piece.strip())
            size += len(piece)
    flush()
    return out


def short_name(company: str) -> str:
    name = re.sub(r"[,.]?\s+(inc|corp|corporation|co|company|ltd|platforms|systems|com)\b\.?", "", company, flags=re.I)
    return re.sub(r"/.*|\.com", "", name, flags=re.I).strip(" ,.").title()


def connect() -> sqlite3.Connection:
    path = sec.DATA / "filings.sqlite"
    if not path.exists():
        raise SystemExit("No index yet. Build it with: filings build")
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    db.row_factory = sqlite3.Row
    return db


def embedder():
    from fastembed import TextEmbedding

    return TextEmbedding(EMBED_MODEL)


def build(tickers: list[str], years: int, vectors: bool = True) -> None:
    sec.DATA.mkdir(parents=True, exist_ok=True)
    tmp = sec.DATA / "building.sqlite"
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript(SCHEMA)
    texts: list[str] = []
    for t in tickers:
        for f in sec.list_10ks(t, years):
            facts, lines = sec.parse(sec.download(f))
            name = short_name(f.company)
            db.execute(
                "insert into filings values(?,?,?,?,?,?,?,?,?)",
                (f.id, t, name, f.cik, f.accession, f.filed, f.period_end, f.fiscal_year, f.url),
            )
            db.executemany(
                "insert into facts values(?,?,?,?,?,?,?,?,?,?)",
                [(f.id, t, x.concept, x.segment, x.axis, x.start, x.end, x.unit, x.value, x.anchor) for x in facts],
            )
            pieces = chunk(lines)
            for section, text in pieces:
                head = f"{name} ({t}) 10-K fiscal {f.fiscal_year}, year ended {f.period_end}. {section}"
                cur = db.execute(
                    "insert into chunks(filing,ticker,fiscal_year,section,text) values(?,?,?,?,?)",
                    (f.id, t, f.fiscal_year, section, text),
                )
                db.execute("insert into chunks_fts(rowid,head,text) values(?,?,?)", (cur.lastrowid, head, text))
                texts.append(f"{head}\n{text}")
            log.info("%s: %d facts, %d passages", f.id, len(facts), len(pieces))
    db.commit()
    db.close()
    if vectors:
        log.info("embedding %d passages", len(texts))
        vecs = []
        for i, v in enumerate(embedder().embed(texts, batch_size=8), 1):
            vecs.append(v)
            if i % 1000 == 0:
                log.info("  %d/%d", i, len(texts))
        np.save(sec.DATA / "vectors.npy", np.asarray(vecs, dtype=np.float32))
    else:
        (sec.DATA / "vectors.npy").unlink(missing_ok=True)
    tmp.replace(sec.DATA / "filings.sqlite")
