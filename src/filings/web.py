"""The checker as a local web page. Standard library only, and only reachable from this machine."""
from __future__ import annotations

import itertools
import json
import logging
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import index, llm
from .extract import check_draft, from_json, verify

STATIC = Path(__file__).parent / "static"
FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/app.css": ("app.css", "text/css"),
         "/app.js": ("app.js", "text/javascript"), "/icon.svg": ("icon.svg", "image/svg+xml")}
MAX_BODY = 200_000
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
# Reading models that were measured on the same 262 hand-checked figures (see README)
READERS = [
    {"id": "anthropic/claude-haiku-5.5", "name": "Claude Haiku 5.5", "caught": 78},
    {"id": "mistralai/mistral-nemo", "name": "Mistral Nemo", "caught": 46},
    {"id": "qwen/qwen3.7-flash", "name": "Qwen 3.7 Flash", "caught": 43},
    {"id": "amazon/nova-micro-v1", "name": "Amazon Nova Micro", "caught": 28},
]
log = logging.getLogger("filings")
jobs: dict[str, dict] = {}
_ids = itertools.count(1)
_jobs_lock = threading.Lock()


def run_check(draft: str, on_event=lambda e: None) -> dict:
    db = index.connect()
    try:
        sample = json.loads((STATIC / "example.json").read_text())
        if draft == sample["draft"]:
            # The example's claims were read by the model once and saved, so it works offline.
            # The verdicts are still worked out live.
            found = from_json(sample["claims"])
            on_event({"kind": "start", "parts": 1, "chars": len(draft), "model": "saved reading"})
            on_event({"kind": "read", "part": 1, "found": len(found)})
            on_event({"kind": "listed", "found": len(found), "cost": 0.0})
            (verdicts, missed), cost = verify(found, draft, db, on_event), 0.0
        else:
            verdicts, missed, usage = check_draft(draft, db, on_event)
            cost = usage.cost
        return {"verdicts": [v.as_dict() for v in verdicts], "missed": missed, "cost": cost}
    finally:
        db.close()


def start_job(draft: str) -> str:
    job = {"state": "running", "events": [], "started": time.time()}
    with _jobs_lock:
        jid = str(next(_ids))
        jobs[jid] = job
        for old in list(jobs)[:-20]:  # keep the last 20 checks in memory, no more
            del jobs[old]

    def work():
        def add(e):
            job["events"].append({**e, "t": round(time.time() - job["started"], 3)})

        try:
            job["result"] = run_check(draft, add)
            job["state"] = "done"
        except (llm.NoKey, llm.OverBudget, ValueError) as e:
            job["error"], job["state"] = str(e), "error"
        except Exception:
            log.exception("check failed")
            job["error"], job["state"] = "The model could not be reached. Try again in a moment.", "error"

    threading.Thread(target=work, daemon=True).start()
    return jid


def info() -> dict:
    db = index.connect()
    try:
        rows = db.execute(
            "select ticker, company, min(fiscal_year) a, max(fiscal_year) b, count(*) n from filings group by ticker order by company"
        ).fetchall()
        facts = db.execute("select count(*) from facts").fetchone()[0]
    finally:
        db.close()
    return {"companies": [dict(r) for r in rows], "facts": facts,
            "example": json.loads((STATIC / "example.json").read_text())["draft"], **settings_view()}


def settings_view() -> dict:
    return {"has_key": llm.has_key(), "model": llm.model(), "readers": READERS,
            "max_usd": llm.max_usd(), "spent": round(llm.spent(), 4)}


def parse_settings(body: dict) -> dict:
    """Only known models and a sensible cap are saved."""
    model, cap = body.get("model"), body.get("max_usd")
    if model not in {r["id"] for r in READERS}:
        raise ValueError("Pick one of the listed models.")
    if isinstance(cap, bool) or not isinstance(cap, (int, float)) or not 0.1 <= cap <= 100:
        raise ValueError("The spending cap must be between $0.10 and $100.")
    return {"FILINGS_MODEL": model, "FILINGS_MAX_USD": str(round(float(cap), 2))}


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data: dict) -> None:
        self._send(status, json.dumps(data).encode(), "application/json")

    def _allowed(self, path: str) -> bool:
        # The Host check stops DNS rebinding; the custom header stops other sites' forms and scripts
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        if host not in ("127.0.0.1", "localhost"):
            return False
        return not path.startswith("/api/") or self.headers.get("X-App") == "1"

    def do_GET(self) -> None:
        url = urlparse(self.path)
        if not self._allowed(url.path):
            return self._json(403, {"error": "Local use only."})
        if url.path in FILES:
            name, kind = FILES[url.path]
            return self._send(200, (STATIC / name).read_bytes(), kind)
        if url.path == "/api/info":
            return self._json(200, info())
        if url.path == "/api/job":
            q = parse_qs(url.query)
            job = jobs.get((q.get("id") or [""])[0])
            if not job:
                return self._json(404, {"error": "That check is no longer held. Run it again."})
            try:
                since = max(0, int((q.get("since") or ["0"])[0]))
            except ValueError:
                since = 0
            out = {"state": job["state"], "events": job["events"][since:], "spent": round(llm.spent(), 4)}
            if job["state"] == "done":
                out["result"] = job["result"]
            if job["state"] == "error":
                out["error"] = job["error"]
            return self._json(200, out)
        self._json(404, {"error": "Not found."})

    def do_POST(self) -> None:
        url = urlparse(self.path)
        if not self._allowed(url.path) or self.headers.get("Content-Type") != "application/json":
            return self._json(403, {"error": "Local use only."})
        if url.path not in ("/api/check", "/api/settings"):
            return self._json(404, {"error": "Not found."})
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_BODY:
                return self._json(413, {"error": "The draft is too long."})
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, TypeError):
            return self._json(400, {"error": "Could not read the request."})
        if url.path == "/api/settings":
            try:
                llm.save_settings(parse_settings(body))
            except ValueError as e:
                return self._json(400, {"error": str(e)})
            return self._json(200, settings_view())
        draft = body.get("draft")
        if not isinstance(draft, str) or not draft.strip():
            return self._json(400, {"error": "Paste a draft first."})
        self._json(202, {"job": start_job(draft)})

    def log_message(self, *args) -> None:
        pass


def serve(port: int, open_browser: bool = False) -> None:
    index.connect().close()  # fail early with a clear message if there is no index
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://localhost:{server.server_port}"
    print(f"Open {url}", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
