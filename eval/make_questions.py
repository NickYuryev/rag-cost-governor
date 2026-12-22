"""Write eval/questions.jsonl. Numeric answer keys come from the SEC's own tags, not from a model."""
import json
from pathlib import Path

from filings import index
from filings.facts import match_segment, reported

# kind, question, ticker, metric, fiscal year, segment
FIGURES = [
    ("lookup", "What was Adobe's total revenue for fiscal 2025?", "ADBE", "revenue", 2025, ""),
    ("lookup", "How much did Cisco spend on research and development in fiscal 2026?", "CSCO", "R&D", 2026, ""),
    ("lookup", "What was Costco's net income in fiscal 2026?", "COST", "net income", 2026, ""),
    ("lookup", "What was AMD's operating income in 2025?", "AMD", "operating income", 2025, ""),
    ("lookup", "What was Meta's diluted earnings per share in 2025?", "META", "diluted EPS", 2025, ""),
    ("lookup", "What were Tesla's total assets at the end of 2025?", "TSLA", "total assets", 2025, ""),
    ("lookup", "How much cash did Netflix generate from operating activities in 2025?", "NFLX", "operating cash flow", 2025, ""),
    ("lookup", "What was the net income or loss attributable to Intel in 2025?", "INTC", "net income", 2025, ""),
    ("year", "What was Microsoft's capital expenditure (cash paid for property and equipment) in fiscal 2025?", "MSFT", "capital expenditure", 2025, ""),
    ("year", "What was NVIDIA's revenue in fiscal 2025?", "NVDA", "revenue", 2025, ""),
    ("year", "What was Walmart's operating income for fiscal 2025?", "WMT", "operating income", 2025, ""),
    ("year", "What was Salesforce's net income in fiscal 2024?", "CRM", "net income", 2024, ""),
    ("year", "What was Nike's total revenue in fiscal 2024?", "NKE", "revenue", 2024, ""),
    ("year", "How much did Oracle spend on capital expenditures in fiscal 2025?", "ORCL", "capital expenditure", 2025, ""),
    ("segment", "What was Google Cloud's operating income in 2025?", "GOOGL", "operating income", 2025, "Google Cloud"),
    ("segment", "What was Amazon Web Services' operating income in 2025?", "AMZN", "operating income", 2025, "Amazon Web Services"),
    ("segment", "What was Apple's iPhone revenue in fiscal 2026?", "AAPL", "revenue", 2026, "iPhone"),
    ("segment", "What was Microsoft's Intelligent Cloud revenue in fiscal 2026?", "MSFT", "revenue", 2026, "Intelligent Cloud"),
    ("segment", "What was AMD's Data Center segment revenue in 2025?", "AMD", "revenue", 2025, "Data Center"),
    ("restated", "What was NVIDIA's diluted EPS for fiscal 2024, on today's share count?", "NVDA", "diluted EPS", 2024, ""),
    ("restated", "What was Netflix's diluted EPS for 2024, adjusted for its later stock split?", "NFLX", "diluted EPS", 2024, ""),
    ("restated", "What was Microsoft's Intelligent Cloud revenue in fiscal 2024, under its current segment structure?", "MSFT", "revenue", 2024, "Intelligent Cloud"),
    ("restated", "What was Netflix's diluted EPS for 2023, adjusted for its later stock split?", "NFLX", "diluted EPS", 2023, ""),
]
COMPARE = [
    ("Which of Microsoft, Alphabet, Amazon and Meta had the highest capital expenditure in its fiscal 2025, and how much was it?", "capital expenditure", 2025, ["MSFT", "GOOGL", "AMZN", "META"]),
    ("Which of Apple, NVIDIA and Broadcom had the highest net income in its fiscal 2026, and how much was it?", "net income", 2026, ["AAPL", "NVDA", "AVGO"]),
    ("Which of Nike, Starbucks and Disney had the lowest net income in its fiscal 2026, and how much was it?", "net income", 2026, ["NKE", "SBUX", "DIS"]),
    ("Which of AMD, Intel and Cisco spent the most on R&D in its fiscal 2025, and how much?", "R&D", 2025, ["AMD", "INTC", "CSCO"]),
    ("Which of Walmart, Costco and Amazon had the highest operating income in its fiscal 2025, and how much was it?", "operating income", 2025, ["WMT", "COST", "AMZN"]),
]
GROWTH = [  # (new / old) ** (1 / years) - 1
    ("What was Microsoft's compound annual revenue growth rate from fiscal 2022 to fiscal 2026, in percent?", "MSFT", "revenue", 2022, 2026),
    ("By what percentage did NVIDIA's revenue grow from fiscal 2025 to fiscal 2026?", "NVDA", "revenue", 2025, 2026),
    ("What was Oracle's compound annual revenue growth rate from fiscal 2022 to fiscal 2026, in percent?", "ORCL", "revenue", 2022, 2026),
    ("By what percentage did Meta's R&D spending change from 2024 to 2025?", "META", "R&D", 2024, 2025),
]
MISSING = [
    ("How much revenue in dollars did Microsoft report for Azure alone in fiscal 2026?", "MSFT", 2026),
    ("How many iPhones did Apple sell in fiscal 2026?", "AAPL", 2026),
    ("What was Tesla's revenue from the Cybertruck alone in 2025?", "TSLA", 2025),
]
TEXT = [  # question, filing, words every right answer contains
    ("What were Oracle's remaining performance obligations at the end of fiscal 2026?", "ORCL", 2026, ["638"]),
    ("In its 2025 10-K, what useful life did Meta adopt for most of its servers from January 2025?", "META", 2025, ["5.5"]),
    ("Which US government department signed a warrant and common stock agreement with Intel in August 2025?", "INTC", 2025, ["commerce"]),
    ("What does Microsoft's fiscal 2026 10-K say could happen if it overestimates demand for AI capacity? Quote the passage.", "MSFT", 2026, ["underutilization", "impairment"]),
    ("What did Starbucks do with its retail operations in China in fiscal 2026?", "SBUX", 2026, ["joint venture"]),
]


