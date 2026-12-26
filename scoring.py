"""The churn maths. Plain code, no model: the same automation on the same orders on the
same day always gives the same list.

    score = days since the last order ÷ usual days between orders
"""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, fields
from datetime import date, timedelta
from statistics import median
from typing import Any

from orders import Order

USUAL_DAYS = ("own_gap", "product_life")
FREQUENCIES = ("off", "daily", "weekly", "monthly")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
RISKS = ("High", "Medium", "Low")
MIN_GAP = 7       # two orders a day apart do not make someone late after three days
LOOK_BACK = 90    # days the old-data test goes back


class BadAutomation(ValueError):
    """The settings are not allowed; the message says what to fix."""


@dataclass(frozen=True)
class Automation:
    """The three choices, and when the sheet is made again."""

    usual_days: str            # own_gap, or product_life for everyone
    product_life_days: int     # also used for one-time buyers, who have no gap
    medium_from: float
    high_from: float
    leave_out_after_days: int | None  # last order older than this: not scored
    frequency: str
    weekday: str = "Monday"    # weekly only
    month_day: int = 1         # monthly only
    hour: int = 9

    @classmethod
    def make(cls, raw: dict[str, Any]) -> "Automation":
        """Checks every value. Raises BadAutomation with all the problems at once."""
        problems: list[str] = []
        known = {f.name for f in fields(cls)}
        if extra := sorted(set(raw) - known):
            problems.append(f"unknown settings: {', '.join(extra)}")

        def choice(name: str, allowed: tuple[str, ...], default: str | None = None) -> str:
            value = raw.get(name) or default
            if value not in allowed:
                problems.append(f"{name} must be one of {', '.join(allowed)}")
            return str(value)

        def number(name: str, low: float, high: float, whole: bool, default: float | None = None) -> float:
            value = raw.get(name)
            value = default if value is None else value
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high or (whole and value != int(value)):
                problems.append(f"{name} must be a {'whole ' if whole else ''}number from {low:g} to {high:g}")
                return low
            return int(value) if whole else float(value)

        made = cls(
            usual_days=choice("usual_days", USUAL_DAYS),
            product_life_days=int(number("product_life_days", 1, 1095, True)),
            medium_from=number("medium_from", 0.1, 20, False),
            high_from=number("high_from", 0.1, 20, False),
            leave_out_after_days=None if raw.get("leave_out_after_days") is None
            else int(number("leave_out_after_days", 30, 3650, True)),
            frequency=choice("frequency", FREQUENCIES),
            weekday=choice("weekday", WEEKDAYS, "Monday"),
            month_day=int(number("month_day", 1, 28, True, 1)),
            hour=int(number("hour", 0, 23, True, 9)),
        )
        if made.high_from <= made.medium_from:
            problems.append("high_from must be bigger than medium_from")
        if problems:
            raise BadAutomation("; ".join(problems))
        return made

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def in_words(self) -> list[str]:
        """Written by code, so what the Operator approves is what will run."""
        life = f"{self.product_life_days} days"
        usual = (
            f"Usual days between orders: the customer's own average gap. One-time buyers have none, so they get {life} (how long the product lasts)."
            if self.usual_days == "own_gap"
            else f"Usual days between orders: {life} for everyone (how long the product lasts)."
        )
        left_out = (
            f"Left out: customers whose last order was more than {self.leave_out_after_days} days ago."
            if self.leave_out_after_days else "Left out: nobody."
        )
        return [
            "Score = days since the last order ÷ usual days between orders.",
            usual,
            f"Low below {self.medium_from:g}, Medium from {self.medium_from:g}, High from {self.high_from:g}.",
            left_out,
            f"Runs: {self.when()}.",
        ]

    def when(self) -> str:
        at = f"at {self.hour:02d}:00"
        return {
            "off": "only when you ask (no schedule)",
            "daily": f"every day {at}",
            "weekly": f"every {self.weekday} {at}",
            "monthly": f"on day {self.month_day} of every month {at}",
        }[self.frequency]


@dataclass(frozen=True)
class Scored:
    name: str
    contact: str
    orders: int
    total_spent: float
    last_order: date
    days_since: int
    usual_days: float
    basis: str  # "own gap" or "product life"
    score: float
    risk: str


