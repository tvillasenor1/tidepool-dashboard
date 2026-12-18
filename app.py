"""
San Diego Tidepool Dashboard: entry point.
Run with: streamlit run app.py

Trip Mode is the landing page (quick check on the way to a tidepool);
Explore is the full filterable dashboard.
"""

import streamlit as st

st.set_page_config(page_title="SD Tidepool Tracker", page_icon="🌊", layout="wide")

pages = st.navigation([
    st.Page("trip_mode.py", title="Trip mode", icon="🐚", default=True),
    st.Page("explore.py", title="Explore", icon="🌊"),
])
pages.run()
