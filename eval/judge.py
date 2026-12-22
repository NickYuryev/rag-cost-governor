"""The fair rival: give the same model the same drafts and a search over the same filings, and let it judge.

Needs a key. Costs a few cents. Compares with eval/drafts/*/labels.csv like eval/drafts.py does.
"""
import csv
import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from drafts import HERE, load

from filings import index, llm
from filings.answer import RULES, SEARCH, _call

ASK = """Check every figure listed below against the company's 10-K filings. Use the search tool to find evidence.
Figures may be wrong in any way: value, year, unit, segment, metric or company. A rounded figure is right if it rounds correctly.
Reply with only a JSON array with one object per figure, in order: {{"n": number, "verdict": "right", "wrong" or "cannot tell"}}

{figures}"""


def judge(db, figures: list[tuple[int, str]], usage: llm.Usage) -> dict[int, str]:
    msgs = [{"role": "system", "content": RULES}, {"role": "user", "content": ASK.format(figures="\n".join(f"{n}. {t}" for n, t in figures))}]
    for turn in range(15):
        m = llm.chat(msgs, usage, max_tokens=4000, tools=[SEARCH], **({"tool_choice": "none"} if turn == 14 else {}))
        calls = m.get("tool_calls") or []
        if not calls:
            break
        msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
        for c in calls:
            msgs.append({"role": "tool", "tool_call_id": c["id"], "content": _call(db, c["function"]["name"], json.loads(c["function"]["arguments"] or "{}"), [])})
    try:
        return {int(x["n"]): str(x["verdict"]) for x in llm.parse_json(m.get("content"))}
    except (ValueError, KeyError, TypeError):
        return {}


def main() -> None:
    usage = llm.Usage()  # shortcut: shared across threads, totals may undercount slightly
    for batch in sorted(p for p in HERE.iterdir() if p.is_dir()):
        draft, claims = load(batch)
        hand = [r["by_hand"] for r in csv.DictReader((batch / "labels.csv").open())]
        def one(ticker, claims=claims):
            mine = [(n, f'{c.amount}, {c.segment} {c.metric} {"growth" if c.growth else ""} for {c.ticker} ({c.period}), in: "{re.sub(chr(10), " ", c.sentence)}"')
                    for n, c in enumerate(claims, 1) if c.ticker == ticker]
            con = index.connect()  # one connection per thread
            try:
                return judge(con, mine, usage)
            finally:
                con.close()

        got: dict[int, str] = {}
        with ThreadPoolExecutor(10) as pool:
            for part in pool.map(one, dict.fromkeys(c.ticker for c in claims)):
                got |= part
        table = Counter((h, got.get(n, "no answer")) for n, h in enumerate(hand, 1))
        print(batch.name)
        for (h, g), n in sorted(table.items()):
            print(f"  by hand: {h:14} model: {g:12} {n}")
        (batch / "judge.json").write_text(json.dumps(got, indent=0))
    print(f"${usage.cost:.4f}, {usage.calls} calls")


if __name__ == "__main__":
    main()
