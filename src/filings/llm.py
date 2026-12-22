"""OpenRouter client with a spend cap. Every call's real cost is read from the response."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import requests

from .sec import DATA

URL = "https://openrouter.ai/api/v1/chat/completions"
_lock = threading.Lock()


class OverBudget(RuntimeError):
    pass


class NoKey(RuntimeError):
    pass


SETTINGS = ("FILINGS_MODEL", "FILINGS_MAX_USD")  # what the page may change; never the key


def settings() -> dict:
    path = DATA / "settings.json"
    return json.loads(path.read_text()) if path.exists() else {}


def save_settings(new: dict) -> None:
    with _lock:
        DATA.mkdir(parents=True, exist_ok=True)
        tmp = DATA / "settings.tmp"
        tmp.write_text(json.dumps({**settings(), **{k: v for k, v in new.items() if k in SETTINGS}}))
        tmp.replace(DATA / "settings.json")


def _env(name: str, default: str = "") -> str:
    """The environment wins, then what was saved on the page, then .env."""
    if name in os.environ:
        return os.environ[name]
    if name in SETTINGS and settings().get(name):
        return str(settings()[name])
    path = Path(".env")
    if path.exists():
        for line in path.read_text().splitlines():
            k, _, v = line.partition("=")
            if k.strip() == name and v.strip():
                return v.strip().strip("\"'")
    return default


def model() -> str:
    return _env("FILINGS_MODEL", "anthropic/claude-haiku-5.5")


def max_usd() -> float:
    return float(_env("FILINGS_MAX_USD", "4"))


def has_key() -> bool:
    return bool(_env("OPENROUTER_API_KEY"))


@dataclass
class Usage:
    cost: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    calls: int = 0


def spent() -> float:
    path = DATA / "spend.json"
    return json.loads(path.read_text())["usd"] if path.exists() else 0.0


def _record(usd: float) -> None:
    with _lock:
        path = DATA / "spend.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        total = spent() + usd
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"usd": total}))
        tmp.replace(path)


def chat(messages: list[dict], usage: Usage, max_tokens: int = 1500, **extra) -> dict:
    """One model call. Returns the assistant message and adds its cost to `usage`."""
    key = _env("OPENROUTER_API_KEY")
    if not key:
        raise NoKey("Add OPENROUTER_API_KEY to .env first.")
    cap = max_usd()
    if spent() >= cap:
        raise OverBudget(f"Spend cap reached (${cap:.2f}). Raise FILINGS_MAX_USD to go on.")
    body = {"model": model(), "messages": messages, "max_tokens": max_tokens, "temperature": 0,
            "usage": {"include": True}, **extra}
    for attempt in range(5):
        try:
            r = requests.post(URL, json=body, headers={"Authorization": f"Bearer {key}"}, timeout=120)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == 4:
                raise
            time.sleep(2**attempt)
            continue
        if r.status_code in (429, 500, 502, 503, 504) and attempt < 4:
            time.sleep(2**attempt)
            continue
        if not r.ok:
            raise RuntimeError(f"model call failed ({r.status_code}): {r.text[:300]}")
        data = r.json()
        if "choices" not in data:  # OpenRouter can return an upstream error with status 200
            if attempt < 4:
                time.sleep(2**attempt)
                continue
            raise RuntimeError(f"model call failed: {json.dumps(data)[:300]}")
        u = data.get("usage", {})
        usage.cost += u.get("cost") or 0.0
        usage.tokens_in += u.get("prompt_tokens", 0)
        usage.tokens_out += u.get("completion_tokens", 0)
        usage.calls += 1
        _record(u.get("cost") or 0.0)
        return data["choices"][0]["message"]
    raise RuntimeError("model call failed after retries")


def parse_json(text: str):
    """First JSON value in a reply, with or without a code fence or chatter around it."""
    dec = json.JSONDecoder(strict=False)  # models put raw line breaks inside quoted passages
    # Haiku sometimes ends a reply after tool calls with a stray `, "}`
    text = re.sub(r',\s*"\s*}\s*$', "}", (text or "").strip())
    for i, ch in enumerate(text or ""):
        if ch in "{[":
            try:
                return dec.raw_decode(text[i:])[0]
            except json.JSONDecodeError:
                continue
    raise ValueError("no JSON in the model's reply")
