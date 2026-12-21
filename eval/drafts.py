"""Check the saved AI-written drafts and compare with the answers settled by hand (free, no model).

first/   8 companies. The rules were fixed using these, so the score is flattering.
second/  12 companies, written afterwards and run once with the rules frozen.
"""
import csv
import json
from collections import Counter
from pathlib import Path

from filings import index
from filings.check import check
from filings.extract import from_json, numbers_missed

HERE = Path(__file__).parent / "drafts"


def load(batch: Path):
    return (batch / "drafts.md").read_text(), from_json(json.loads((batch / "claims.json").read_text()))


def main() -> None:
    db = index.connect()
    for batch in sorted(p for p in HERE.iterdir() if p.is_dir()):
        draft, claims = load(batch)
        found = [check(c, db, draft) for c in claims]
        rows = list(csv.DictReader((batch / "labels.csv").open()))
        assert [r["amount"] for r in rows] == [c.amount for c in claims], "labels.csv does not match claims.json"
        print(f"{batch.name}: {len(claims)} figures")
        for (hand, got), n in sorted(Counter((r["by_hand"], v.status) for r, v in zip(rows, found, strict=True)).items()):
            print(f"  by hand: {hand:14} checker: {got:12} {n}")
        print("  figures no claim covers:", ", ".join(numbers_missed(draft, claims)) or "none")


if __name__ == "__main__":
    main()
