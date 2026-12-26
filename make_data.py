"""Made-up orders to try the agent with.

    python make_data.py > sample.csv
"""

import csv
import io
import random
import sys
from datetime import date, timedelta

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


if __name__ == "__main__":
    sys.stdout.write(sample(date.today()))
