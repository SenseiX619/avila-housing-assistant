"""
views/student_chat.py - the student-facing chat screen (voice + text).
"""

import html
import re
from datetime import datetime

import streamlit as st

import config
import voice
from agent import GREETING, MAIN_MENU, HousingAgent, write_log
from knowledge import Retriever
from phone_link import show_qr
from tickets import TicketStore

# Avila colours: purple and gold. (Styles and the banner go in separate calls -
# Streamlit hides a markdown block that starts with a <style> tag.)
st.markdown("""<style>
  .avila-banner {background: linear-gradient(90deg, #4B2A7B, #6B3FA0); color: #fff;
                 padding: 18px 22px; border-radius: 14px; margin-bottom: 12px;}
  .avila-banner h1 {color: #fff; font-size: 1.6rem; margin: 0; padding: 0;}
  .avila-banner p {color: #F2C14E; margin: 4px 0 0 0; font-weight: 600;}
  .sources {font-size: 0.8rem; color: #888;}
  .safety-line {color: #A93226; font-size: 0.9rem; margin: 0 0 8px 2px;}
  .badges {display: flex; flex-wrap: wrap; gap: 6px; margin: -2px 0 8px;}
  .badges span {background: #F4EFFA; color: #4B2A7B; font-size: 0.78rem; font-weight: 600;
                padding: 3px 10px; border-radius: 999px;}
  /* ticket card: what, where, how urgent, and a delivery-style progress tracker */
  .tcard {border-left: 6px solid #4B2A7B; background: #fff; box-shadow: 0 1px 5px rgba(75,42,123,.18);
          padding: 12px 14px 10px; border-radius: 10px; margin-top: 8px;}
  .thead {display: flex; justify-content: space-between; align-items: center; gap: 8px;}
  .chip {color: #fff; font-size: 0.7rem; font-weight: 700; padding: 2px 9px; border-radius: 999px;
         letter-spacing: .03em; white-space: nowrap;}
  .tissue {font-weight: 600; margin-top: 4px;}
  .twhere {font-size: 0.85rem; color: #555;}
  .tsteps {display: flex; margin: 12px 0 2px;}
  .tstep {flex: 1; position: relative; text-align: center; font-size: 0.72rem; color: #8a8494;}
  .tstep:before {content: ''; position: absolute; top: 10px; left: -50%; width: 100%; height: 3px;
                 background: #E3DDEC; z-index: 0;}
  .tstep:first-child:before {display: none;}
  .tstep.done:before, .tstep.now:before {background: #6B3FA0;}
  .tdot {display: flex; align-items: center; justify-content: center; width: 22px; height: 22px;
         margin: 0 auto 4px; border-radius: 50%; background: #E3DDEC; color: #fff; font-size: 0.75rem;
         position: relative; z-index: 1;}
  .tstep.done .tdot {background: #6B3FA0;}
  .tstep.now .tdot {background: #F2C14E; box-shadow: 0 0 0 4px rgba(242,193,78,.35);}
  .tstep.done, .tstep.now {color: #4B2A7B; font-weight: 600;}
  .textra {font-size: 0.8rem; color: #4B2A7B; margin-top: 6px;}
  [data-testid="stMainBlockContainer"] {max-width: 880px;}   /* keep the chat narrow and readable */
</style>""", unsafe_allow_html=True)
st.markdown("""<div class="avila-banner">
  <h1>🦅 Avila Housing Assistant</h1>
  <p>Ask about campus living, report a repair, or check a ticket - 24/7.</p>
</div>
""", unsafe_allow_html=True)
st.markdown("<div class='badges'><span>📖 Official handbook answers</span>"
            "<span>🚨 Emergencies first</span><span>🌐 Any language · voice</span></div>",
            unsafe_allow_html=True)


@st.cache_resource
def load_agent(code_version: float) -> HousingAgent:
    # cache_resource = load the handbook index once, not on every click. code_version is when the newest
    # .py file was saved, so after a code change the next message uses the new code - no restart needed.
    return HousingAgent(Retriever(config.KNOWLEDGE_FILE), TicketStore())


agent = load_agent(max(path.stat().st_mtime for path in config.ROOT.glob("*.py")))
if not agent.retriever.ready:
    st.warning("The handbook isn't loaded yet. In the terminal run:  python ingest.py")

