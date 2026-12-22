"""Check the numbers in a draft against SEC filings.

A model only finds the claims. Everything that decides a verdict is in this file and is
ordinary code, so the same claim always gets the same answer.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import asdict, dataclass
from datetime import date

from .facts import METRICS, Reported, match_segment, net_sales, reported

CONFIRMED, OUTDATED, WRONG, UNCLEAR, UNKNOWN = "confirmed", "outdated", "wrong", "unclear", "unconfirmed"
NOT_IN_DRAFT = "This claim does not appear word for word in the draft."
SCALES = {"trillion": 1e12, "tn": 1e12, "t": 1e12, "billion": 1e9, "bn": 1e9, "b": 1e9,
          "million": 1e6, "mn": 1e6, "m": 1e6, "thousand": 1e3, "k": 1e3}
AMOUNT = re.compile(
    r"(?P<neg>[-–−(])?\s*\$?\s*(?P<neg2>[-–−])?(?P<num>\d[\d,]*(?:\.\d+)?)\)?\s*(?P<scale>trillion|billion|million|thousand|tn|bn|mn|[tbmk])?\b\s*(?P<pct>%|percent|per cent)?",
    re.I,
)


@dataclass(frozen=True)
class Claim:
    sentence: str
    amount: str  # exactly as written, e.g. "$331.8 billion"
    company: str  # as written
    ticker: str
    metric: str  # a key of METRICS
    segment: str = ""  # as written, empty for the whole company
    period: str = ""  # as written, e.g. "fiscal 2026"
    year: int = 0  # the fiscal or calendar year the period refers to
    growth: bool = False  # a year-on-year change rather than an amount


@dataclass(frozen=True)
class Verdict:
    claim: Claim
    status: str
    reason: str
    source: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Amount:
    value: float
    step: float  # the size of the last digit written
    percent: bool
    digits: int

    def fits(self, actual: float) -> bool:
        return abs(abs(self.value) - abs(actual)) <= self.step / 2 * (1 + 1e-6)


def parse_amount(text: str) -> Amount | None:
    m = AMOUNT.search(text)
    if not m:
        return None
    num = m["num"].replace(",", "")
    scale = SCALES.get((m["scale"] or "").lower(), 1.0)
    decimals = len(num.split(".")[1]) if "." in num else 0
    sign = -1 if m["neg"] or m["neg2"] else 1
    step = 10.0**-decimals * scale
    if not decimals and scale == 1 and "," in m["num"]:
        # "331,839,000,000" is written to the million, not to the dollar
        step = 10.0 ** (len(num) - len(num.rstrip("0")))
    return Amount(sign * float(num) * scale, step, bool(m["pct"]), len(num.replace(".", "").lstrip("0")) if decimals else len(num.strip("0")))


def money(v: float, unit: str = "USD") -> str:
    sign, a = ("-" if v < 0 else ""), abs(v)
    if "shares" in unit and a < 1e4:
        return f"{sign}${a:,.2f}"
    for size, word in ((1e12, "trillion"), (1e9, "billion"), (1e6, "million")):
        if a >= size:
            return f"{sign}${a / size:,.4g} {word}"
    return f"{sign}${a:,.2f}"


SIGNED = ("operating income", "net income", "diluted EPS", "basic EPS")
ALIASES = {"GOOGL": ["Google"], "DIS": ["Disney"], "COST": ["Costco"], "AMZN": ["AWS"], "META": ["Facebook"]}


def names_company(text: str, ticker: str, company: str) -> bool:
    if re.search(rf"\b{ticker}\b", text):  # case matters: COST is not "cost"
        return True
    return any(re.search(rf"\b{re.escape(n)}\b", text, re.I) for n in [company, *ALIASES.get(ticker, [])])


def _year_label(r: Reported) -> str:
    end = date.fromisoformat(r.end)
    return f"fiscal {r.fiscal_year} (year ended {end.day} {end:%b %Y})"


def _stated_year(claim: Claim, draft: str) -> tuple[int | None, bool]:
    """The year, and whether it is called a fiscal year. Taken from the words, not from the model."""
    fiscal = r"fiscal|\bfy|year end"
    m = re.search(r"(?<!\d)(20\d\d)\b|\bFY\s?'?(\d\d)\b|'(\d\d)\b", claim.period, re.I)
    if m:
        return int(m[1]) if m[1] else 2000 + int(m[2] or m[3]), bool(re.search(fiscal, claim.period, re.I))
    # "a year earlier": count back from the latest year named so far in the paragraph
    at = draft.find(claim.sentence)
    said = draft[draft.rfind("\n\n", 0, at) + 1 : at + claim.sentence.find(claim.amount)]
    years = [int(y) for y in re.findall(r"(?<![\d$.,])(20\d\d)\b(?![,.]\d)", said)]
    years += [2000 + int(y) for y in re.findall(r"\bFY\s?'?(\d\d)\b", said, re.I)]
    back = 1 if re.search(r"earlier|before|prior|previous|preceding", claim.period, re.I) else 0
    if years and claim.year == max(years) - back:
        return claim.year, bool(re.search(fiscal, said, re.I))
    # No period at all ("net income fell to $3.8 billion"): the year named last before it in the paragraph
    near = re.findall(r"(?<![\d$.,])(20\d\d)\b(?![,.]\d)", said)
    if not claim.period.strip() and near:
        return int(near[-1]), bool(re.search(fiscal, said, re.I))
    return None, False


def _near(claim: Claim) -> str:
    """The words that belong to this amount: its sentence, cut at the amounts on either side."""
    i = claim.sentence.find(claim.amount)
    before, after = claim.sentence[:i], claim.sentence[i + len(claim.amount) :]
    return re.split(r"\$[\d.,]*\d", before)[-1] + claim.amount + after.split("$")[0]


def _is_loss(claim: Claim) -> bool:
    i = claim.sentence.find(claim.amount)
    before, after = claim.sentence[:i], claim.sentence[i + len(claim.amount) :]
    if re.match(r"\s*(net |operating |diluted )*loss", after, re.I):
        return True
    words = re.findall(r"\b(loss|income|profit|earnings|EPS)\b", before, re.I)
    return (words[-1].lower() == "loss") if words else bool(re.search(r"\bloss\b", after, re.I))


def check(claim: Claim, db: sqlite3.Connection, draft: str | None = None) -> Verdict:
    draft = draft if draft is not None else claim.sentence

    def v(status: str, reason: str, r: Reported | None = None) -> Verdict:
        return Verdict(claim, status, reason, r.url if r else "")

    # Nothing the model says is trusted unless the draft contains it.
    if any(x not in draft for x in (claim.sentence, claim.period)) or claim.amount not in claim.sentence:
        return v(UNKNOWN, NOT_IN_DRAFT)
    amount = parse_amount(claim.amount)
    if amount is None:
        return v(UNKNOWN, "Could not read this as a number.")
    filer = db.execute("select * from filings where ticker=? order by filed desc", (claim.ticker,)).fetchone()
    if filer is None:
        return v(UNKNOWN, f"No filings loaded for {claim.company or 'this company'}.")
    if not names_company(draft, filer["ticker"], filer["company"]):
        return v(UNKNOWN, "The draft does not name the company.")
    if claim.metric not in METRICS:
        return v(UNKNOWN, "Not a figure this tool can look up.")
    if re.search(r"\bq[1-4]\b|quarter|half|month|week|\bto date\b|\bytd\b", claim.period, re.I):
        return v(UNKNOWN, "Only full-year figures are loaded.")
    if re.search(r"non-?gaap|adjusted (?!for)|pro forma|constant currency|run[- ]rate", claim.sentence, re.I) and not re.search(
        r"split[- ]adjusted", claim.sentence, re.I
    ):
        return v(UNKNOWN, "Adjusted figures are not in the tagged SEC data.")
    year, said_fiscal = _stated_year(claim, draft)
    if year is None:
        return v(UNCLEAR, "The draft does not say which year this is for.")
    if amount.percent != claim.growth:
        return v(UNKNOWN, "Only amounts and year-on-year changes can be checked.")

    rows = reported(db, claim.ticker, claim.metric)
    if not rows:
        return v(UNKNOWN, f"{filer['company']} does not tag {claim.metric} in its filings.")

    if claim.metric == "revenue" and re.search(r"net (product )?sales", claim.sentence, re.I):
        net = net_sales(db, claim.ticker)
        if not re.search(r"revenue", claim.sentence, re.I):
            rows = net
        elif {r.value for r in net if not r.segment} - {r.value for r in rows if not r.segment}:
            return v(UNCLEAR, f"{filer['company']} reports both total revenue and net sales. Say which one this is.")

    segments: set[str] = {""}
    if claim.segment:
        segments = match_segment(claim.segment, {r.segment for r in rows if r.segment})
        if not segments:
            hit = _explain(amount, rows, db, claim, year, {claim.segment}) if not claim.growth else None
            if hit and hit[1].segment:
                return v(WRONG, f"No {claim.metric} is reported for {claim.segment}. {money(hit[1].value, hit[1].unit)} is {hit[1].segment}.", hit[1])
            return v(UNKNOWN, f"{filer['company']} does not report {claim.metric} for {claim.segment}.")
    mine = [r for r in rows if r.segment in segments]

    if claim.growth:
        return _check_growth(claim, amount, mine, year, said_fiscal, filer, v)

    # "in 2025" is ambiguous unless the company's year is the calendar year
    calendar = filer["period_end"][5:7] == "12"
    here = [r for r in mine if r.fiscal_year == year]
    if not here:
        have = sorted({r.fiscal_year for r in mine})
        hit = _explain(amount, rows, db, claim, year, segments)
        if hit:
            return v(WRONG, hit[0], hit[1])
        return v(UNKNOWN, f"No figure for {year}. Loaded years: {have[0]} to {have[-1]}." if have else f"No figure for {year}.")

    # Two tags can share a segment name on different axes; only call it if they agree.
    newest = [r for r in here if r.filed == here[0].filed]
    if len({r.value for r in newest}) > 1:
        both = " and ".join(sorted({money(r.value, r.unit) for r in newest}))
        if not any(amount.fits(r.value) for r in here):
            return v(WRONG, f"The filing reports {both} for {_year_label(newest[0])}.", newest[0])
        return v(UNCLEAR, f"The filing has more than one figure for {claim.segment}: {both}. Say which is meant.", newest[0])
    now = newest[0]
    old = next((r for r in here if amount.fits(r.value) and not amount.fits(now.value)), None)
    wants_old = re.search(r"pre-?split|before (the|its|a) .{0,20}split|originally|as first reported|unadjusted", _near(claim), re.I)
    wants_new = re.search(r"split[- ]adjusted|post-?split|adjusted for (the|its|a) .{0,20}split|restated|recast", _near(claim), re.I)

    if amount.fits(now.value) or (not old and _hedged(claim) and abs(abs(amount.value) / abs(now.value or 1) - 1) <= 0.005):
        if claim.metric in SIGNED and (now.value < 0) != (amount.value < 0 or _is_loss(claim)):
            return v(WRONG, f"Right size, wrong sign: the filing reports {money(now.value, now.unit)}.", now)
        first = min(here, key=lambda r: r.filed)
        if wants_old and not wants_new and not amount.fits(first.value):
            return v(WRONG, f"This is the restated figure. It was first reported as {money(first.value, first.unit)}.", now)
        if not said_fiscal and not calendar:
            return v(UNCLEAR, f"This matches {_year_label(now)}, which is not calendar {year}. Say which year is meant.", now)
        return v(CONFIRMED, f"Matches {_year_label(now)}: {money(now.value, now.unit)}.", now)
    if old:
        if wants_old and not wants_new:
            return v(CONFIRMED, f"Matches the figure first reported for {_year_label(old)}. Later filings show {money(now.value, now.unit)}.", old)
        what = "before the share split" if "shares" in now.unit and _split(old.value, now.value) else "before it was restated"
        status = WRONG if wants_new else OUTDATED
        return v(status, f"This is the figure from {what}. The latest filing shows {money(now.value, now.unit)}.", now)
    if claim.metric == "capital expenditure" and not claim.segment:
        leases = next((r for r in reported(db, claim.ticker, claim.metric, ("us-gaap:FinanceLeasePrincipalPayments",)) if r.fiscal_year == year and not r.segment), None)
        if leases and amount.fits(now.value + leases.value):
            return v(UNCLEAR, f"This includes {money(leases.value)} of finance lease payments. Without them it was {money(now.value)}. Say which is meant.", now)
    hit = _explain(amount, rows, db, claim, year, segments)
    if hit:
        return v(WRONG, f"{hit[0]} F{_year_label(now)[1:]} was {money(now.value, now.unit)}.", now)
    if amount.value and abs(abs(now.value / amount.value) - 1) < 0.02:
        return v(WRONG, f"Close, but {_year_label(now)} was {money(now.value, now.unit)}.", now)
    return v(WRONG, f"The filing reports {money(now.value, now.unit)} for {_year_label(now)}.", now)


def _hedged(claim: Claim) -> bool:
    words = r"(about|around|roughly|approximately|nearly|almost|near|some|just (over|under)|circa|~)\s*(a\s)?"
    return bool(re.search(words + re.escape(claim.amount), claim.sentence, re.I))


def _split(old: float, new: float) -> bool:
    ratio = abs(old / new) if new else 0
    return ratio > 1.4 and abs(ratio - round(ratio * 2) / 2) < 0.1 * ratio


def _check_growth(claim, amount, mine, year, said_fiscal, filer, v) -> Verdict:
    # Both years must come from one filing: growth across a restatement is not growth.
    for filing in dict.fromkeys(r.filing for r in mine):
        pair = {r.fiscal_year: r for r in mine if r.filing == filing}
        if year in pair and year - 1 in pair and pair[year - 1].value > 0:
            now, before = pair[year], pair[year - 1]
            actual = (now.value / before.value - 1) * 100
            text = f"{money(before.value, now.unit)} to {money(now.value, now.unit)} is {actual:+.1f}%"
            down = bool(re.search(r"\b(fell|fall|declin\w*|decreas\w*|down|drop\w*|shrank|lower|slipp?\w*|slid|reduc\w*|contract\w*)\b", claim.sentence, re.I))
            near = _hedged(claim) and abs(abs(amount.value) - abs(actual)) < amount.step
            if not (amount.fits(actual) or near):
                return v(WRONG, f"{text} in {_year_label(now)}.", now)
            if (actual < 0) != (down or amount.value < 0):
                return v(UNCLEAR, f"Check the direction: {text}.", now)
            if filer["period_end"][5:7] != "12" and not said_fiscal:
                return v(UNCLEAR, f"{text} in {_year_label(now)}, which is not calendar {year}.", now)
            return v(CONFIRMED, f"{text} in {_year_label(now)}.", now)
    return v(UNKNOWN, f"Not enough years loaded to work out growth for {year}.")


def _explain(amount, rows, db, claim, year, segments) -> tuple[str, Reported] | None:
    """Work out what the number really is, if it is a real number with the wrong label."""
    m = claim.metric
    if m in SIGNED and _is_loss(claim):
        rows = [r for r in rows if r.value < 0]
    # Same company, measure and part of the business in another year: unlikely by chance even at two digits
    for r in rows:
        if amount.digits >= 2 and r.segment in segments and r.fiscal_year != year and amount.fits(r.value):
            return f"Wrong year: {money(r.value, r.unit)} is {_year_label(r)}.", r
    if amount.digits < 3:
        return None  # "$12 billion" matches too many other things by chance
    for r in rows:
        if r.segment not in segments and r.fiscal_year == year and amount.fits(r.value):
            whose = r.segment or "the whole company"
            return f"Wrong part of the business: {money(r.value, r.unit)} is {whose}.", r
    for r in rows:
        if r.segment in segments and r.fiscal_year == year and r.value:
            for k, word in ((1e3, "a thousand"), (1e6, "a million"), (1e9, "a billion")):
                for f in (k, 1 / k):
                    if Amount(amount.value * f, amount.step * f, False, amount.digits).fits(r.value):
                        return f"Wrong unit: out by a factor of {word}.", r
    for other in METRICS:
        if other != m:
            for r in reported(db, claim.ticker, other):
                if r.segment in segments and r.fiscal_year == year and amount.fits(r.value):
                    return f"Wrong metric: {money(r.value, r.unit)} is {other}.", r
    if not claim.segment:
        for f in db.execute("select distinct ticker, company from filings where ticker<>?", (claim.ticker,)):
            for r in reported(db, f["ticker"], m):
                if not r.segment and r.fiscal_year == year and amount.fits(r.value):
                    return f"Wrong company: {money(r.value, r.unit)} is {f['company']}.", r
    return None