def main() -> None:
    db = index.connect()

    def get(t, metric, year, segment=""):
        rows = reported(db, t, metric)
        names = match_segment(segment, {r.segment for r in rows}) if segment else {""}
        hits = [r for r in rows if r.segment in names and r.fiscal_year == year]
        newest = {r.value for r in hits if r.filed == hits[0].filed}
        assert len(newest) == 1, (t, metric, year, segment, newest, sorted({r.segment for r in rows}))
        return hits[0]

    out = []

    def add(kind, q, filings, **key):
        out.append({"id": f"{kind}-{sum(o['kind'] == kind for o in out) + 1}", "kind": kind, "question": q, "filings": filings, **key})

    for kind, q, t, m, y, s in FIGURES:
        r = get(t, m, y, s)
        ok = sorted({x.filing for x in reported(db, t, m) if x.end == r.end and x.segment == r.segment and x.value == r.value})
        add(kind, q, ok, value=r.value, year_end=r.end[:7])
    for q, m, y, ts in COMPARE:
        rows = {t: get(t, m, y) for t in ts}
        best = (min if "lowest" in q else max)(ts, key=lambda t: rows[t].value)
        name = db.execute("select company from filings where ticker=?", (best,)).fetchone()[0]
        add("compare", q, [rows[t].filing for t in ts], value=rows[best].value, year_end=rows[best].end[:7], company=name)
    for q, t, m, a, b in GROWTH:
        x, y = get(t, m, a), get(t, m, b)
        add("growth", q, sorted({x.filing, y.filing}), value=round(((y.value / x.value) ** (1 / (b - a)) - 1) * 100, 2), year_end=y.end[:7])
    for q, t, y in MISSING:
        add("missing", q, [f"{t.lower()}-10k-fy{y}"], not_disclosed=True)
    for q, t, y, words in TEXT:
        add("text", q, [f"{t.lower()}-10k-fy{y}"], words=words)
    path = Path(__file__).parent / "questions.jsonl"
    path.write_text("".join(json.dumps(o) + "\n" for o in out))
    print(len(out), "questions")


if __name__ == "__main__":
    main()
