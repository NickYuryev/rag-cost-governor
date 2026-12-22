import sqlite3

import pytest

from filings.check import Claim, check, parse_amount
from filings.index import SCHEMA


def verdict(db, sentence, amount, metric, ticker="MSFT", period="", year=0, segment="", growth=False):
    return check(Claim(sentence, amount, "", ticker, metric, segment, period, year, growth), db)


CASES = [
    # status, words the reason must contain, sentence, amount, metric, options
    ("confirmed", "331.8", "Microsoft revenue was $331.8 billion in fiscal 2026.", "$331.8 billion", "revenue", dict(period="fiscal 2026")),
    ("confirmed", "", "Microsoft revenue was $331,839 million in FY26.", "$331,839 million", "revenue", dict(period="FY26")),
    ("confirmed", "", "Microsoft revenue was nearly $332 billion in FY2026.", "$332 billion", "revenue", dict(period="FY2026")),
    ("wrong", "fiscal 2026", "Microsoft capex was $115.9 billion in fiscal 2025.", "$115.9 billion", "capital expenditure", dict(period="fiscal 2025")),
    ("wrong", "unit", "Microsoft revenue was $331.8 million in fiscal 2026.", "$331.8 million", "revenue", dict(period="fiscal 2026")),
    ("wrong", "operating income", "Microsoft net income was $155.2 billion in fiscal 2026.", "$155.2 billion", "net income", dict(period="fiscal 2026")),
    ("wrong", "reports", "Microsoft revenue was $345.1 billion in fiscal 2026.", "$345.1 billion", "revenue", dict(period="fiscal 2026")),
    ("outdated", "split", "NVIDIA diluted EPS was $11.93 in fiscal 2024.", "$11.93", "diluted EPS", dict(ticker="NVDA", period="fiscal 2024")),
    ("wrong", "split", "NVIDIA split-adjusted diluted EPS was $11.93 in fiscal 2024.", "$11.93", "diluted EPS", dict(ticker="NVDA", period="fiscal 2024")),
    ("confirmed", "first reported", "NVIDIA originally reported diluted EPS of $11.93 for fiscal 2024.", "$11.93", "diluted EPS", dict(ticker="NVDA", period="fiscal 2024")),
    ("confirmed", "1.19", "NVIDIA diluted EPS was $1.19 in fiscal 2024.", "$1.19", "diluted EPS", dict(ticker="NVDA", period="fiscal 2024")),
    ("wrong", "first reported", "NVIDIA's pre-split diluted EPS was $1.19 in fiscal 2024.", "$1.19", "diluted EPS", dict(ticker="NVDA", period="fiscal 2024")),
    ("unclear", "which year", "NVIDIA revenue was $130.5 billion in 2025.", "$130.5 billion", "revenue", dict(ticker="NVDA", period="2025")),
    ("wrong", "fiscal 2026", "NVIDIA revenue was $215.9 billion in 2025.", "$215.9 billion", "revenue", dict(ticker="NVDA", period="2025")),
    ("confirmed", "", "Alphabet revenue was $402.8 billion in 2025.", "$402.8 billion", "revenue", dict(ticker="GOOGL", period="2025")),
    ("confirmed", "", "Google Cloud operating income was $13.9 billion in 2025.", "$13.9 billion", "operating income", dict(ticker="GOOGL", period="2025", segment="Google Cloud")),
    ("wrong", "Wrong part", "Google Cloud operating income was $129.0 billion in 2025.", "$129.0 billion", "operating income", dict(ticker="GOOGL", period="2025", segment="Google Cloud")),
    ("outdated", "87.46", "Microsoft Intelligent Cloud revenue was $105.4 billion in fiscal 2024.", "$105.4 billion", "revenue", dict(period="fiscal 2024", segment="Intelligent Cloud")),
    ("unconfirmed", "does not report", "Microsoft Azure revenue was $98.7 billion in fiscal 2026.", "$98.7 billion", "revenue", dict(period="fiscal 2026", segment="Azure")),
    ("wrong", "Microsoft Cloud", "Microsoft Azure revenue was $214.4 billion in fiscal 2026.", "$214.4 billion", "revenue", dict(period="fiscal 2026", segment="Azure")),
    ("wrong", "Wrong company", "Microsoft R&D was $61.1 billion in fiscal 2025.", "$61.1 billion", "R&D", dict(period="fiscal 2025")),
    ("confirmed", "+17.8%", "Microsoft revenue grew 18% in fiscal 2026.", "18%", "revenue", dict(period="fiscal 2026", growth=True)),
    ("wrong", "+17.8%", "Microsoft revenue grew 24% in fiscal 2026.", "24%", "revenue", dict(period="fiscal 2026", growth=True)),
    ("unclear", "direction", "Microsoft revenue fell 18% in fiscal 2026.", "18%", "revenue", dict(period="fiscal 2026", growth=True)),
    ("confirmed", "", "Intel had a net loss of $267 million in 2025.", "$267 million", "net income", dict(ticker="INTC", period="2025")),
    ("wrong", "sign", "Intel net income was $267 million in 2025.", "$267 million", "net income", dict(ticker="INTC", period="2025")),
    ("confirmed", "17.95", "Microsoft diluted EPS was about $18.00 in fiscal 2026.", "$18.00", "diluted EPS", dict(period="fiscal 2026")),
    ("wrong", "basic EPS", "Microsoft diluted EPS was $18.00 in fiscal 2026.", "$18.00", "diluted EPS", dict(period="fiscal 2026")),
    ("confirmed", "first reported", "NVIDIA diluted EPS was $1.19 in fiscal 2024, or $11.93 before its 10-for-1 stock split.", "$11.93", "diluted EPS", dict(ticker="NVDA", period="fiscal 2024")),
    ("confirmed", "", "NVIDIA diluted EPS was $1.19 in fiscal 2024, or $11.93 before its 10-for-1 stock split.", "$1.19", "diluted EPS", dict(ticker="NVDA", period="fiscal 2024")),
    ("confirmed", "", "Intel revenue was $53.1 billion in 2024, with a net loss of $18.8 billion.", "$53.1 billion", "revenue", dict(ticker="INTC", period="2024")),
    ("confirmed", "", "Intel revenue was $53.1 billion in 2024, with a net loss of $18.8 billion.", "$18.8 billion", "net income", dict(ticker="INTC", period="2024")),
    ("wrong", "wrong sign", "Intel net income was $18.8 billion in 2024, after an operating loss.", "$18.8 billion", "net income", dict(ticker="INTC", period="2024")),
    ("confirmed", "-2.1%", "Intel revenue slipped about 2% in 2024.", "2%", "revenue", dict(ticker="INTC", period="2024", growth=True)),
    ("wrong", "+17.8%", "Microsoft revenue grew 17% in fiscal 2026.", "17%", "revenue", dict(period="fiscal 2026", growth=True)),
    ("confirmed", "+17.8%", "Microsoft revenue grew about 17% in fiscal 2026.", "17%", "revenue", dict(period="fiscal 2026", growth=True)),
    ("unclear", "which year", "Microsoft revenue was $331.8 billion.", "$331.8 billion", "revenue", {}),
    ("unconfirmed", "full-year", "Microsoft revenue was $331.8 billion in Q4 2026.", "$331.8 billion", "revenue", dict(period="Q4 2026")),
    ("unconfirmed", "Adjusted", "Microsoft non-GAAP net income was $133.7 billion in fiscal 2026.", "$133.7 billion", "net income", dict(period="fiscal 2026")),
    ("unconfirmed", "No figure", "Microsoft revenue was $143.0 billion in fiscal 2020.", "$143.0 billion", "revenue", dict(period="fiscal 2020")),
]