# Each browser tab gets its own memory (session_state survives between messages)
if "chat" not in st.session_state:
    st.session_state.chat = [{"role": "assistant", "content": GREETING, "options": MAIN_MENU}]
    st.session_state.agent_state = {}

def add_reply(reply) -> None:
    st.session_state.chat.append({"role": "assistant", "content": reply.text, "sources": reply.sources,
                                  "ticket": reply.ticket, "options": reply.options, "calls": reply.calls})


def sign_in(name: str, email: str, home: tuple | None = None) -> None:
    for reply in agent.sign_in(st.session_state.agent_state, name, email, home):
        add_reply(reply)                         # "Hi Maria!" + a repair that was waiting for the sign-in
    st.session_state.pop("open_sign_in", None)
    st.rerun()


# Phones hide the sidebar, so the emergency numbers are on the page itself - and never behind a sign-in.
st.markdown(f"<div class='safety-line'>🚨 Emergency? Call 911 or Campus Safety at <b>{config.CAMPUS_SAFETY_PHONE}</b>"
            f" - no sign-in needed.</div>", unsafe_allow_html=True)

# ---------- Sign-in: needed to report a repair (so staff know who to contact); everything else works without ----------
student = st.session_state.agent_state.get("student")
if student:
    left, right = st.columns([5, 1], vertical_alignment="center")
    left.caption(f"👤 Signed in as **{student['name']}** ({student['email']})")
    if right.button("Sign out", key="sign_out"):
        st.session_state.clear()
        st.rerun()
else:
    with st.expander("👤 Sign in to report a repair and follow your tickets",
                     expanded=st.session_state.get("open_sign_in", False)):
        with st.form("sign_in_form", border=False):
            name = st.text_input("Your name")
            email = st.text_input("Avila email", placeholder=f"you@{config.STUDENT_EMAIL_DOMAIN}")
            submitted = st.form_submit_button("Sign in", type="primary")
        if submitted:
            if not name.strip():
                st.error("Please type your name.")
            elif not re.fullmatch(rf"[^@\s]+@{re.escape(config.STUDENT_EMAIL_DOMAIN)}", email.strip(), re.I):
                st.error(f"Please use your @{config.STUDENT_EMAIL_DOMAIN} email.")
            else:
                sign_in(name, email)
        st.caption("Demo students (made up, for presentations) - one tap:")
        for column, (i, demo) in zip(st.columns(len(config.DEMO_STUDENTS)), enumerate(config.DEMO_STUDENTS)):
            label = f"{demo['name'].split()[0]} · {demo['building'].split()[0]} {demo['room']}"    # short: fits a phone
            if column.button(label, key=f"demo_student_{i}", width="stretch"):
                sign_in(demo["name"], demo["email"], (demo["building"], demo["room"]))

with st.sidebar:
    st.subheader("Try asking")
    examples = ["Can my friend stay over this weekend?",
                "I got locked out of my room. Is there a fee?",
                "The heater in my room isn't working",
                "What's the status of my ticket?"]
    for ex in examples:
        if st.button(ex, width="stretch"):
            st.session_state.pending = ex
    st.divider()
    st.error(f"**Emergency?** Call 911 or Campus Safety at **{config.CAMPUS_SAFETY_PHONE}**")
    show_qr(width=150)
    if st.button("Start a new conversation"):
        st.session_state.clear()
        st.rerun()

STEPS = ["Submitted", "Assigned", "In Progress", "Resolved"]


def ticket_card(t: dict) -> None:
    """The ticket as a card: what, where, how urgent, and where it stands - a progress tracker like a
    delivery app (done steps purple with a tick, the current step gold). Text is escaped: it can come
    from what a student typed."""
    e = lambda value: html.escape(str(value or ""))
    colour = {"emergency": "#C0392B", "urgent": "#B9510E"}.get(t["urgency"], "#4B2A7B")
    resolved = t["status"] == "Resolved"
    current = STEPS.index(t["status"]) if t["status"] in STEPS else 0
    steps = ""
    for i, step in enumerate(STEPS):
        state = "done" if i < current or resolved else "now" if i == current else ""
        steps += (f"<div class='tstep {state}'><span class='tdot'>{'✓' if state == 'done' else ''}</span>"
                  f"{step}</div>")
    extra = []
    if t.get("assigned_to"):
        extra.append(f"👷 {e(t['assigned_to'])}")
    if not resolved and t.get("due_at"):
        extra.append(f"⏱️ due by {datetime.fromisoformat(t['due_at']).strftime('%b %d')}")
    if t.get("student_feedback") == "fixed":
        extra.append("👍 confirmed fixed")
    elif t.get("student_feedback") == "not fixed":
        extra.append("🔁 reopened")
    if (t.get("reports") or 1) > 1:
        extra.append(f"👥 {t['reports']} reports")
    card = (f"<div class='tcard' style='border-left-color:{colour}'>"
            f"<div class='thead'><b>🎫 {e(t['code'])}</b>"
            f"<span class='chip' style='background:{colour}'>{e(t['urgency']).upper()}</span></div>"
            f"<div class='tissue'>{e(t['issue'])}</div>"
            f"<div class='twhere'>📍 {e(t['building'])}, room {e(t['room'])} · {e(t.get('category'))}</div>"
            f"<div class='tsteps'>{steps}</div>"
            + (f"<div class='textra'>{' · '.join(extra)}</div>" if extra else "") + "</div>")
    st.markdown(card, unsafe_allow_html=True)


