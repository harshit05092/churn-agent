# Churn agent

Finds customers who may have stopped buying. You set it up, approve it and change it in a
chat; after that it makes a fresh customer sheet on its own schedule.

    score = days since the last order ÷ usual days between orders

The model only fills in three choices (what "usual days" means, the cut-offs, who to leave
out) and the schedule. Code does all the maths, so the same orders always give the same list.

## Run

    docker build -t churn-agent .
    docker run -d --name churn-agent --restart unless-stopped -p 127.0.0.1:8501:8501 \
      -v churn-data:/data --env-file .env churn-agent

`.env` in this folder:

    OPENROUTER_API_KEY=...
    OPENROUTER_MODEL=anthropic/claude-haiku-5.5
    ORDERS_SOURCE=...         # optional: a CSV link or file, read again before every run
    CHURN_TIMEZONE=...        # optional, Asia/Kolkata if not set

Write the values without quotes: Docker keeps quotes as part of the value.

## On Streamlit Community Cloud (demo)

Main file: `app.py`. Under Advanced settings, choose Python 3.13 and add the secrets:

    OPENROUTER_API_KEY = "..."
    OPENROUTER_MODEL = "anthropic/claude-haiku-5.5"

The app sleeps when nobody visits, so scheduled runs stop, and its disk is wiped on a restart:
orders, chat, approved versions and sheets are lost. There is no password: anyone with the
link shares one automation, sees its customers and spends the model key, so set a spending limit
on the key. Use made-up orders there, not real customers.

## Use

1. The demo orders load by themselves. To use your own, add an order sheet at the side (CSV or
   Excel, a Shopify order export works).
2. Say in the chat what you sell and how long the main product lasts.
3. Check the card: the rules, the counts, a test on old data. Press Approve, or say what to change.
4. Later, change it by chat: "make High start at 3", "run it daily at 8", "go back to version 1".

A change is live only after you approve it. Every approved version is kept.

## Good to know

- **Fresh orders.** Each run uses the orders it has. Without `ORDERS_SOURCE`, add a new sheet
  now and then; the sheet warns when the newest order is over 7 days old. A new upload
  replaces the old one, so upload the full history each time.
- **The schedule needs the app to be up.** A missed time is run when it is back (the latest one only).
  Without the page, `python automation.py` keeps the schedule, or `--once` from cron.
- **On Streamlit Community Cloud it is a demo only** (see above): use Docker for real work.
- **The model never gets customers' names or orders,** only totals. What you type in the chat does reach it.
- Two orders close together count as a gap of at least 7 days.
- One person with two phone numbers counts as two customers.

## Files

- `app.py`: the page. `agent.py`: the chat, its prompt and tools.
- `scoring.py`: the maths. `orders.py`: reads the sheet. `automation.py`: the schedule and the Excel file.
- `store.py`: the SQLite file, in `data/`. `demo_orders.db`: the made-up
  order database (300 customers). Its dates are moved on loading, so the newest order is today's.
- `make_data.py`: makes `demo_orders.db`.
- `test_churn.py`: `python -m unittest`.
