"""The churn agent in a browser.

    streamlit run app.py

Set up and changed only in the chat; the other two pages just show. Without APP_PASSWORD
the app stays shut: it holds customers' phone numbers, and the chat spends the model key.
"""

import hmac
import os
from typing import Any

import streamlit as st

st.set_page_config(page_title="Churn agent", page_icon="🔁", layout="wide")


def secret(key: str) -> str:
    try:
        return str(st.secrets[key])
    except (KeyError, FileNotFoundError):
        return os.environ.get(key, "")


for key in ("OPENROUTER_API_KEY", "OPENROUTER_MODEL", "CHURN_AGENT_MODEL", "ORDERS_SOURCE", "CHURN_TIMEZONE"):
    if secret(key):
        os.environ[key] = secret(key)

import agent  # noqa: E402  the settings above must be in place first
import automation as auto  # noqa: E402
import make_data  # noqa: E402
import store  # noqa: E402
from orders import BadSheet, read_orders  # noqa: E402

COLUMNS = {"risk": "Risk", "name": "Name", "contact": "Contact", "orders": "Orders", "total_spent": "Total spent",
           "last_order": "Last order", "days_since": "Days since", "usual_days": "Usual days", "basis": "Usual days from", "score": "Score"}
HELLO = ("Hello! I find customers who may have stopped buying, and keep that list fresh for you. "
         "Add your order sheet at the side, then tell me what you sell and how long your main product lasts.")


@st.cache_resource
def schedule() -> Any:
    """One schedule for the whole server, however many pages are open."""
    return auto.start_in_background()


def signed_in() -> bool:
    password = secret("APP_PASSWORD")
    if not password:
        st.error("APP_PASSWORD is not set, so the app stays shut.")
        return False
    if st.session_state.get("ok"):
        return True
    st.title("Churn agent")
    with st.form("login"):
        typed = st.text_input("Password", type="password")
        if st.form_submit_button("Open"):
            if hmac.compare_digest(typed.encode(), password.encode()):
                st.session_state.ok = True
                st.rerun()
            st.error("Wrong password.")
    return False


def table(rows: list[dict[str, Any]]) -> None:
    st.dataframe([{label: row[key] for key, label in COLUMNS.items()} for row in rows], hide_index=True, width="stretch")


def take_orders(name: str, data: bytes) -> None:
    try:
        orders, notes = read_orders(name, data)
    except BadSheet as error:
        st.session_state.sheet = ("error", str(error))
        return
    store.save_orders(orders)
    st.session_state.sheet = ("ok", ". ".join([f"{len(orders)} orders added", *notes]) + ".")


def side() -> str:
    with st.sidebar:
        st.title("🔁 Churn agent")
        page = st.radio("Page", ["Chat", "Customers", "Automation"], label_visibility="collapsed")
        st.divider()
        st.subheader("Orders")
        orders = store.load_orders()
        if orders:
            st.caption(f"{len(orders)} orders from {len({o.customer for o in orders})} customers. Newest: {max(o.day for o in orders)}.")
        if os.environ.get("ORDERS_SOURCE"):
            st.caption("Read again from the linked sheet before every run.")
        with st.form("orders", clear_on_submit=True):
            sheet = st.file_uploader("Order sheet (CSV or Excel). It replaces the last one.", type=["csv", "xlsx"])
            if st.form_submit_button("Add orders") and sheet:
                take_orders(sheet.name, sheet.getvalue())
                st.rerun()
        if not orders and st.button("Try with made-up orders"):
            take_orders("sample.csv", make_data.sample(store.now().date()).encode())
            st.rerun()
        if note := st.session_state.get("sheet"):
            (st.success if note[0] == "ok" else st.error)(note[1])
        st.divider()
        st.subheader("Automation")
        if live := store.live():
            st.caption(f"Version {live['version']} is live. Runs {live['automation'].when()}.")
        else:
            st.caption("Not set up yet.")
    return str(page)