# Show the conversation so far
last = len(st.session_state.chat) - 1
for i, msg in enumerate(st.session_state.chat):
    with st.chat_message(msg["role"], avatar="🦅" if msg["role"] == "assistant" else None):
        st.markdown(msg["content"])
        if msg.get("ticket"):
            ticket_card(msg["ticket"])
        if msg.get("sources"):
            st.markdown(f"<div class='sources'>Sources: {config.HANDBOOK_NAME}, page "
                        f"{', '.join(map(str, msg['sources']))}</div>", unsafe_allow_html=True)
        if msg.get("calls"):                     # on a phone, these dial the number
            with st.container(horizontal=True):
                for label, link in msg["calls"]:
                    st.link_button(label, link, type="primary")
        if i == last and msg.get("options"):
            # Quick replies under the latest answer: tapping one is the same as typing it
            choice = st.pills("Quick replies", msg["options"], key=f"options_{i}", label_visibility="collapsed")
            if choice:
                st.session_state.pending = choice


# The loop back to the student: when staff move one of this chat's tickets along on the dashboard (Assigned,
# In Progress, Resolved), it appears here by itself within a few seconds. Resolved asks "Did that fix it?".
@st.fragment(run_every=5)
def watch_my_tickets() -> None:
    updates = agent.ticket_updates(st.session_state.agent_state)
    for reply in updates:
        add_reply(reply)
    if updates:
        st.rerun()                               # redraw the whole chat with the new message at the bottom


watch_my_tickets()

# A mic problem from the last attempt (shown once, above the recorder)
if mic_problem := st.session_state.pop("mic_problem", None):
    st.warning(f"🎤 {mic_problem}")

# ---------- Two doors into the same agent: voice and text ----------
# The student talks; the assistant always answers in writing.
st.session_state.setdefault("mic_round", 0)
recording = st.audio_input(
    "🎤 Tap the mic, talk, then tap stop", key=f"mic_{st.session_state.mic_round}",
    help="First time: click Allow when your browser asks to use the microphone. If it says permission "
         "denied, click the icon left of the web address, set Microphone to Allow, then reload the page.")
typed = st.chat_input("...or type your question here")

user_text, channel = None, "text"
if recording is not None:
    st.session_state.mic_round += 1          # new key = fresh, empty recorder next time
    audio, problem = recording.getvalue(), None
    with st.spinner("Listening..."):
        try:
            user_text = voice.transcribe(audio)
            channel = "voice"
        except voice.NoSpeechHeard as err:
            problem = str(err)
        except Exception as err:
            problem = f"Couldn't process the recording ({err}). Try again or type instead."
    # Log every recording: a failed one never reaches the agent, so otherwise it leaves no trace.
    write_log({"channel": "voice", "heard": user_text, "mic_problem": problem,
               "audio_kb": round(len(audio) / 1024), "loudness": round(voice.loudness(audio), 4)})
    if problem:
        st.session_state.mic_problem = problem
        st.rerun()
elif typed or st.session_state.get("pending"):
    user_text = typed or st.session_state.pop("pending")

if user_text:
    st.session_state.chat.append({"role": "user", "content": ("🎤 " if channel == "voice" else "") + user_text})
    with st.spinner("Thinking..."):
        reply = agent.respond(user_text, st.session_state.agent_state, channel=channel)
    add_reply(reply)
    if reply.kind == "sign_in":
        st.session_state.open_sign_in = True     # open the sign-in box for them
    st.rerun()
