"""Answer one question with one of the methods being compared."""
from __future__ import annotations

import json
import re
import sqlite3
import time
from dataclasses import dataclass, field

from . import llm, retrieve
from .check import money
from .facts import METRICS, match_segment, reported

FORMAT = """Reply with only this JSON:
{"answer": "one or two sentences, naming the company and the fiscal year",
 "value": the main number in full, e.g. 331839000000 or 17.95 or 13.7 for a percentage, or null,
 "year_end": "YYYY-MM the fiscal year in your answer ended", or null,
 "not_disclosed": true only if the company does not report this figure,
 "quote": "a passage copied word for word, if the question asks for one", or null}"""

RULES = """You answer questions about company annual reports (10-Ks).
Tables are in millions unless they say otherwise. A year in a question means the company's fiscal year.
If filings disagree about the same year, use the most recent filing.
Never substitute a different metric, year or segment for the one asked about."""

METHODS = ("memory", "keyword", "vector", "hybrid", "agent", "facts")

SEARCH = {
    "type": "function",
    "function": {
        "name": "search",
        "description": "Keyword search over 10-K passages. Use the words the filing would use.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "ticker": {"type": "string", "description": "limit to one company, e.g. MSFT"},
                "fiscal_year": {"type": "integer", "description": "limit to one filing year"},
            },
            "required": ["query"],
        },
    },
}
LOOKUP = {
    "type": "function",
    "function": {
        "name": "reported_figure",
        "description": "Full-year figures exactly as tagged in SEC filings, for every year on file.",
        "parameters": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string"},
                "metric": {"type": "string", "enum": list(METRICS)},
                "segment": {"type": "string", "description": "a segment or product, or leave out for the whole company"},
            },
            "required": ["ticker", "metric"],
        },
    },
}


@dataclass
class Result:
    method: str
    reply: dict
    usage: llm.Usage
    seconds: float
    passages: list[int] = field(default_factory=list)


def lookup(db: sqlite3.Connection, ticker: str, metric: str, segment: str = "") -> str:
    if metric not in METRICS:
        return f"Unknown metric. Use one of: {', '.join(METRICS)}"
    rows = reported(db, ticker.upper(), metric)
    if not rows:
        return f"{ticker} has no tagged {metric}. It may not report this figure."
    names = {r.segment for r in rows if r.segment}
    wanted = match_segment(segment, names) if segment else {""}
    if not wanted:
        return f"No {metric} is tagged for {segment}. Tagged parts: {', '.join(sorted(names)) or 'none'}"
    latest: dict[tuple, str] = {}
    for r in rows:  # newest filing first
        if r.segment in wanted:
            latest.setdefault(
                (r.end, r.segment),
                f"{r.segment or 'whole company'}, year ended {r.end}: {r.value:,.10g} {r.unit} ({money(r.value, r.unit)}), from {r.filing}",
            )
    return "\n".join(latest[k] for k in sorted(latest, reverse=True))


def _call(db, name: str, args: dict, seen: list[int]) -> str:
    try:
        if name == "search":
            t = args.get("ticker")
            ids = retrieve.keyword(db, args["query"], 6, [t.upper()] if t else None, args.get("fiscal_year"))
            seen += ids
            return retrieve.passages(db, ids)
        if name == "reported_figure":
            return lookup(db, args["ticker"], args["metric"], args.get("segment") or "")
    except (KeyError, TypeError, AttributeError, sqlite3.Error) as e:
        return f"Bad arguments: {e}"
    return "No such tool."


def answer(db: sqlite3.Connection, question: str, method: str) -> Result:
    if method not in METHODS:
        raise ValueError(f"unknown method {method}")
    usage, seen, t0 = llm.Usage(), [], time.monotonic()
    companies = ", ".join(
        f"{r['company']} ({r['ticker']})" for r in db.execute("select distinct company, ticker from filings")
    )
    if method in ("agent", "facts"):
        tools = [SEARCH] if method == "agent" else [LOOKUP, SEARCH]
        msgs = [
            {"role": "system", "content": f"{RULES}\nUse the tools to find evidence before you answer. Companies on file: {companies}.\n{FORMAT}"},
            {"role": "user", "content": question},
        ]
        for turn in range(10):
            m = llm.chat(msgs, usage, tools=tools, **({"tool_choice": "none"} if turn == 9 else {}))
            calls = m.get("tool_calls") or []
            if not calls:
                break
            msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
            for c in calls:
                try:
                    args = json.loads(c["function"]["arguments"] or "{}")
                except json.JSONDecodeError:
                    args = {}
                msgs.append({"role": "tool", "tool_call_id": c["id"], "content": _call(db, c["function"]["name"], args, seen)})
        text = m.get("content")
    else:
        context = "You have no documents. If you are not sure, say so in the answer and leave value null."
        if method != "memory":
            seen = getattr(retrieve, method)(db, question)
            context = "Use only these passages:\n\n" + retrieve.passages(db, seen)
        text = llm.chat(
            [{"role": "system", "content": f"{RULES}\n{FORMAT}"}, {"role": "user", "content": f"{context}\n\nQuestion: {question}"}], usage
        ).get("content")
    try:
        reply = llm.parse_json(text)
        if not isinstance(reply, dict):
            raise ValueError
    except ValueError:
        reply = {"answer": text or "", "value": None, "year_end": None, "not_disclosed": False, "quote": None}
    return Result(method, reply, usage, time.monotonic() - t0, seen)


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()
