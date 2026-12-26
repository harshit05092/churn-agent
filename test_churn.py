"""python -m unittest -v     No model is called: its answers are scripted."""

import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

import agent
import automation as auto
import make_data
import store
from orders import BadSheet, Order, read_orders
from scoring import Automation, BadAutomation, check_on_old_data, counts, score_all, summarise

TODAY = date(2026, 12, 26)
GOOD = {"usual_days": "own_gap", "product_life_days": 45, "medium_from": 1, "high_from": 2, "leave_out_after_days": 730, "frequency": "weekly"}


def order(who: str, ago: int, amount: float = 100) -> Order:
    return Order(who, who, who, TODAY - timedelta(days=ago), amount)


def said(text: str) -> dict:
    return {"content": text}


def call(name: str, **given) -> dict:
    return {"content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(given)}}]}


class Scoring(unittest.TestCase):
    def one(self, orders, **changes):
        rows, _ = score_all(orders, Automation.make(GOOD | changes), TODAY)
        return rows[0]

    def test_own_gap(self):
        row = self.one([order("asha", 135), order("asha", 105), order("asha", 75)])
        self.assertEqual((row.usual_days, row.score, row.risk, row.basis), (30, 2.5, "High", "own gap"))

    def test_one_time_buyer_gets_product_life(self):
        row = self.one([order("ravi", 45)])
        self.assertEqual((row.score, row.risk, row.basis), (1.0, "Medium", "product life"))

    def test_same_day_orders_do_not_divide_by_zero(self):
        self.assertEqual(self.one([order("a", 9), order("a", 9)]).basis, "product life")

    def test_very_short_gap_is_held_at_a_week(self):
        self.assertEqual(self.one([order("a", 6), order("a", 5)]).usual_days, 7)

    def test_left_out_and_order_of_the_sheet(self):
        rows, left_out = score_all([order("old", 800), order("low", 1), order("small", 200), order("big", 200, 900)], Automation.make(GOOD), TODAY)
        self.assertEqual(([r.name for r in rows], left_out), (["big", "small", "low"], 1))

    def test_bad_settings_are_refused(self):
        for bad in ({"high_from": 1}, {"product_life_days": 0}, {"product_life_days": True}, {"frequency": "hourly"},
                    {"usual_days": "guess"}, {"medium_from": float("nan")}, {"extra": 1}, {"month_day": 31}):
            with self.subTest(bad), self.assertRaises(BadAutomation):
                Automation.make(GOOD | bad)

    def test_old_data_ranks_high_below_low(self):
        orders, _ = read_orders("s.csv", make_data.sample(TODAY).encode())
        found = check_on_old_data(orders, Automation.make(GOOD), TODAY)
        share = {risk: r["came_back"] / r["customers"] for risk, r in found.items()}
        self.assertLess(share["High"], share["Low"])
        self.assertIsNone(check_on_old_data([order("a", 5)], Automation.make(GOOD), TODAY))


class Sheets(unittest.TestCase):
    def test_shopify_export(self):
        text = ("Name,Email,Created at,Total,Lineitem name,Billing Name,Phone,Cancelled at\n"
                "#1,a@x.in,2026-12-01 10:00:00 +0530,500,Oil,Asha,'+919000000001,\n"
                "#1,a@x.in,2026-12-01 10:00:00 +0530,,Dal,,,\n"
                "#2,a@x.in,2026-12-09 10:00:00 +0530,300,Oil,Asha,09000000001,\n"
                "#3,b@x.in,2026-12-09 10:00:00 +0530,300,Oil,Ravi,9000000002,2026-12-10\n")
        orders, notes = read_orders("o.csv", text.encode())
        self.assertEqual([(o.customer, o.name, o.amount) for o in orders], [("9000000001", "Asha", 500), ("9000000001", "Asha", 300)])
        self.assertEqual(notes, ["1 orders cancelled were left out"])

    def test_indian_dates_and_rupees(self):
        orders, _ = read_orders("o.csv", 'Phone,Date,Amount\n9000000001,03/12/2026,"₹1,250.50"\n'.encode())
        self.assertEqual((orders[0].day, orders[0].amount), (date(2026, 12, 3), 1250.5))

    def test_missing_column_is_named(self):
        with self.assertRaisesRegex(BadSheet, "order date"):
            read_orders("o.csv", b"Phone,Amount\n1,2\n")

    def test_excel_in_and_out(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl is not installed")
        import io
        book = openpyxl.Workbook()
        book.active.append(["Phone", "Name", "Date", "Amount"])
        book.active.append([9000000001.0, "=1+1", datetime(2026, 12, 1), 10])
        out = io.BytesIO()
        book.active["B2"].data_type = "s"
        book.save(out)
        orders, _ = read_orders("o.xlsx", out.getvalue())
        self.assertEqual((orders[0].customer, orders[0].day), ("9000000001", date(2026, 12, 1)))
        rows, _ = score_all(orders, Automation.make(GOOD), TODAY)
        sheet = {"customers": [vars(r) for r in rows], "high": 1, "medium": 0, "low": 0, "left_out": 0, "note": "", "version": 1, "started_at": "x"}
        cell = openpyxl.load_workbook(io.BytesIO(auto.as_excel(sheet)))["Customers"]["B2"]
        self.assertEqual((cell.value, cell.data_type), ("=1+1", "s"))


class Kept(unittest.TestCase):
    """Anything that touches the database, on a fixed clock."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, {"CHURN_DATA_DIR": folder.name})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ORDERS_SOURCE", None)
        self.clock(datetime(2026, 12, 26, 12))  # a Saturday
        store.save_orders(read_orders("s.csv", make_data.sample(TODAY).encode())[0])

    def clock(self, at: datetime) -> None:
        clock = patch.object(store, "now", lambda: at)
        clock.start()
        self.addCleanup(clock.stop)

    def say(self, text: str, *answers: dict) -> list:
        sent, queue = [], list(answers)

        def ask(messages, tools):
            sent.append(messages)
            return queue.pop(0)

        agent.Turn(ask).run(text)
        self.assertEqual(queue, [])
        return sent

    def propose(self, **changes) -> dict:
        return call("propose_automation", **(GOOD | {"why": ["w"], "concerns": []} | changes))

    def test_only_the_operator_makes_it_live(self):
        self.say("set it up", self.propose(), said("Please approve."))
        self.assertIsNone(store.live())
        self.say("Approve")
        self.assertEqual(store.live()["version"], 1)
        self.assertEqual(store.runs()[0]["state"], "done")
        self.assertTrue(store.latest_sheet()["customers"])

    def test_change_by_chat_makes_a_new_version(self):
        self.say("set it up", self.propose(), said("ok"))
        self.say("approve")
        self.say("make High 3 and run daily", self.propose(high_from=3, frequency="daily"), said("ok"))
        self.assertEqual(store.live()["automation"].high_from, 2)  # until approved
        self.say("approve")
        self.assertEqual((store.live()["version"], store.live()["automation"].high_from, len(store.versions())), (2, 3, 2))

    def test_a_replaced_draft_cannot_be_approved(self):
        self.say("a", self.propose(), said("ok"))
        old = store.waiting_draft()["id"]
        self.say("b", self.propose(high_from=4), said("ok"))
        self.assertIsNone(store.approve(old))
        self.assertIsNone(store.live())

    def test_three_bad_drafts_end_the_turn(self):
        self.say("a", *[self.propose(high_from=0.5)] * 3)
        self.assertIn("3 times", store.chat()[-1]["content"])
        self.assertIsNone(store.waiting_draft())

    def test_the_model_never_gets_names_or_contacts(self):
        self.say("a", self.propose(), said("ok"))
        self.say("approve")
        sent = self.say("show High", call("show_customers", risk="High"), said("There."))
        self.assertEqual(sum(m["role"] == "table" for m in store.chat()), 1)
        self.assertNotRegex(json.dumps(sent), r"90000 \d{5}|90000\d{5}|Asha")

    def test_schedule_runs_once_per_slot(self):
        store.approve(store.save_draft(Automation.make(GOOD), [], []))
        self.assertIsNone(auto.run_if_due())  # last Monday was before the approval
        self.clock(datetime(2026, 12, 28, 9, 1))
        self.assertIsNotNone(auto.run_if_due())
        self.assertIsNone(auto.run_if_due())
        self.assertIsNone(auto.run("schedule", datetime(2026, 12, 28, 9)))  # another process
        self.assertEqual(len(store.runs()), 1)

    def test_off_never_runs_and_slots(self):
        now = datetime(2026, 12, 26, 8)
        for changes, slot in (({"frequency": "off"}, None), ({"frequency": "daily"}, datetime(2026, 12, 25, 9)),
                              ({"frequency": "weekly", "weekday": "Friday"}, datetime(2026, 12, 25, 9)),
                              ({"frequency": "monthly", "month_day": 28}, datetime(2026, 11, 28, 9))):
            self.assertEqual(auto.last_slot(Automation.make(GOOD | changes), now), slot)

    def test_a_failed_source_is_kept_with_the_run(self):
        store.approve(store.save_draft(Automation.make(GOOD), [], []))
        with patch.dict(os.environ, {"ORDERS_SOURCE": "/nowhere/orders.csv"}):
            auto.run("chat")
        self.assertEqual(store.runs()[0]["state"], "failed")
        self.assertTrue(store.load_orders())

    def test_old_orders_are_flagged(self):
        self.assertIn("20 days old", auto.stale_note(TODAY - timedelta(days=20), TODAY))
        self.assertEqual(auto.stale_note(TODAY, TODAY), "")

    def test_demo_database_is_fresh_on_any_day(self):
        for today in (TODAY, date(2028, 2, 29)):
            orders = make_data.demo_orders(today)
            self.assertEqual((max(o.day for o in orders), len({o.customer for o in orders})), (today, 300))

    def test_summary_counts(self):
        self.assertEqual(summarise([order("a", 40), order("a", 10), order("b", 5)], TODAY)["bought_more_than_once"], 1)
        self.assertEqual(sum(counts(score_all(store.load_orders(), Automation.make(GOOD), TODAY)[0]).values()), 300)


if __name__ == "__main__":
    unittest.main()
