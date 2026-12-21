"""Plant known mistakes in true statements and see what the checker says (free, no model).

This tests the rules, not the reading: the claims are handed over already extracted, and the
planted errors come from the same SEC data the checker uses.
"""
from __future__ import annotations

import csv
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

from filings import check as checker
from filings import index
from filings.check import Claim, check, parse_amount
from filings.facts import METRICS

reported = checker.reported = lru_cache(None)(checker.reported)  # same lookups, thousands of times


def write(v: float) -> str:
    """As an analyst would: four significant figures, or cents per share."""
    a = abs(v)
    if a < 1e4:
        return f"${a:.2f}"
    for size, word in ((1e12, "trillion"), (1e9, "billion"), (1e6, "million")):
        if a >= size:
            x = a / size
            return f"${x:.{max(0, 4 - len(str(int(x))))}f} {word}"
    return f"${a:,.0f}"


def main() -> None:
    db = index.connect()
    firms = {r["ticker"]: r["company"] for r in db.execute("select distinct ticker, company from filings")}
    rows = []

    def run(kind, t, metric, year, amount, truth, segment=""):
        a = parse_amount(amount)
        if kind != "true" and a.fits(truth):
            return  # rounds to the right answer, so it is not a mistake
        loss = " loss" if truth < 0 else ""
        s = f"{firms[t]} {segment} {metric}{loss} was {amount} in fiscal {year}."
        v = check(Claim(s, amount, "", t, metric, segment, f"fiscal {year}", year), db)
        rows.append([kind, v.status, s, v.reason])

    for t in firms:
        for metric in METRICS:
            now, first = {}, {}
            for r in reported(db, t, metric):
                key = (r.fiscal_year, r.segment)
                now.setdefault(key, r)
                first[key] = r
            for (year, seg), r in now.items():
                if not r.value or (seg and metric not in ("revenue", "operating income")):
                    continue
                run("true", t, metric, year, write(r.value), r.value, seg)
                if (year - 1, seg) in now and now[year - 1, seg].value:
                    run("wrong year", t, metric, year, write(now[year - 1, seg].value), r.value, seg)
                if seg and (year, "") in now:
                    run("company total for a segment", t, metric, year, write(now[year, ""].value), r.value, seg)
                if abs(r.value) > 1e4:
                    run("wrong unit", t, metric, year, write(r.value / 1000), r.value, seg)
                run("made-up number", t, metric, year, write(r.value * 1.037), r.value, seg)
                if first[year, seg].value != r.value:
                    run("figure later restated", t, metric, year, write(first[year, seg].value), r.value, seg)
                if metric == "net income" and not seg:
                    for other in reported(db, t, "operating income"):
                        if other.fiscal_year == year and not other.segment:
                            run("wrong metric", t, metric, year, write(other.value), r.value)
                            break
    out = Path(__file__).parent / "results" / "planted.csv"
    out.parent.mkdir(exist_ok=True)
    with out.open("w", newline="") as fh:
        csv.writer(fh).writerows([["planted", "verdict", "sentence", "reason"], *rows])
    by = defaultdict(Counter)
    for kind, status, *_ in rows:
        by[kind][status] += 1
    cols = ["confirmed", "wrong", "outdated", "unclear", "unconfirmed"]
    print(f"{'planted':30}" + "".join(f"{c:>13}" for c in cols))
    for kind, c in by.items():
        print(f"{kind:30}" + "".join(f"{c[x]:>13}" for x in cols))


if __name__ == "__main__":
    main()