def _customers(orders: list[Order]) -> dict[str, list[Order]]:
    grouped: dict[str, list[Order]] = defaultdict(list)
    for order in orders:
        grouped[order.customer].append(order)
    for theirs in grouped.values():
        theirs.sort(key=lambda o: o.day)
    return grouped


def _gap(theirs: list[Order]) -> float | None:
    """Average days between order days; None when they ordered on one day only."""
    days = {o.day for o in theirs}
    return (max(days) - min(days)).days / (len(days) - 1) if len(days) > 1 else None


def score_all(orders: list[Order], a: Automation, today: date) -> tuple[list[Scored], int]:
    """Every customer, High first and then the biggest spenders; and how many were left out."""
    rows: list[Scored] = []
    left_out = 0
    for theirs in _customers([o for o in orders if o.day <= today]).values():
        last = theirs[-1]
        since = (today - last.day).days
        if a.leave_out_after_days is not None and since > a.leave_out_after_days:
            left_out += 1
            continue
        gap = _gap(theirs) if a.usual_days == "own_gap" else None
        usual = float(a.product_life_days) if gap is None else max(gap, MIN_GAP)
        score = since / usual
        rows.append(Scored(
            name=next((o.name for o in reversed(theirs) if o.name), ""),
            contact=next((o.contact for o in reversed(theirs) if o.contact), ""),
            orders=len(theirs),
            total_spent=round(sum(o.amount for o in theirs), 2),
            last_order=last.day,
            days_since=since,
            usual_days=round(usual, 1),
            basis="product life" if gap is None else "own gap",
            score=round(score, 2),
            risk="High" if score >= a.high_from else "Medium" if score >= a.medium_from else "Low",
        ))
    rows.sort(key=lambda r: (RISKS.index(r.risk), -r.total_spent, r.contact, r.name))
    return rows, left_out


def counts(rows: list[Scored]) -> dict[str, int]:
    found = Counter(r.risk for r in rows)
    return {risk: found[risk] for risk in RISKS}


def summarise(orders: list[Order], today: date) -> dict[str, Any]:
    """All the model ever sees of the orders."""
    orders = [o for o in orders if o.day <= today]
    if not orders:
        return {"customers": 0, "orders": 0}
    groups = _customers(orders)
    gaps = sorted(g for g in map(_gap, groups.values()) if g is not None)
    since = sorted((today - theirs[-1].day).days for theirs in groups.values())
    months = Counter(f"{o.day:%Y-%m}" for o in orders)

    def at(values: list[Any], share: float) -> int:
        return round(values[min(len(values) - 1, int(len(values) * share))])

    summary: dict[str, Any] = {
        "customers": len(groups),
        "orders": len(orders),
        "first_order": str(min(o.day for o in orders)),
        "newest_order": str(max(o.day for o in orders)),
        "bought_more_than_once": len(gaps),
        "bought_more_than_once_percent": round(100 * len(gaps) / len(groups)),
        "days_since_last_order": {"a quarter within": at(since, .25), "half within": at(since, .5), "90% within": at(since, .9)},
        "typical_order_amount": round(median(o.amount for o in orders)),
        "orders_per_month": dict(sorted(months.items())[-24:]),
    }
    if gaps:
        summary["usual_gap_days_of_repeat_customers"] = {
            "a quarter within": at(gaps, .25), "middle": round(median(gaps)), "a quarter above": at(gaps, .75)}
    return summary


def check_on_old_data(orders: list[Order], a: Automation, today: date) -> dict[str, dict[str, int]] | None:
    """Score customers as they stood LOOK_BACK days ago, then count who ordered again
    since. A good formula has High come back least. None when the orders do not go back
    at least as far again."""
    then = today - timedelta(days=LOOK_BACK)
    past = [o for o in orders if o.day <= then]
    if not past or (then - min(o.day for o in past)).days < LOOK_BACK:
        return None
    came_back = {o.customer for o in orders if then < o.day <= today}
    result = {risk: {"customers": 0, "came_back": 0} for risk in RISKS}
    for customer, theirs in _customers(past).items():
        rows, _ = score_all(theirs, a, then)
        if rows:
            result[rows[0].risk]["customers"] += 1
            result[rows[0].risk]["came_back"] += customer in came_back
    return result
