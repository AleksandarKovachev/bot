"""Entry point: the Backtest page and the Strategy finder page."""

from datetime import datetime, timezone

import streamlit as st

from po3bt.ui_model import default_form

# Streamlit drops the value of a widget that a page did not draw in a run, so the sidebar of
# the Backtest page would reset after a visit to the Strategy finder. Assigning a key to
# itself keeps it. Only the page not being drawn is kept. Buttons and the leaderboard
# dataframe must not be here: they cannot be assigned.
FINDER_KEYS = (
    "f_asset", "f_duration", "f_regime", "f_start", "f_end", "f_holdout", "f_families",
    "f_modes", "f_profile", "f_budget", "f_fill", "f_premium", "f_latency", "f_seed",
    "f_min_bets", "f_workers", "f_run",
)  # fmt: skip
BACKTEST_KEYS = (
    *default_form(datetime.now(timezone.utc).date()), "preset", "allow_partial"
)

st.set_page_config(page_title="PO3 Polymarket backtest", layout="wide")
backtest = st.Page("backtest_page.py", title="Backtest", default=True)
finder = st.Page("finder_page.py", title="Strategy finder")
page = st.navigation([backtest, finder])
# only the keys of the page that is not drawn in this run: assigning a key of a drawn widget
# would push its value to the browser
for key in FINDER_KEYS if page.url_path == backtest.url_path else BACKTEST_KEYS:
    if key in st.session_state:
        st.session_state[key] = st.session_state[key]
page.run()
