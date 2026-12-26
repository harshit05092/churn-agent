"""Reads an order sheet (CSV or Excel) into plain orders. Works with a Shopify order
export and with any sheet that has a customer, a date and an amount column."""

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime

#: what each column may be called, best first
CUSTOMER = ("customer id", "phone", "customer phone", "mobile", "contact", "billing phone", "shipping phone",
            "email", "customer email")
NAME = ("customer name", "billing name", "shipping name", "customer", "name")
DATE = ("created at", "order date", "date", "ordered at")
AMOUNT = ("total", "amount", "order total", "order amount", "total amount")
ORDER_ID = ("order id", "order number", "order no", "order")
CONTACT = ("phone", "customer phone", "mobile", "contact", "billing phone", "shipping phone", "email", "customer email")
DAY_FIRST = ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y")


@dataclass(frozen=True)
class Order:
    customer: str  # the key orders are grouped by
    name: str
    contact: str
    day: date
    amount: float


class BadSheet(ValueError):
    """The sheet cannot be used; the message is for the Operator."""


def _day(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        pass
    for style in DAY_FIRST:
        for part in (text, text.split(" ")[0]):  # with or without a time after it
            try:
                return datetime.strptime(part, style).date()
            except ValueError:
                continue
    return None


def _amount(value: object) -> float | None:
    text = re.sub(r"^(rs\.?|inr|₹)", "", str(value if value is not None else "").strip().lower()).replace(",", "").strip()
    try:
        number = float(text)
    except ValueError:
        return None
    return number if 0 <= number < 1e12 else None


def _key(value: str) -> str:
    """One customer written two ways is one customer: +91 98765 43210 is 9876543210."""
    if "@" in value:
        return value.lower()
    digits = re.sub(r"\D", "", value)
    if not re.search(r"[A-Za-z]", value):
        if (len(digits) == 12 and digits.startswith("91")) or (len(digits) == 11 and digits.startswith("0")):
            return digits[-10:]
        return digits or value
    return value.lower()


def _rows(filename: str, data: bytes) -> list[list[object]]:
    if filename.lower().endswith((".xlsx", ".xlsm")):
        import openpyxl  # only Excel needs it

        try:
            book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            return [list(row) for row in book.worksheets[0].iter_rows(values_only=True)]
        except Exception as error:  # openpyxl raises many kinds for a broken file
            raise BadSheet("This Excel file could not be opened.") from error
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    return [list(row) for row in csv.reader(io.StringIO(text))]


def read_orders(filename: str, data: bytes) -> tuple[list[Order], list[str]]:
    """The orders, and notes on what was left out."""
    rows = [r for r in _rows(filename, data) if any(str(c if c is not None else "").strip() for c in r)]
    if len(rows) < 2:
        raise BadSheet("The sheet has no orders in it.")
    head = [re.sub(r"[\s_]+", " ", str(c or "")).strip().lower() for c in rows[0]]
    shopify = "lineitem name" in head  # there, "Name" is the order number, not the customer

    def columns(names: tuple[str, ...]) -> list[int]:
        return [head.index(n) for n in names if n in head and not (shopify and n == "name")]

    who, names, when, amounts = columns(CUSTOMER), columns(NAME), columns(DATE), columns(AMOUNT)
    contacts = columns(CONTACT)
    ids = [head.index("name")] if shopify and "name" in head else columns(ORDER_ID)
    cancelled = columns(("cancelled at",))
    status = columns(("status", "order status"))
    missing = [label for label, found in (("a customer phone, email or id", who), ("an order date", when), ("an order amount", amounts)) if not found]
    if missing:
        raise BadSheet(f"The sheet needs a column for {', '.join(missing)}. It has: {', '.join(h for h in head if h)}.")

    def first(row: list[object], places: list[int]) -> str:
        for i in places:
            value = row[i] if i < len(row) else None
            if isinstance(value, float) and value.is_integer():
                value = int(value)  # Excel keeps a phone number as 9876543210.0
            text = str(value if value is not None else "").strip().lstrip("'")
            if text:
                return text
        return ""

    def cell(row: list[object], places: list[int]) -> object:
        return row[places[0]] if places and places[0] < len(row) else None

    orders: list[Order] = []
    seen: set[str] = set()
    left_out = {"with no customer": 0, "with no readable date": 0, "with no readable amount": 0, "cancelled": 0}
    for row in rows[1:]:
        order_id = first(row, ids)
        if order_id and order_id in seen:
            continue  # a second item of the same order
        if order_id:
            seen.add(order_id)
        if first(row, cancelled) or first(row, status).lower() in ("cancelled", "canceled"):
            left_out["cancelled"] += 1
            continue
        customer, day, amount = first(row, who), _day(cell(row, when)), _amount(cell(row, amounts))
        if not customer:
            left_out["with no customer"] += 1
        elif day is None:
            left_out["with no readable date"] += 1
        elif amount is None:
            left_out["with no readable amount"] += 1
        else:
            orders.append(Order(_key(customer), first(row, names), first(row, contacts), day, amount))
    if not orders:
        raise BadSheet("No order in the sheet could be read. Dates should look like 2026-12-26 or 26/12/2026.")
    return orders, [f"{count} orders {why} were left out" for why, count in left_out.items() if count]
