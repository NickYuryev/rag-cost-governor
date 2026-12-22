"""Run the reading step on both draft batches with the model in FILINGS_MODEL, and score it. Needs a key; about a cent.

Figures are paired with the hand labels in draft order, by company, amount and whether it is growth.
"""
import csv
import json
import time
from collections import Counter, defaultdict, deque

from drafts import HERE, load

from filings import index, llm
from filings.check import parse_amount
from filings.extract import check_draft


def key(c):
    a = parse_amount(c.amount)
    return (c.ticker, round(abs(a.value), 6) if a else c.amount, c.growth)


def main():
    tot, cost, notes, start = Counter(), 0.0, [], time.time()
    for batch in ("first", "second"):
        draft, claims = load(HERE / batch)
        labels = list(csv.DictReader((HERE / batch / "labels.csv").open()))
        hand = defaultdict(deque)
        for c, row in zip(claims, labels, strict=True):
            hand[key(c)].append(row["by_hand"])
        try:
            verdicts, _, usage = check_draft(draft, index.connect())
        except Exception as e:  # report a model that fails, then go on
            notes.append(f"{batch} failed: {str(e)[:100]}")
            continue
        cost += usage.cost
        for v in verdicts:
            q = hand.get(key(v.claim))
            label = q.popleft() if q else "extra"
            tot[label, v.status] += 1
            if (v.status == "confirmed" and label not in ("right", "extra")) or (v.status == "wrong" and label in ("right", "extra")):
                notes.append(f"{batch} {label}->{v.status} {v.claim.ticker} {v.claim.amount} {v.claim.segment}: {v.reason[:80]}")
        tot["not listed"] += sum(len(q) for q in hand.values())

    def n(label):
        return sum(c for k, c in tot.items() if isinstance(k, tuple) and k[0] == label)

    print(json.dumps({
        "model": llm.model(), "cost": round(cost, 4), "seconds": round(time.time() - start),
        "wrong_flagged": f'{tot["wrong", "wrong"]}/{n("wrong")}',
        "bad_confirmed": tot["wrong", "confirmed"] + tot["superseded", "confirmed"] + tot["not checkable", "confirmed"],
        "right_confirmed": f'{tot["right", "confirmed"]}/{n("right")}', "right_flagged_wrong": tot["right", "wrong"],
        "extra": n("extra"), "hand_not_listed": tot["not listed"], "notes": notes,
    }, indent=1))


if __name__ == "__main__":
    main()
