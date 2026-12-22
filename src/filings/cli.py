from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser(prog="filings", description="Search SEC 10-Ks and check numbers against them.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="download filings and build the index")
    b.add_argument("--tickers", nargs="+", type=str.upper)
    b.add_argument("--years", type=int, default=3)
    b.add_argument("--no-vectors", action="store_true", help="skip embeddings: much faster, and the checker does not need them")
    a = sub.add_parser("ask", help="answer a question")
    a.add_argument("question")
    a.add_argument("--method", default="facts")
    c = sub.add_parser("check", help="check the numbers in a draft")
    c.add_argument("file", help="a text file, or - to read from the terminal")
    w = sub.add_parser("web", help="open the checker as a web page")
    w.add_argument("--port", type=int, default=4100)
    sub.add_parser("app", help="open the checker in your browser on a free port")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    from . import index, llm

    if args.cmd == "build":
        return index.build(args.tickers or index.TICKERS, args.years, vectors=not args.no_vectors)
    if args.cmd in ("web", "app"):
        from .web import serve

        return serve(args.port, open_browser=False) if args.cmd == "web" else serve(0, open_browser=True)
    db = index.connect()
    try:
        if args.cmd == "ask":
            from .answer import answer

            r = answer(db, args.question, args.method)
            print(r.reply.get("answer"))
            for i in r.passages[:3]:
                f = db.execute("select f.url, c.section from chunks c join filings f on f.id=c.filing where c.id=?", (i,)).fetchone()
                print(f"  {f['section']}: {f['url']}")
            print(f"  ${r.usage.cost:.5f}, {r.seconds:.1f}s")
        else:
            from .extract import check_draft

            draft = sys.stdin.read() if args.file == "-" else Path(args.file).read_text()
            verdicts, missed, usage = check_draft(draft, db)
            for v in verdicts:
                print(f"{v.status.upper():12} {v.claim.amount:18} {v.reason}\n{'':31} {v.source}")
            if missed:
                print(f"\nNot checked: {', '.join(missed)}")
            print(f"\n${usage.cost:.5f}")
            if any(v.status in ("wrong", "outdated") for v in verdicts):
                sys.exit(1)  # lets a script or a pipeline stop a bad draft
    except (llm.NoKey, llm.OverBudget, ValueError, OSError) as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