@pytest.mark.parametrize("status,words,sentence,amount,metric,opts", CASES, ids=[c[2][:60] for c in CASES])
def test_verdicts(db, status, words, sentence, amount, metric, opts):
    got = verdict(db, sentence, amount, metric, **opts)
    assert (got.status, words.lower() in got.reason.lower()) == (status, True), got.reason


def test_model_cannot_smuggle_in_a_claim(db):
    """The model "corrects" a wrong number or year; the draft must win."""
    draft = "Microsoft revenue was $345.1 billion in fiscal 2026."
    fixed = Claim(draft.replace("345.1", "331.8"), "$331.8 billion", "Microsoft", "MSFT", "revenue", "", "fiscal 2026", 2026)
    assert check(fixed, db, draft).status == "unconfirmed"
    draft = "Microsoft capex was $115.9 billion in fiscal 2025."
    c = Claim(draft, "$115.9 billion", "Microsoft", "MSFT", "capital expenditure", "", "fiscal 2025", 2026)
    assert check(c, db, draft).status == "wrong"


def test_period_must_be_in_the_draft(db):
    draft = "Microsoft capex was $115.9 billion in fiscal 2025."
    c = Claim(draft, "$115.9 billion", "Microsoft", "MSFT", "capital expenditure", "", "fiscal 2026", 2026)
    assert check(c, db, draft).status != "confirmed"


