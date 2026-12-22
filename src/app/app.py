"""Dashboard entry point: the page router.

Start it with scripts\\run_dashboard.cmd.
"""

from __future__ import annotations

import streamlit as st

st.set_page_config(page_title="Garmin Analytics", layout="wide")

pages = [
    st.Page("views/overview.py", title="Overview", default=True),
    st.Page("views/activities.py", title="Activities"),
    st.Page("views/trends.py", title="Trends"),
    st.Page("views/records.py", title="Records"),
    st.Page("views/recommendations.py", title="Recommendations"),
    st.Page("views/settings.py", title="Settings"),
    st.Page("views/sync.py", title="Sync"),
]
st.navigation(pages).run()
