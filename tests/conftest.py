import csv
import sqlite3
from pathlib import Path

import pytest

from filings.index import SCHEMA

HERE = Path(__file__).parent


@pytest.fixture(scope="session")
def db():
    """Real tagged figures from 12 Microsoft, NVIDIA, Alphabet and Intel 10-Ks."""
    con = sqlite3.connect(":memory:", check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    for name, n in (("filings", 9), ("facts", 10)):
        with open(HERE / f"{name}.csv") as fh:
            con.executemany(f"insert into {name} values({','.join('?' * n)})", csv.reader(fh))
    return con
