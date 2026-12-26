"""The demo order database, demo_orders.db. Everything in it is made up.

    python make_data.py      # makes the file again
"""

import csv
import io
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from orders import Order, read_orders

DB = Path(__file__).parent / "demo_orders.db"

NAMES = ("Asha", "Ravi", "Meera", "Imran", "Kavya", "Joseph", "Neha", "Arjun", "Farah", "Dev")


def sample(today: date, customers: int = 300) -> str:
    rnd = random.Random(7)
    out = io.StringIO()
    sheet = csv.writer(out)
    sheet.writerow(["Order ID", "Customer name", "Phone", "Order date", "Amount"])
    number = 1000
    for i in range(customers):
        kind = rnd.choices(["regular", "stopped", "once"], [45, 20, 35])[0]
        gap = rnd.uniform(20, 60)
        day = today - timedelta(days=rnd.randint(10, 400))
        stop = today - timedelta(days=rnd.randint(60, 250)) if kind == "stopped" else today
        while True:
            number += 1
            sheet.writerow([number, f"{NAMES[i % len(NAMES)]} {i + 1}", f"+91 90000 {i:05d}", day, rnd.randint(300, 3000)])
            day += timedelta(days=max(5, round(rnd.gauss(gap, gap / 5))))
            if kind == "once" or day > stop:
                break
    return out.getvalue()


def make(today: date) -> None:
    DB.unlink(missing_ok=True)
    db = sqlite3.connect(DB)
    with db:
        db.execute("CREATE TABLE orders (order_id INTEGER PRIMARY KEY, customer_name TEXT, phone TEXT, order_date TEXT, amount INTEGER)")
        db.executemany("INSERT INTO orders VALUES (?,?,?,?,?)", list(csv.reader(io.StringIO(sample(today))))[1:])
    db.close()


def demo_orders(today: date) -> list[Order]:
    """The orders in the file, moved so the newest is today's: with fixed dates every
    customer would look lost a few months from now."""
    db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    try:
        rows = db.execute("SELECT order_id, customer_name, phone, order_date, amount FROM orders").fetchall()
    finally:
        db.close()
    out = io.StringIO()
    csv.writer(out).writerows([("Order ID", "Customer name", "Phone", "Order date", "Amount"), *rows])
    orders, _ = read_orders("demo.csv", out.getvalue().encode())
    move = today - max(o.day for o in orders)
    return [Order(o.customer, o.name, o.contact, o.day + move, o.amount) for o in orders]


if __name__ == "__main__":
    make(date.today())
    print(f"Made {DB.name}: {len(demo_orders(date.today()))} orders.")
