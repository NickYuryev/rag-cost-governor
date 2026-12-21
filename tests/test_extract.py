import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from filings import extract, index, llm, web
from filings.llm import Usage, parse_json

DRAFT = "Microsoft revenue was $331.8 billion in fiscal 2026. Its margin was 45%."
CLAIM = {"s": 1, "amount": "$331.8 billion", "ticker": "msft",
         "metric": "revenue", "segment": None, "period": "fiscal 2026", "year": 2026, "growth": False}


def reply(monkeypatch, content):
    monkeypatch.setattr(llm, "chat", lambda *a, **k: {"content": content})


def test_draft_is_checked_and_gaps_are_listed(db, monkeypatch):
    reply(monkeypatch, "```json\n" + json.dumps([CLAIM, CLAIM]) + "\n```")
    verdicts, missed, _ = extract.check_draft(DRAFT, db)
    assert [v.status for v in verdicts] == ["confirmed"]  # the repeat is dropped
    assert missed == ["45%"]


def test_a_claim_the_model_altered_is_not_confirmed(db, monkeypatch):
    draft = DRAFT.replace("2026", "2025")
    reply(monkeypatch, json.dumps([CLAIM]))
    verdicts, _, _ = extract.check_draft(draft, db)
    assert verdicts[0].status != "confirmed"


@pytest.mark.parametrize("bad", ["", "I could not find any.", '{"error": 1}'])
def test_unusable_reply_is_an_error_not_a_clean_result(db, monkeypatch, bad):
    reply(monkeypatch, bad)
    with pytest.raises(ValueError):
        extract.check_draft(DRAFT, db)


def test_junk_items_are_skipped():
    assert extract.from_json([None, 3, {"amount": ""}, {"amount": "$1", "year": "x"}])[0].year == 0


def test_long_draft_is_refused_before_any_spend(db, monkeypatch):
    monkeypatch.setattr(llm, "chat", lambda *a, **k: pytest.fail("called the model"))
    with pytest.raises(ValueError):
        extract.claims("x" * (extract.MAX_CHARS + 1), db, Usage())


def test_parse_json_finds_the_json():
    assert parse_json('Here it is:\n```json\n[{"a": 1}]\n```') == [{"a": 1}]
    assert parse_json('{"quote": "line one\nline two"}') == {"quote": "line one\nline two"}
    assert parse_json('{"value": 1, "quote": "x", "}') == {"value": 1, "quote": "x"}


def test_spend_cap_stops_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(llm, "DATA", tmp_path)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test")
    monkeypatch.setenv("FILINGS_MAX_USD", "0.01")
    monkeypatch.setattr(llm.requests, "post", lambda *a, **k: pytest.fail("called the model"))
    llm._record(0.01)
    with pytest.raises(llm.OverBudget):
        llm.chat([], Usage())


@pytest.fixture
def site(db, monkeypatch):
    class Shared:  # the handler closes its connection; the test database must outlive it
        execute = staticmethod(lambda *a: db.execute(*a))
        close = staticmethod(lambda: None)

    monkeypatch.setattr(index, "connect", lambda: Shared)
    server = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    server.handle_error = lambda *a: None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def call(url, body=None, **headers):
    req = urllib.request.Request(url, body and json.dumps(body).encode(), {k.replace("_", "-"): v for k, v in headers.items()})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_other_websites_cannot_use_the_server(site):
    assert call(site + "/api/info", Host="evil.com")[0] == 403
    assert call(site + "/api/check", {"draft": "x"}, Content_Type="text/plain")[0] == 403
    assert call(site + "/../pyproject.toml")[0] == 404


def test_example_works_without_a_key(site, monkeypatch):
    monkeypatch.setattr(llm, "chat", lambda *a, **k: pytest.fail("called the model"))
    example = json.loads((web.STATIC / "example.json").read_text())["draft"]
    status, body = call(site + "/api/check", {"draft": example}, Content_Type="application/json")
    got = [v["status"] for v in json.loads(body)["verdicts"]]
    assert status == 200
    assert got == ["confirmed", "confirmed", "wrong", "wrong", "wrong", "confirmed", "confirmed", "wrong"]


def test_long_drafts_are_read_in_parts():
    draft = "\n\n".join(f"Paragraph {i}. " + "x" * 900 for i in range(6))
    parts = extract.paragraphs(draft)
    assert len(parts) == 3 and "\n\n".join(parts) == draft


def test_sentences_are_split_where_they_end():
    assert extract.sentences("Walmart U.S. sales rose. EPS was $2.41 in fiscal 2025.\nFY2024 was weaker.") == [
        "Walmart U.S. sales rose.", "EPS was $2.41 in fiscal 2025.", "FY2024 was weaker."]


def test_a_sentence_number_out_of_range_is_not_trusted():
    assert extract.from_json([{"s": 9, "amount": "$1"}], ["Only one."])[0].sentence == ""


def test_hedge_words_are_left_in_the_sentence():
    c = extract.from_json([{"s": 1, "amount": "about $10.80 per share"}], ["EPS was about $10.80 per share."])[0]
    assert c.amount == "$10.80"
