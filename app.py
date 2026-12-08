"""
app.py - the front door. Run the whole app with:

    streamlit run app.py

It sets up three pages and the sidebar menu between them:
  - Student Assistant  (views/student_chat.py)    - voice + text chat for students
  - Staff Dashboard    (views/staff_dashboard.py) - live tickets for housing staff
  - How it works       (views/how_it_works.py)    - the explainer: flow, safety, privacy, pilot
"""

import streamlit as st

st.set_page_config(page_title="Avila Housing & Maintenance", page_icon=":material/apartment:", layout="wide")

page = st.navigation([
    st.Page("views/student_chat.py", title="Student Assistant", icon=":material/forum:", default=True),
    st.Page("views/staff_dashboard.py", title="Staff Dashboard", icon=":material/dashboard:"),
    st.Page("views/how_it_works.py", title="How it works", icon=":material/info:"),   # the explainer for leaders
])
page.run()
