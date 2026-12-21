"""Fetch 10-Ks from EDGAR and read both the prose and the XBRL tags inside them."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import requests
from lxml import etree

DATA = Path(os.environ.get("FILINGS_DATA", "data"))
UA = {"User-Agent": os.environ.get("EDGAR_USER_AGENT", "filings-research contact@example.com")}

IX = "{http://www.xbrl.org/2013/inlineXBRL}"
XBRLI = "{http://www.xbrl.org/2003/instance}"
XBRLDI = "{http://xbrl.org/2006/xbrldi}"
BLOCKS = {"p", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "br", "table"}


@dataclass(frozen=True)
class Filing:
    ticker: str
    company: str
    cik: int
    accession: str
    filed: str
    period_end: str
    url: str

    @property
    def id(self) -> str:
        return f"{self.ticker.lower()}-10k-fy{self.fiscal_year}"

    @property
    def fiscal_year(self) -> int:
        # shortcut: names a fiscal year by the calendar year it ends in, true for every
        # company in the corpus; some retailers (Target, Home Depot) use the start year.
        return int(self.period_end[:4])


@dataclass(frozen=True)
class Fact:
    concept: str
    segment: str  # "" for the whole company
    axis: str
    start: str  # "" for a balance at a point in time
    end: str
    unit: str
    value: float
    anchor: str


def _get(url: str, path: Path, max_age_days: float | None = None) -> bytes:
    if path.exists():
        age = (time.time() - path.stat().st_mtime) / 86400
        if max_age_days is None or age < max_age_days:
            return path.read_bytes()
    r = requests.get(url, headers=UA, timeout=90)
    r.raise_for_status()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    tmp.write_bytes(r.content)
    tmp.replace(path)  # a killed download must not look like a cached filing
    time.sleep(0.15)  # EDGAR allows about 10 requests a second
    return r.content


def list_10ks(ticker: str, n: int) -> list[Filing]:
    tickers = json.loads(
        _get("https://www.sec.gov/files/company_tickers.json", DATA / "tickers.json", 30)
    )
    row = next((r for r in tickers.values() if r["ticker"] == ticker), None)
    if row is None:
        raise ValueError(f"unknown ticker {ticker}")
    cik = row["cik_str"]
    sub = json.loads(
        _get(
            f"https://data.sec.gov/submissions/CIK{cik:010d}.json",
            DATA / "submissions" / f"{ticker}.json",
            7,
        )
    )
    pages = [sub["filings"]["recent"]]
    out: list[Filing] = []
    older = list(sub["filings"]["files"])
    while True:
        page = pages.pop()
        for i, form in enumerate(page["form"]):
            if form != "10-K" or len(out) == n:
                continue
            acc = page["accessionNumber"][i]
            url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{page['primaryDocument'][i]}"
            out.append(
                Filing(ticker, sub["name"], cik, acc, page["filingDate"][i], page["reportDate"][i], url)
            )
        if len(out) == n or not older:
            return out
        name = older.pop(0)["name"]
        pages.append(
            json.loads(_get(f"https://data.sec.gov/submissions/{name}", DATA / "submissions" / name, 7))
        )


def download(f: Filing) -> bytes:
    return _get(f.url, DATA / "filings" / f"{f.id}.htm")


def _local(tag) -> str:
    return etree.QName(tag).localname.lower() if isinstance(tag, str) else ""


def _number(el) -> float | None:
    fmt = el.get("format", "").split(":")[-1]
    text = "".join(el.itertext()).strip()
    if "zero" in fmt or text in {"—", "–", "-"}:
        return 0.0
    try:
        v = float(text.replace(",", "").replace(" ", ""))
    except ValueError:
        return None  # numbers spelled out as words ("two")
    return (-v if el.get("sign") == "-" else v) * 10 ** int(el.get("scale") or 0)


def member_name(qname: str) -> str:
    name = re.sub(r"(Segment)?Member$", "", qname.split(":")[-1])
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)


def parse(html: bytes) -> tuple[list[Fact], list[str]]:
    """Return the tagged facts and the visible text, one line per paragraph or table row."""
    root = etree.fromstring(html, etree.XMLParser(recover=True, huge_tree=True))

    contexts = {}
    for c in root.iter(f"{XBRLI}context"):
        dims = [(d.get("dimension"), d.text.strip()) for d in c.iter(f"{XBRLDI}explicitMember")]
        if next(c.iter(f"{XBRLDI}typedMember"), None) is not None:
            continue
        # "cloud, within operating segments" is just cloud. On its own the tag is a subtotal
        # before corporate costs, so it must not pass as the company total.
        if len(dims) > 1:
            dims = [d for d in dims if not d[1].endswith("OperatingSegmentsMember")]
        if len(dims) > 1:
            continue  # cross-cuts such as "cloud revenue in Germany"
        p = {_local(e.tag): (e.text or "").strip() for e in c.iter() if isinstance(e.tag, str)}
        end = p.get("enddate") or p.get("instant")
        if end:
            contexts[c.get("id")] = (p.get("startdate", ""), end, dims[0] if dims else None)

    units = {}
    for u in root.iter(f"{XBRLI}unit"):
        ms = [m.text.split(":")[-1] for m in u.iter(f"{XBRLI}measure")]
        units[u.get("id")] = "/".join(ms)

    facts = []
    for el in root.iter(f"{IX}nonFraction"):
        ctx = contexts.get(el.get("contextRef"))
        value = _number(el)
        if ctx is None or value is None:
            continue
        start, end, dim = ctx
        facts.append(
            Fact(
                el.get("name"),
                member_name(dim[1]) if dim else "",
                dim[0].split(":")[-1] if dim else "",
                start,
                end,
                units.get(el.get("unitRef"), ""),
                value,
                el.get("id", ""),
            )
        )
    return facts, _lines(root)


def _lines(root) -> list[str]:
    lines: list[str] = []
    buf: list[str] = []

    def flush():
        text = re.sub(r"\s+", " ", "".join(buf)).strip()
        buf.clear()
        # "$ | 331,839 |" and "( | 12 | )" are one figure split over several table cells
        text = re.sub(r"(\$|\() ?\| ?", r"\1", text)
        text = re.sub(r" ?\| ?(\)|%)", r"\1", text)
        text = re.sub(r"(\| ?)+", "| ", text).strip(" |")
        if text and not re.fullmatch(r"\d{1,3}", text):  # bare page numbers
            lines.append(text)

    def walk(el, in_row):
        tag = _local(el.tag)
        if not tag:  # comment or processing instruction
            return
        if el.tag == f"{IX}header" or "display:none" in (el.get("style") or "").replace(" ", ""):
            return
        row = in_row or tag == "tr"
        block = tag in BLOCKS and not in_row
        if block:
            flush()
        if el.text:
            buf.append(el.text)
        for ch in el:
            walk(ch, row)
            if ch.tail:
                buf.append(ch.tail)
        if tag in {"td", "th"}:
            buf.append(" | ")
        elif in_row and tag in BLOCKS:
            buf.append(" ")
        if block:
            flush()

    sys.setrecursionlimit(max(sys.getrecursionlimit(), 10000))
    body = next((e for e in root.iter() if _local(e.tag) == "body"), root)
    walk(body, False)
    flush()
    return lines
