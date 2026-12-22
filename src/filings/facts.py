"""Look up reported figures: one company, one metric, one fiscal year, optionally one segment."""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import date

REVENUE = [
    "us-gaap:Revenues",
    "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax",
    "us-gaap:RevenueFromContractWithCustomerIncludingAssessedTax",
]
# Earlier tags win: "revenue" means the total line when a company reports both.
METRICS: dict[str, list[str]] = {
    "revenue": REVENUE,
    "cost of revenue": ["us-gaap:CostOfRevenue", "us-gaap:CostOfGoodsAndServicesSold"],
    "gross profit": ["us-gaap:GrossProfit"],
    "operating income": ["us-gaap:OperatingIncomeLoss"],
    "net income": ["us-gaap:NetIncomeLoss", "us-gaap:ProfitLoss"],
    "diluted EPS": ["us-gaap:EarningsPerShareDiluted"],
    "basic EPS": ["us-gaap:EarningsPerShareBasic"],
    "R&D": [
        "us-gaap:ResearchAndDevelopmentExpense",
        "us-gaap:ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost",
        "us-gaap:ResearchAndDevelopmentExpenseSoftwareExcludingAcquiredInProcessCost",
    ],
    "capital expenditure": [
        "us-gaap:PaymentsToAcquirePropertyPlantAndEquipment",
        "us-gaap:PaymentsToAcquireProductiveAssets",
    ],
    "operating cash flow": [
        "us-gaap:NetCashProvidedByUsedInOperatingActivities",
        "us-gaap:NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
    ],
    "share repurchases": ["us-gaap:PaymentsForRepurchaseOfCommonStock"],
    "stock-based compensation": ["us-gaap:ShareBasedCompensation"],
    "total assets": ["us-gaap:Assets"],
    "cash and equivalents": ["us-gaap:CashAndCashEquivalentsAtCarryingValue"],
}


@dataclass(frozen=True)
class Reported:
    value: float
    unit: str
    end: str
    segment: str
    concept: str
    filing: str
    filed: str
    url: str

    @property
    def fiscal_year(self) -> int:
        return int(self.end[:4])


def _digits(v: float) -> int:
    return len(f"{v:.10g}".replace(".", "").replace("-", "").strip("0"))


def _is_year(start: str, end: str) -> bool:
    return not start or 350 <= (date.fromisoformat(end) - date.fromisoformat(start)).days <= 372


def reported(db: sqlite3.Connection, ticker: str, metric: str, tags: tuple[str, ...] = ()) -> list[Reported]:
    """Every full-year figure for a metric, newest filing first, one per filing/period/segment."""
    out: dict[tuple, Reported] = {}
    rank: dict[tuple, int] = {}
    year_ends = {r["period_end"] for r in db.execute("select period_end from filings where ticker=?", (ticker,))}
    months = {e[5:7] for e in year_ends}
    for i, concept in enumerate(tags or METRICS[metric]):
        rows = db.execute(
            "select f.*, g.filed, g.url from facts f join filings g on g.id=f.filing "
            "where f.ticker=? and f.concept=? order by g.filed desc",
            (ticker, concept),
        )
        for r in rows:
            if not _is_year(r["start"], r["end"]) or not _near_year_end(r["end"], months):
                continue
            key = (r["filing"], r["end"], r["axis"], r["segment"])
            # The same figure is tagged in tables and, rounded, in sentences. Keep the fullest.
            if key in out and (rank[key] < i or _digits(out[key].value) >= _digits(r["value"])):
                continue
            rank[key] = i
            out[key] = Reported(
                r["value"], r["unit"], r["end"], r["segment"], concept, r["filing"], r["filed"],
                f"{r['url']}#{r['anchor']}",
            )
    return sorted(out.values(), key=lambda x: x.filed, reverse=True)


def net_sales(db: sqlite3.Connection, ticker: str) -> list[Reported]:
    """Revenue without membership fees, for the retailers that report both."""
    rows = reported(db, ticker, "revenue", (*REVENUE[1:], REVENUE[0]))
    if any(r.segment == "Membership" for r in rows) and not any(r.concept == REVENUE[0] for r in reported(db, ticker, "revenue") if r.segment):
        # Costco tags net sales as its "Product" line, not as a company-wide figure
        rows = [replace(r, segment="") if r.segment == "Product" else r for r in rows if r.segment]
    return rows


def _near_year_end(end: str, months: set[str]) -> bool:
    # 52/53-week years drift by a few days, sometimes across a month end
    m, d = int(end[5:7]), int(end[8:10])
    near = {m, m - 1 or 12} if d < 8 else {m, m % 12 + 1} if d > 24 else {m}
    return any(int(x) in near for x in months)


def squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower().replace("&", "and"))


def match_segment(wanted: str, names: set[str]) -> set[str]:
    """Segment tags that mean the phrase used, e.g. "AWS" or "iPhone". Empty if none do."""
    def core(s: str) -> str:
        return squash(re.sub(r"\b(segment|division|business|unit|revenues?|sales|fees?|the)\b", "", s, flags=re.I))

    # Both forms, so that "Automotive" finds the segment and the product line. If they differ, the checker asks.
    hits = {n for n in names if n and (squash(n) == squash(wanted) or (core(wanted) and core(n) == core(wanted)))}
    if hits:
        return hits
    w = squash(wanted)
    hits = {n for n in names if len(w) > 1 and "".join(p[0] for p in n.split()).lower() == w}
    # "U.S." for "Walmart US": the segment name led by the company's own name
    return hits or {n for n in names if len(n.split()) > 1 and w and squash(n.split(" ", 1)[1]) == w}
