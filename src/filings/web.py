"""The checker as a local web page. Standard library only, and only reachable from this machine."""
from __future__ import annotations

import json
import logging
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import index, llm
from .check import check
from .extract import check_draft, from_json, numbers_missed

STATIC = Path(__file__).parent / "static"
MAX_BODY = 200_000
log = logging.getLogger("filings")


def run_check(draft: str) -> dict:
    db = index.connect()
    try:
        sample = json.loads((STATIC / "example.json").read_text())
        if draft == sample["draft"]:
            # The example's claims were read by the model once and saved, so it works offline.
            # The verdicts are still worked out live.
            found = from_json(sample["claims"])
            verdicts, missed, cost = [check(c, db, draft) for c in found], numbers_missed(draft, found), 0.0
        else:
            verdicts, missed, usage = check_draft(draft, db)
            cost = usage.cost
        return {"verdicts": [v.as_dict() for v in verdicts], "missed": missed, "cost": cost}
    finally:
        db.close()


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data: dict) -> None:
        self._send(status, json.dumps(data).encode(), "application/json")

    def _local(self) -> bool:
        # Stops other websites reaching this server through the user's browser
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return host in ("127.0.0.1", "localhost")

    def do_GET(self) -> None:
        if not self._local():
            return self._json(403, {"error": "Local use only."})
        if self.path == "/":
            return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/api/info":
            db = index.connect()
            rows = db.execute(
                "select ticker, company, min(fiscal_year) a, max(fiscal_year) b from filings group by ticker order by company"
            ).fetchall()
            db.close()
            example = json.loads((STATIC / "example.json").read_text())["draft"]
            return self._json(200, {"companies": [dict(r) for r in rows], "example": example, "has_key": llm.has_key()})
        self._json(404, {"error": "Not found."})

    def do_POST(self) -> None:
        # A JSON content type forces a browser preflight, so other sites cannot post here and spend money
        if not self._local() or self.headers.get("Content-Type") != "application/json":
            return self._json(403, {"error": "Local use only."})
        if self.path != "/api/check":
            return self._json(404, {"error": "Not found."})
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_BODY:
                return self._json(413, {"error": "The draft is too long."})
            draft = json.loads(self.rfile.read(size))["draft"]
            if not isinstance(draft, str) or not draft.strip():
                return self._json(400, {"error": "Paste a draft first."})
        except (ValueError, KeyError, TypeError):
            return self._json(400, {"error": "Could not read the request."})
        try:
            self._json(200, run_check(draft))
        except (llm.NoKey, llm.OverBudget, ValueError) as e:
            self._json(400, {"error": str(e)})
        except Exception:
            log.exception("check failed")
            self._json(502, {"error": "The model could not be reached. Try again in a moment."})

    def log_message(self, *args) -> None:
        pass


def serve(port: int) -> None:
    index.connect().close()  # fail early with a clear message if there is no index
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Open http://localhost:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