@pytest.mark.parametrize(
    "text,value,step",
    [("$331.8 billion", 331.8e9, 1e8), ("$1.19", 1.19, 0.01), ("(2.2) billion", -2.2e9, 1e8), ("18%", 18, 1), ("$45,765,000,000", 45765e6, 1e6)],
)
def test_parse_amount(text, value, step):
    a = parse_amount(text)
    assert (a.value, a.step) == pytest.approx((value, step))


@pytest.mark.parametrize("amount, year, status", [("$281.7 billion", 2025, "confirmed"), ("$245.1 billion", 2025, "wrong"), ("$245.1 billion", 2024, "unclear")])
def test_a_year_earlier_is_counted_from_the_draft(db, amount, year, status):
    """The third case is the model naming the wrong year, which would make a wrong figure match."""
    s = f"That compares with {amount} a year earlier."
    draft = f"Microsoft revenue was $331.8 billion in fiscal 2026. {s}"
    assert check(Claim(s, amount, "", "MSFT", "revenue", "", "a year earlier", year), db, draft).status == status


def test_net_sales_and_total_revenue_are_kept_apart():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    db.execute("insert into filings values('w','WMT','Walmart',1,'a','2025-03-14','2025-01-31',2025,'u')")
    for tag, seg, value in (("Revenues", "", 680985e6), ("RevenueFromContractWithCustomerExcludingAssessedTax", "", 674538e6)):
        db.execute("insert into facts values('w','WMT',?,?,'','2024-02-01','2025-01-31','USD',?,'x')", ("us-gaap:" + tag, seg, value))

    def status(text, amount):
        s = text.format(amount)
        return check(Claim(s, amount, "", "WMT", "revenue", "", "fiscal 2025", 2025), db).status

    assert status("Walmart net sales were {} in fiscal 2025.", "$674.5 billion") == "confirmed"
    assert status("Walmart net sales were {} in fiscal 2025.", "$681.0 billion") == "wrong"
    assert status("Walmart revenue was {} in fiscal 2025.", "$681.0 billion") == "confirmed"
    assert status("Walmart revenue was {} in fiscal 2025.", "$674.5 billion") == "wrong"
    assert status("Walmart revenue, or net sales, was {} in fiscal 2025.", "$674.5 billion") == "unclear"


def test_segment_without_the_company_name():
    from filings.facts import match_segment
    assert match_segment("U.S.", {"Walmart US", "Walmart International", "Sam's Club US"}) == {"Walmart US"}
    assert match_segment("International", {"Walmart US", "Walmart International"}) == {"Walmart International"}


@pytest.mark.parametrize("draft, amount, status", [
    ("Microsoft revenue grew in fiscal 2026. It brought in $331.8 billion.", "$331.8 billion", "confirmed"),
    ("Microsoft revenue grew in fiscal 2026. It brought in $281.7 billion.", "$281.7 billion", "wrong"),
    ("Microsoft revenue grew. It brought in $331.8 billion.", "$331.8 billion", "unclear"),
])
def test_a_year_named_earlier_in_the_paragraph_is_used(db, draft, amount, status):
    s = draft.split(". ")[1]
    assert check(Claim(s, amount, "", "MSFT", "revenue", "", "", 0), db, draft).status == status


def test_a_two_digit_figure_from_another_year_is_explained(db):
    s = "Microsoft revenue was $0.28 trillion in fiscal 2026."
    v = check(Claim(s, "$0.28 trillion", "", "MSFT", "revenue", "", "fiscal 2026", 2026), db, s)
    assert v.status == "wrong" and v.reason.startswith("Wrong year")
