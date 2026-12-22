"""Compare retrieval methods.

  python eval/run.py search     which method finds the right passage (free, no model)
  python eval/run.py answers    full answers, scored by code (needs a key, costs cents)
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from filings import index, llm, retrieve
from filings.answer import METHODS, answer, norm

HERE = Path(__file__).parent
QUESTIONS = [json.loads(x) for x in (HERE / "questions.jsonl").read_text().splitlines()]


def written(value: float) -> set[str]:
    """How a figure is printed in a 10-K table: millions, thousands, or per share."""
    a = abs(value)
    if a < 1e4:
        return {f"{a:.2f}"}
    return {f"{a / 1e6:,.0f}", f"{a / 1e6:,.1f}", f"{a / 1e3:,.0f}"}


def holds_answer(q: dict, text: str) -> bool:
    if "words" in q:
        return all(w in text.lower() for w in q["words"])
    return any(re.search(rf"(?<![\d,.]){re.escape(w)}(?![\d,]|\.\d)", text) for w in written(q["value"]))


def search_test() -> None:
    db = index.connect()
    # growth and "not reported" answers are not printed anywhere, so there is nothing to find
    qs = [q for q in QUESTIONS if q["kind"] not in ("growth", "missing")]
    rows = []
    for name in ("keyword", "vector", "hybrid"):
        for q in qs:
            t = time.perf_counter()
            ids = getattr(retrieve, name)(db, q["question"], 20)
            ms = (time.perf_counter() - t) * 1000
            got = [db.execute("select filing, text from chunks where id=?", (i,)).fetchone() for i in ids]
            rank = next((n for n, g in enumerate(got, 1) if g["filing"] in q["filings"] and holds_answer(q, g["text"])), 0)
            rows.append({"method": name, "id": q["id"], "rank": rank, "right_filing": sum(g["filing"] in q["filings"] for g in got[:8]), "ms": round(ms, 1)})
    save("search.csv", rows)
    print(f"{'method':10}{'in top 1':>10}{'in top 8':>10}{'in top 20':>11}{'median ms':>11}{'top 8 from a right filing':>27}   of {len(qs)}")
    for name in ("keyword", "vector", "hybrid"):
        r = [x for x in rows if x["method"] == name]
        print(f"{name:10}" + "".join(f"{sum(0 < x['rank'] <= k for x in r):>{w}}" for k, w in ((1, 10), (8, 10), (20, 11)))
              + f"{sorted(x['ms'] for x in r)[len(r) // 2]:>11}{sum(x['right_filing'] for x in r) / (8 * len(r)):>27.0%}")


def grade(q: dict, reply: dict, db) -> tuple[bool, str]:
    """Right only if the number and its label are both right."""
    text = str(reply.get("answer") or "")
    if q["kind"] == "missing":
        ok = reply.get("not_disclosed") is True and reply.get("value") is None
        return ok, "" if ok else "gave a figure the company does not report" if reply.get("value") is not None else "did not say it is not reported"
    if "words" in q:
        body = norm(f"{text} {reply.get('quote') or ''}")
        if not all(norm(w) in body for w in q["words"]):
            return False, "wrong or no answer"
        if "Quote" in q["question"]:
            src = norm(" ".join(r["text"] for r in db.execute("select text from chunks where filing=?", (q["filings"][0],))))
            if norm(reply.get("quote") or "-") not in src:
                return False, "quote is not in the filing"
        return True, ""
    try:
        got = float(str(reply.get("value")).replace(",", ""))
    except ValueError:
        return False, "no answer"
    want = q["value"]
    tol = 0.15 if q["kind"] == "growth" else 0.006 if abs(want) < 1e4 else abs(want) * 0.002
    if abs(got) >= 1e4:  # "$16.6 billion" is right for 16,635 million: allow rounding to 3 or more figures
        digits = f"{abs(got):.0f}".rstrip("0")
        if len(digits) >= 3:
            tol = max(tol, 10 ** (len(f"{abs(got):.0f}") - len(digits)) / 2)
    if abs(abs(got) - abs(want)) > tol:
        return False, "wrong number"
    if got * want < 0 and "loss" not in text.lower():
        return False, "wrong sign"
    if str(reply.get("year_end") or "")[:7] != q["year_end"]:
        return False, "right number, wrong period"
    if "company" in q and q["company"].lower() not in text.lower():
        return False, "right number, wrong company"
    return True, ""


def save(name: str, rows: list[dict]) -> None:
    path = HERE / "results" / name
    path.parent.mkdir(exist_ok=True)
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, rows[0].keys())
        w.writeheader()
        w.writerows(rows)


def answer_test(methods: list[str], limit: int | None) -> None:
    db = index.connect()
    retrieve.vector(db, "warm up", 1)
    qs = QUESTIONS[:limit]

    def one(job):
        m, q = job
        con = index.connect()  # sqlite connections are not shared between threads
        try:
            r = answer(con, q["question"], m)
            ok, why = grade(q, r.reply, con)
            return {"method": m, "id": q["id"], "kind": q["kind"], "right": int(ok), "why": why,
                    "usd": f"{r.usage.cost:.6f}", "tokens": r.usage.tokens_in + r.usage.tokens_out, "calls": r.usage.calls,
                    "seconds": round(r.seconds, 2), "reply": json.dumps(r.reply)}
        except (llm.NoKey, llm.OverBudget):
            raise
        except Exception as e:  # one failed call is a failed answer, not a failed run
            return {"method": m, "id": q["id"], "kind": q["kind"], "right": 0, "why": f"error: {e}", "usd": 0, "tokens": 0,
                    "calls": 0, "seconds": 0, "reply": ""}
        finally:
            con.close()

    with ThreadPoolExecutor(12) as pool:
        rows = list(pool.map(one, [(m, q) for m in methods for q in qs]))
    save("answers.csv" if not limit else "answers-partial.csv", rows)
    kinds = list(dict.fromkeys(q["kind"] for q in qs))
    print(f"{'method':9}{'right':>8}  " + "".join(f"{k:>10}" for k in kinds) + f"{'$ / 1000':>10}{'tokens':>9}{'seconds':>9}")
    for m in methods:
        r = [x for x in rows if x["method"] == m]
        by = defaultdict(list)
        for x in r:
            by[x["kind"]].append(x["right"])
        print(f"{m:9}{sum(x['right'] for x in r):>5}/{len(r)}  " + "".join(f"{f'{sum(by[k])}/{len(by[k])}':>10}" for k in kinds)
              + f"{sum(float(x['usd']) for x in r) / len(r) * 1000:>10.2f}{sum(x['tokens'] for x in r) // len(r):>9}"
              + f"{sorted(x['seconds'] for x in r)[len(r) // 2]:>9}")
    errors = [x for x in rows if x["why"].startswith("error")]
    if errors:
        print(f"{len(errors)} calls failed, first: {errors[0]['why'][:200]}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("test", choices=["search", "answers"])
    ap.add_argument("--methods", nargs="+", default=list(METHODS), choices=METHODS)
    ap.add_argument("--limit", type=int, help="only the first N questions")
    a = ap.parse_args()
    if a.test == "search":
        search_test()
    else:
        answer_test(a.methods, a.limit)