def draft_card(draft: dict[str, Any]) -> None:
    with st.container(border=True):
        st.markdown("#### Waiting for your approval")
        st.markdown("\n".join(f"- {line}" for line in draft["automation"].in_words()))
        seen = agent.preview(draft["automation"])
        places = st.columns(4)
        for place, (label, count) in zip(places, [*seen["counts"].items(), ("Left out", seen["left_out"])]):
            place.metric(label, count)
        if seen["one_time"]:
            st.caption(f"{seen['one_time']} of these are scored from how long the product lasts, not from a gap of their own, so their risk is more of a guess.")
        if draft["why"]:
            st.markdown("**Why**\n" + "\n".join(f"- {w}" for w in draft["why"]))
        if draft["concerns"]:
            st.warning("\n".join(f"- {c}" for c in draft["concerns"]))
        with st.expander("Five customers scored with it"):
            table([vars(r) for r in seen["sample"]])
        with st.expander("Test on old data: scored as of 90 days ago, who came back since?"):
            if seen["old_data"]:
                for risk, r in seen["old_data"].items():
                    share = f" ({100 * r['came_back'] / r['customers']:.0f}%)" if r["customers"] else ""
                    st.markdown(f"- **{risk}**: {r['came_back']} of {r['customers']} ordered again{share}")
                st.caption("The formula works if High customers come back least.")
            else:
                st.caption("The orders do not go back far enough for this test.")
        if st.button("Approve", type="primary"):
            store.add_chat({"role": "user", "content": "Approve"})  # so the chat shows who said yes
            agent.approve(draft["id"])
            st.rerun()
        st.caption("Or say in the chat what to change.")


def chat_page() -> None:
    with st.chat_message("assistant"):
        st.markdown(HELLO)
    for message in store.chat():
        if message["role"] == "table":
            table(message["rows"])
        elif message["role"] in ("user", "assistant") and message["content"]:
            with st.chat_message(message["role"]):
                st.markdown(message["content"])
    if problem := st.session_state.pop("problem", None):
        st.error(problem)
    waiting = st.empty()
    if draft := store.waiting_draft():
        with waiting.container():
            draft_card(draft)
    if text := st.chat_input("Set up the automation, change it, or ask about customers"):
        waiting.empty()
        with st.chat_message("user"):
            st.markdown(text)
        with st.chat_message("assistant"), st.spinner("Working…"):
            try:
                agent.Turn().run(text)
            except RuntimeError as error:
                st.session_state.problem = str(error)
        st.rerun()


def customers_page() -> None:
    st.header("Customers")
    sheet = store.latest_sheet()
    if not sheet:
        st.info("No sheet yet. Set up the automation in the chat and approve it.")
        return
    total = sheet["high"] + sheet["medium"] + sheet["low"]
    for place, label, value in zip(st.columns(5), ("Churn rate", "High", "Medium", "Low", "Left out"),
                                   (f"{100 * sheet['high'] / total:.1f}%" if total else "none", sheet["high"], sheet["medium"], sheet["low"], sheet["left_out"])):
        place.metric(label, value)
    st.caption(f"Made {sheet['started_at']} by version {sheet['version']}. Churn rate is High customers out of all scored customers.")
    if sheet["note"]:
        st.warning(sheet["note"])
    st.download_button("Download Excel", auto.as_excel(sheet), f"churn-{sheet['started_at'][:10]}.xlsx")
    shown = st.multiselect("Risk", ["High", "Medium", "Low"], ["High", "Medium", "Low"])
    table([c for c in sheet["customers"] if c["risk"] in shown])


def automation_page() -> None:
    st.header("Automation")
    st.caption("To change it, go to the chat and say what you want.")
    versions = store.versions()
    if not versions:
        st.info("Not set up yet.")
        return
    for i, v in enumerate(versions):
        with st.expander(f"Version {v['version']}{' (live)' if i == 0 else ''}, approved {v['approved_at']}", expanded=i == 0):
            st.markdown("\n".join(f"- {line}" for line in [*v["automation"].in_words(), *(f"Why: {w}" for w in v["why"])]))
    st.subheader("Runs")
    st.dataframe([{"Started": r["started_at"], "Because of": r["cause"], "Version": r["version"], "State": r["state"], "High": r["high"],
                   "Medium": r["medium"], "Low": r["low"], "Left out": r["left_out"], "Note": r["note"]} for r in store.runs()], hide_index=True, width="stretch")


if signed_in():
    schedule()
    {"Chat": chat_page, "Customers": customers_page, "Automation": automation_page}[side()]()
