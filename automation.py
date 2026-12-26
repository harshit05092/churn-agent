"""Runs the live automation: read the orders, score every customer, keep the sheet.

    python automation.py           # stay on and run at each scheduled time
    python automation.py --once    # run only if a scheduled time has passed (for cron)

The web page also does this while it is up, so the first form is only needed without it.
Two of these at once are safe: a scheduled time is run by whichever takes it first.
"""

import io
import logging
import os
import sys
import threading
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import store
from orders import read_orders
from scoring import WEEKDAYS, Automation, counts, score_all

STALE_DAYS = 7
MAX_SHEET = 100 * 1024 * 1024
log = logging.getLogger("churn")


def last_slot(a: Automation, now: datetime) -> datetime | None:
    """The newest scheduled time that has passed."""
    if a.frequency == "off":
        return None
    at = now.replace(hour=a.hour, minute=0, second=0, microsecond=0)
    for back in range(32):
        slot = at - timedelta(days=back)
        right_day = (
            a.frequency == "daily"
            or (a.frequency == "weekly" and WEEKDAYS[slot.weekday()] == a.weekday)
            or (a.frequency == "monthly" and slot.day == a.month_day)
        )
        if right_day and slot <= now:
            return slot
    return None


def refresh_orders() -> None:
    """With ORDERS_SOURCE set (a file path or a CSV link), read the orders again from it."""
    source = os.environ.get("ORDERS_SOURCE")
    if not source:
        return
    if source.startswith(("http://", "https://")):
        with urllib.request.urlopen(source, timeout=60) as response:
            data, name = response.read(MAX_SHEET + 1), "orders.csv"
        if len(data) > MAX_SHEET:
            raise RuntimeError("the order sheet is bigger than 100 MB")
        if data.startswith(b"PK"):
            name = "orders.xlsx"
    else:
        data, name = Path(source).read_bytes(), source
    store.save_orders(read_orders(name, data)[0])


def stale_note(newest: Any, today: Any) -> str:
    """Old orders make everyone look late, so the sheet has to say so."""
    age = (today - newest).days
    if age <= STALE_DAYS:
        return ""
    return f"The newest order is {age} days old. If there are newer orders, add them: until then customers look later than they are."


def run(cause: str, slot: datetime | None = None) -> int | None:
    """One run of the live version. Its id, or None when there is nothing to run."""
    live = store.live()
    if not live:
        return None
    run_id = store.start_run(live["version"], cause, slot.isoformat(" ") if slot else None)
    if run_id is None:
        return None
    try:
        refresh_orders()
        orders, today = store.load_orders(), store.now().date()
        orders = [o for o in orders if o.day <= today]
        if not orders:
            raise RuntimeError("there are no orders yet")
        rows, left_out = score_all(orders, live["automation"], today)
        store.finish_run(run_id, rows, counts(rows), left_out, stale_note(max(o.day for o in orders), today))
    except Exception as error:  # kept with the run, so the Operator sees it
        log.exception("run %s failed", run_id)
        # the type only for a link: its error text can hold the private address
        store.fail_run(run_id, str(error) if isinstance(error, (RuntimeError, ValueError)) else f"The orders could not be read ({type(error).__name__}).")
    return run_id


def run_if_due() -> int | None:
    live = store.live()
    slot = last_slot(live["automation"], store.now()) if live else None
    # a time before the approval is not owed: approving already made a sheet
    if not live or slot is None or slot <= datetime.fromisoformat(live["approved_at"]):
        return None
    if any(r["slot"] == slot.isoformat(" ") for r in store.runs()):
        return None
    return run("schedule", slot)


def keep_running() -> None:
    while True:
        try:
            run_if_due()
        except Exception:  # one bad minute must not end the schedule
            log.exception("the schedule check failed")
        time.sleep(30)


def start_in_background() -> threading.Thread:
    thread = threading.Thread(target=keep_running, name="churn-schedule", daemon=True)
    thread.start()
    return thread


def as_excel(sheet: dict[str, Any]) -> bytes:
    import openpyxl
    from openpyxl.styles import Font

    book = openpyxl.Workbook()
    page = book.active
    page.title = "Customers"
    heads = {"risk": "Risk", "name": "Name", "contact": "Contact", "orders": "Orders", "total_spent": "Total spent",
             "last_order": "Last order", "days_since": "Days since last order", "usual_days": "Usual days between orders",
             "basis": "Usual days from", "score": "Score"}

    def add(target: Any, values: list[Any], bold: bool = False) -> None:
        target.append(values)
        for cell in target[target.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"  # a name that starts with "=" stays text, never a formula
            if bold:
                cell.font = Font(bold=True)

    add(page, list(heads.values()), bold=True)
    for row in sheet["customers"]:
        add(page, [row[key] for key in heads])
    page.freeze_panes, page.auto_filter.ref = "A2", page.dimensions
    for column in page.columns:
        page.column_dimensions[column[0].column_letter].width = 18
    about = book.create_sheet("About")
    total = sheet["high"] + sheet["medium"] + sheet["low"]
    for line in (["Made at", sheet["started_at"]], ["Automation version", sheet["version"]],
                 ["Churn rate (High ÷ scored customers)", f"{100 * sheet['high'] / total:.1f}%" if total else "none"],
                 ["High", sheet["high"]], ["Medium", sheet["medium"]], ["Low", sheet["low"]],
                 ["Left out", sheet["left_out"]], ["Note", sheet["note"]]):
        add(about, line)
    about.column_dimensions["A"].width = 40
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    if "--once" in sys.argv:
        done = run_if_due()
        print(f"Run {done} finished." if done else "Nothing is due.")
    else:
        keep_running()
