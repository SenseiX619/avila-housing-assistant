"""
views/how_it_works.py - a one-page explainer: how a message becomes a fixed repair, and how the assistant
stays safe and private. Static text only (no AI, no database), so it can't break during a demo.

Everything here must stay TRUE of the app. If a feature changes, change this page too.
"""

import streamlit as st

import config

st.markdown("""<style>
  .hw-banner {background: linear-gradient(90deg, #4B2A7B, #6B3FA0); color: #fff; padding: 18px 22px;
              border-radius: 14px; margin-bottom: 14px;}
  .hw-banner h1 {color: #fff; font-size: 1.6rem; margin: 0; padding: 0;}
  .hw-banner p {color: #F2C14E; margin: 4px 0 0 0; font-weight: 600;}
  .hw-h {color: #4B2A7B; font-size: 1.15rem; font-weight: 700; margin: 18px 0 8px;}
  .flow {display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px;}
  .step {background: #fff; border: 1px solid #E3DDEC; border-top: 4px solid #6B3FA0; border-radius: 12px;
         padding: 10px 12px; position: relative;}
  .step .n {position: absolute; top: -13px; left: 10px; background: #F2C14E; color: #4B2A7B; font-weight: 800;
            font-size: .8rem; width: 24px; height: 24px; border-radius: 50%; display: flex; align-items: center;
            justify-content: center;}
  .step .ic {font-size: 1.5rem; margin-top: 4px;}
  .step b {color: #4B2A7B; display: block; margin: 2px 0;}
  .step span {font-size: .84rem; color: #444; line-height: 1.35;}
  .cards {display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px;}
  .card {background: #fff; border: 1px solid #E3DDEC; border-left: 5px solid #6B3FA0; border-radius: 10px;
         padding: 10px 14px; font-size: .88rem; color: #333; line-height: 1.4;}
  .card b {color: #4B2A7B; font-size: .98rem;}
  .card.red {border-left-color: #C0392B;}
  .pilot {background: #F4EFFA; border-radius: 12px; padding: 12px 16px; font-size: .9rem; color: #333; line-height: 1.5;}
  .hw-foot {text-align: center; color: #777; font-size: .82rem; margin-top: 18px;}
  @media (max-width: 760px) {.flow {grid-template-columns: 1fr; gap: 16px;} .cards {grid-template-columns: 1fr;}}
</style>""", unsafe_allow_html=True)

st.markdown("<div class='hw-banner'><h1>ℹ️ How it works</h1><p>One conversation for questions, repairs and "
            "emergencies - and the loop back to the student.</p></div>", unsafe_allow_html=True)

STEPS = [
    ("🗣️", "Student asks", "Types, talks or taps a button - in any language, on a phone (QR code) or a computer."),
    ("🧠", "AI understands", "Works out what they need, which hall and room, and how urgent. Staff always get it in English."),
    ("🛡️", "Rules decide", "Plain code, not the AI, makes the decisions: safety first, handbook answers only, rooms checked."),
    ("🛠️", "Staff act", "The ticket is on the live dashboard and in Housing's email within seconds. Staff assign a team."),
    ("✅", "Back to the student", "Updates appear in their open chat by themselves, then \"Did that fix it?\" - no reopens it."),
]
st.markdown("<div class='hw-h'>From a student's message to a fixed repair</div><div class='flow'>" + "".join(
    f"<div class='step'><div class='n'>{i}</div><div class='ic'>{icon}</div><b>{title}</b><span>{text}</span></div>"
    for i, (icon, title, text) in enumerate(STEPS, 1)) + "</div>", unsafe_allow_html=True)

SAFETY = [
    ("red", "🚨 Emergencies first",
     "Smoke, gas, flooding and fire get the safety message first, with the right number: Campus Safety at "
     f"{config.CAMPUS_SAFETY_PHONE}, or 911 for fire or someone hurt (Housing Handbook p. 23). Staff are alerted at "
     "once, even before the student gives a room. Never behind a sign-in, and the AI can't call off an emergency."),
    ("", "📖 Never makes up a policy",
     "Answers come only from the official 2026-27 Housing Handbook, with the page number so anyone can check. "
     "If the handbook doesn't say, it says so and offers a person."),
    ("", "🔁 Keeps working when things fail",
     "If one AI model is busy, a backup answers. If the AI is down, simple rules still handle emergencies, repairs "
     "and ticket checks. A failed staff email is flagged on the dashboard with a Retry button."),
    ("", "🙋 A person when it matters",
     "Students can ask for a person at any time. Staff answer from the dashboard, and the answer appears in the "
     "student's chat."),
]
st.markdown("<div class='hw-h'>Safety by design</div><div class='cards'>" + "".join(
    f"<div class='card {cls}'><b>{title}</b><br>{text}</div>" for cls, title, text in SAFETY) + "</div>",
    unsafe_allow_html=True)

PRIVACY = [
    ("🎓 No student records", "No grades, IDs or records - only the repair details, and a name and Avila email to sign in."),
    ("🤖 Names stay out of the AI", "Students' names and emails are never sent to the AI."),
    ("🔒 Your tickets only", "Students can only look up tickets they reported. The staff dashboard, where every "
                            "ticket is listed, needs a password."),
    ("🧪 Demo data today", "Every ticket in the demo is made up. A pilot would go through Avila IT's privacy review "
                          "and use Avila's own Microsoft sign-in."),
]
st.markdown("<div class='hw-h'>Privacy by design</div><div class='cards'>" + "".join(
    f"<div class='card'><b>{title}</b><br>{text}</div>" for title, text in PRIVACY) + "</div>", unsafe_allow_html=True)

st.markdown("<div class='hw-h'>What a pilot looks like</div><div class='pilot'>"
            "<b>One hall, one semester.</b> Measured by the dashboard's own numbers: response time, time to fix, "
            "repairs fixed within the handbook's deadlines, and fixes confirmed by students.<br>"
            "<b>What it needs from Avila:</b> a contact in IT (sign-in and hosting) and in Housing (who receives "
            "tickets, and who handles lockouts).</div>", unsafe_allow_html=True)

st.markdown("<div class='hw-foot'>Built by Avila AI students · free prototype · tested with over 100 automatic "
            "checks</div>", unsafe_allow_html=True)
