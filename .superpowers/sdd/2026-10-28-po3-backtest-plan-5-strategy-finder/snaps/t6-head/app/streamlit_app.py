"""Entry point: the Backtest page and the Strategy finder page."""

import streamlit as st

st.set_page_config(page_title="PO3 Polymarket backtest", layout="wide")
st.navigation(
    [
        st.Page("backtest_page.py", title="Backtest", default=True),
        st.Page("finder_page.py", title="Strategy finder"),
    ]
).run()
