"""Everything that is kept, in one SQLite file: the orders, the company information, the
chat, every approved automation and every run. An approved version is never changed; the
newest one is live."""

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from orders import Order
from scoring import Automation, Scored

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (customer TEXT, name TEXT, contact TEXT, day TEXT, amount REAL);
CREATE TABLE IF NOT EXISTS facts (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chat (id INTEGER PRIMARY KEY AUTOINCREMENT, message TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS drafts (id INTEGER PRIMARY KEY AUTOINCREMENT, automation TEXT NOT NULL,
    why TEXT NOT NULL, concerns TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'waiting');
CREATE TABLE IF NOT EXISTS versions (version INTEGER PRIMARY KEY AUTOINCREMENT, automation TEXT NOT NULL,
    why TEXT NOT NULL, approved_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY AUTOINCREMENT, slot TEXT UNIQUE, version INTEGER NOT NULL,
    started_at TEXT NOT NULL, cause TEXT NOT NULL, state TEXT NOT NULL, high INTEGER, medium INTEGER, low INTEGER,
    left_out INTEGER, note TEXT NOT NULL DEFAULT '', customers TEXT NOT NULL DEFAULT '[]');
"""


def data_dir() -> Path:
    path = Path(os.environ.get("CHURN_DATA_DIR") or Path(__file__).parent / "data")
    path.mkdir(parents=True, exist_ok=True)
    return path


def now() -> datetime:
    """The Business's clock, without the zone: all stored times are in it."""
    return datetime.now(ZoneInfo(os.environ.get("CHURN_TIMEZONE") or "Asia/Kolkata")).replace(tzinfo=None, microsecond=0)


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    """One transaction: saved at the end, undone on an error."""
    connection = sqlite3.connect(data_dir() / "churn.db", timeout=30)
    connection.row_factory = sqlite3.Row
    try:
        connection.executescript(SCHEMA)
        with connection:
            yield connection
    finally:
        connection.close()


# --- orders


def save_orders(orders: list[Order]) -> None:
    """The new sheet takes the place of the old one."""
    with db() as c:
        c.execute("DELETE FROM orders")
        c.executemany("INSERT INTO orders VALUES (?,?,?,?,?)",
                      [(o.customer, o.name, o.contact, o.day.isoformat(), o.amount) for o in orders])


def load_orders() -> list[Order]:
    with db() as c:
        return [Order(r["customer"], r["name"], r["contact"], date.fromisoformat(r["day"]), r["amount"])
                for r in c.execute("SELECT * FROM orders")]


# --- company information


def facts() -> dict[str, str]:
    with db() as c:
        return {r["key"]: r["value"] for r in c.execute("SELECT * FROM facts ORDER BY key")}


def save_facts(new: dict[str, str]) -> None:
    with db() as c:
        c.executemany("INSERT INTO facts VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", list(new.items()))


# --- chat


def add_chat(message: dict[str, Any]) -> None:
    with db() as c:
        c.execute("INSERT INTO chat (message) VALUES (?)", (json.dumps(message, ensure_ascii=False),))


def chat() -> list[dict[str, Any]]:
    with db() as c:
        return [json.loads(r["message"]) for r in c.execute("SELECT message FROM chat ORDER BY id")]


# --- drafts and versions


def save_draft(automation: Automation, why: list[str], concerns: list[str]) -> int:
    """The only draft waiting: an older one can no longer be approved."""
    with db() as c:
        c.execute("UPDATE drafts SET state = 'replaced' WHERE state = 'waiting'")
        row = c.execute("INSERT INTO drafts (automation, why, concerns) VALUES (?,?,?)",
                        (json.dumps(automation.as_dict()), json.dumps(why), json.dumps(concerns)))
        return int(row.lastrowid or 0)


def _opened(row: sqlite3.Row) -> dict[str, Any]:
    out = dict(row)
    out["automation"] = Automation.make(json.loads(out["automation"]))
    for key in ("why", "concerns"):
        if key in out:
            out[key] = json.loads(out[key])
    return out


def waiting_draft() -> dict[str, Any] | None:
    with db() as c:
        row = c.execute("SELECT * FROM drafts WHERE state = 'waiting'").fetchone()
        return _opened(row) if row else None


def approve(draft_id: int) -> int | None:
    """Makes the draft the live version. None when it is no longer the one waiting."""
    with db() as c:
        done = c.execute("UPDATE drafts SET state = 'approved' WHERE id = ? AND state = 'waiting'", (draft_id,))
        if not done.rowcount:
            return None
        row = c.execute("INSERT INTO versions (automation, why, approved_at) SELECT automation, why, ? FROM drafts WHERE id = ?",
                        (now().isoformat(" "), draft_id))
        return int(row.lastrowid or 0)


def versions() -> list[dict[str, Any]]:
    with db() as c:
        return [_opened(r) for r in c.execute("SELECT * FROM versions ORDER BY version DESC")]


def live() -> dict[str, Any] | None:
    with db() as c:
        row = c.execute("SELECT * FROM versions ORDER BY version DESC LIMIT 1").fetchone()
        return _opened(row) if row else None


# --- runs


def start_run(version: int, cause: str, slot: str | None) -> int | None:
    """None when another process already took this scheduled time."""
    try:
        with db() as c:
            row = c.execute("INSERT INTO runs (slot, version, started_at, cause, state) VALUES (?,?,?,?,'running')",
                            (slot, version, now().isoformat(" "), cause))
            return int(row.lastrowid or 0)
    except sqlite3.IntegrityError:
        return None


def finish_run(run_id: int, rows: list[Scored], found: dict[str, int], left_out: int, note: str) -> None:
    customers = json.dumps([asdict(r) | {"last_order": r.last_order.isoformat()} for r in rows], ensure_ascii=False)
    with db() as c:
        c.execute("UPDATE runs SET state='done', high=?, medium=?, low=?, left_out=?, note=?, customers=? WHERE id=?",
                  (found["High"], found["Medium"], found["Low"], left_out, note, customers, run_id))


def fail_run(run_id: int, note: str) -> None:
    with db() as c:
        c.execute("UPDATE runs SET state='failed', note=? WHERE id=?", (note, run_id))


def runs(limit: int = 50) -> list[dict[str, Any]]:
    """Newest first, without the customers."""
    with db() as c:
        return [dict(r) for r in c.execute(
            "SELECT id, slot, version, started_at, cause, state, high, medium, low, left_out, note FROM runs ORDER BY id DESC LIMIT ?", (limit,))]


def latest_sheet() -> dict[str, Any] | None:
    with db() as c:
        row = c.execute("SELECT * FROM runs WHERE state = 'done' ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) | {"customers": json.loads(row["customers"])} if row else None
