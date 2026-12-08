"""
views/student_chat.py - the student-facing chat screen (voice + text).

Design (Dec 8): calm and professional - a university header, one clear question, the chat, nothing else.
No emoji on screen: the agent's button labels keep their icons internally, but plain() shows them as text.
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

# (Styles go in their own call: Streamlit hides a markdown block that starts with a <style> tag.)
st.markdown("""<style>
  [data-testid="stMainBlockContainer"] {max-width: 860px; padding-top: 2.2rem;}
  [data-testid="stBottomBlockContainer"] {max-width: 860px; margin: 0 auto;}     /* message box = page width */
  /* header: monogram + wordmark */
  .av-head {display: flex; align-items: center; gap: 14px;}
  .av-mark {width: 44px; height: 44px; border-radius: 10px; background: #4B2A7B; color: #fff; flex: none;
            display: flex; align-items: center; justify-content: center;
            font: 600 1.55rem/1 Georgia, 'Times New Roman', serif; box-shadow: inset 0 -3px 0 #C9A227;}
  .av-uni {font-size: .7rem; letter-spacing: .22em; color: #6E6280; font-weight: 600;}
  .av-name {font: 400 1.32rem/1.2 Georgia, 'Times New Roman', serif; color: #1F1530;}
  .av-rule {height: 1px; background: #ECE8F1; margin: 14px 0 0;}
  /* hero */
  .av-hero {margin: 34px 0 6px;}
  .av-hero h1 {font: 400 2.25rem/1.15 Georgia, 'Times New Roman', serif; color: #1F1530; margin: 0; padding: 0;}
  .av-hero p {color: #5E556B; font-size: 1.02rem; margin: 10px 0 0; max-width: 560px;}
  /* emergency: one quiet, always-visible line */
  .av-safety {border-left: 3px solid #B42318; padding: 2px 0 2px 10px; margin: 18px 0 8px;
              color: #7A271A; font-size: .86rem;}
  .av-safety b {color: #B42318;}
  .sources {font-size: .78rem; color: #8A8296; margin-top: 2px;}
  /* ticket card with a progress tracker */
  .tcard {border: 1px solid #E7E2EE; border-left: 4px solid #4B2A7B; background: #fff; border-radius: 10px;
          padding: 12px 16px 10px; margin-top: 8px; box-shadow: 0 1px 2px rgba(31,21,48,.05);}
  .thead {display: flex; justify-content: space-between; align-items: center; gap: 8px;}
  .tcode {font-weight: 700; color: #1F1530; letter-spacing: .02em;}
  .chip {font-size: .66rem; font-weight: 700; letter-spacing: .08em; padding: 2px 8px; border-radius: 4px;
         white-space: nowrap; border: 1px solid currentColor;}
  .tissue {font-weight: 600; color: #1F1530; margin-top: 6px;}
  .twhere {font-size: .84rem; color: #6E6280;}
  .tsteps {display: flex; margin: 14px 0 2px;}
  .tstep {flex: 1; position: relative; text-align: center; font-size: .7rem; color: #A39BB0;}
  .tstep:before {content: ''; position: absolute; top: 8px; left: -50%; width: 100%; height: 2px;
                 background: #E7E2EE; z-index: 0;}
  .tstep:first-child:before {display: none;}
  .tstep.done:before, .tstep.now:before {background: #4B2A7B;}
  .tdot {display: flex; align-items: center; justify-content: center; width: 18px; height: 18px;
         margin: 0 auto 5px; border-radius: 50%; background: #fff; border: 2px solid #E7E2EE; color: #fff;
         font-size: .62rem; position: relative; z-index: 1; box-sizing: border-box;}
  .tstep.done .tdot {background: #4B2A7B; border-color: #4B2A7B;}
  .tstep.now .tdot {background: #fff; border: 5px solid #C9A227;}
  .tstep.done, .tstep.now {color: #1F1530; font-weight: 600;}
  .textra {font-size: .78rem; color: #6E6280; margin-top: 8px; border-top: 1px solid #F1EEF5; padding-top: 7px;}
  .av-foot {color: #A39BB0; font-size: .72rem; text-align: center; margin-top: 18px;}
  @media (max-width: 640px) {
    [data-testid="stMainBlockContainer"] {padding-top: 3.4rem;}   /* clear the phone's top toolbar */
    .av-hero h1 {font-size: 1.9rem;}
    .av-name {font-size: 1.12rem;}
  }
</style>""", unsafe_allow_html=True)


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


def plain(label: str) -> str:
    """A button label as shown on screen: no leading icon ("🔧 Report a repair" -> "Report a repair")."""
    if label.startswith("📍"):
        return "My room · " + label[1:].strip()
    return re.sub(r"^[^\w¿¡\"(]+", "", label).strip() or label


def add_reply(reply) -> None:
    st.session_state.chat.append({"role": "assistant", "content": reply.text, "sources": reply.sources,
                                  "ticket": reply.ticket, "options": reply.options, "calls": reply.calls})


def sign_in(name: str, email: str, home: tuple | None = None) -> None:
    for reply in agent.sign_in(st.session_state.agent_state, name, email, home):
        add_reply(reply)                         # "Hi Maria!" + a repair that was waiting for the sign-in
    st.rerun()


def sign_in_form() -> None:
    """Name + Avila email, or one tap on a made-up demo student (no password yet: the pilot uses Avila's
    Microsoft login). Needed only to report a repair, so staff know who to contact."""
    st.caption("Sign in to report a repair and follow your tickets.")
    with st.form("sign_in_form", border=False):
        name = st.text_input("Your name")
        email = st.text_input("Avila email", placeholder=f"you@{config.STUDENT_EMAIL_DOMAIN}")
        submitted = st.form_submit_button("Sign in", type="primary", width="stretch")
    if submitted:
        if not name.strip():
            st.error("Please type your name.")
        elif not re.fullmatch(rf"[^@\s]+@{re.escape(config.STUDENT_EMAIL_DOMAIN)}", email.strip(), re.I):
            st.error(f"Please use your @{config.STUDENT_EMAIL_DOMAIN} email.")
        else:
            sign_in(name, email)
    st.caption("Demo students (made up, for presentations)")
    for i, demo in enumerate(config.DEMO_STUDENTS):
        label = f"{demo['name']} · {demo['building'].split()[0]} {demo['room']}"
        if st.button(label, key=f"demo_student_{i}", width="stretch"):
            sign_in(demo["name"], demo["email"], (demo["building"], demo["room"]))


# ---------- Header: monogram + wordmark, and the account control on the right ----------
student = st.session_state.agent_state.get("student")
# A horizontal container (not columns), so the logo and the account button stay on one row on a phone too.
with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
    st.markdown("<div class='av-head'><div class='av-mark'>A</div><div><div class='av-uni'>AVILA UNIVERSITY</div>"
                "<div class='av-name'>Housing Assistant</div></div></div>", unsafe_allow_html=True, width="content")
    if student:
        with st.popover(student["name"].split()[0], width="content"):
            st.caption(f"Signed in as **{student['name']}** ({student['email']})")
            if st.button("Sign out", key="sign_out", width="stretch"):
                st.session_state.clear()
                st.rerun()
    else:
        with st.popover("Sign in", width="content"):
            sign_in_form()
st.markdown("<div class='av-rule'></div>", unsafe_allow_html=True)

# ---------- Hero: only before the conversation starts ----------
if len(st.session_state.chat) <= 1:
    st.markdown("<div class='av-hero'><h1>How can we help?</h1><p>Ask about campus living, request a repair, or "
                "check on a ticket. Answers come from the official Housing Handbook, around the clock, in any "
                "language.</p></div>", unsafe_allow_html=True)

# Phones hide the sidebar, so the emergency numbers are on the page itself - and never behind a sign-in.
st.markdown(f"<div class='av-safety'>In an emergency, call <b>911</b> or Campus Safety at "
            f"<b>{config.CAMPUS_SAFETY_PHONE}</b>. No sign-in needed.</div>", unsafe_allow_html=True)

with st.sidebar:
    if st.button("New conversation", width="stretch"):
        st.session_state.clear()
        st.rerun()
    st.divider()
    show_qr(width=150)

STEPS = ["Submitted", "Assigned", "In Progress", "Resolved"]


def ticket_card(t: dict) -> None:
    """The ticket as a card: what, where, how urgent, and where it stands - a progress tracker (done steps
    filled purple, the current step ringed in gold). Text is escaped: it can come from what a student typed."""
    e = lambda value: html.escape(str(value or ""))
    colour = {"emergency": "#B42318", "urgent": "#B54708"}.get(t["urgency"], "#4B2A7B")
    resolved = t["status"] == "Resolved"
    current = STEPS.index(t["status"]) if t["status"] in STEPS else 0
    steps = ""
    for i, step in enumerate(STEPS):
        state = "done" if i < current or resolved else "now" if i == current else ""
        steps += (f"<div class='tstep {state}'><span class='tdot'>{'✓' if state == 'done' else ''}</span>"
                  f"{step}</div>")
    extra = []
    if t.get("assigned_to"):
        extra.append(f"Assigned to {e(t['assigned_to'])}")
    if not resolved and t.get("due_at"):
        extra.append(f"Due by {datetime.fromisoformat(t['due_at']).strftime('%b %d')}")
    if t.get("student_feedback") == "fixed":
        extra.append("Confirmed fixed")
    elif t.get("student_feedback") == "not fixed":
        extra.append("Reopened")
    if (t.get("reports") or 1) > 1:
        extra.append(f"{t['reports']} reports")
    card = (f"<div class='tcard' style='border-left-color:{colour}'>"
            f"<div class='thead'><span class='tcode'>{e(t['code'])}</span>"
            f"<span class='chip' style='color:{colour}'>{e(t['urgency']).upper()}</span></div>"
            f"<div class='tissue'>{e(t['issue'])}</div>"
            f"<div class='twhere'>{e(t['building'])} · Room {e(t['room'])} · {e(t.get('category'))}</div>"
            f"<div class='tsteps'>{steps}</div>"
            + (f"<div class='textra'>{' · '.join(extra)}</div>" if extra else "") + "</div>")
    st.markdown(card, unsafe_allow_html=True)


# Show the conversation so far
AVATARS = {"assistant": ":material/apartment:", "user": ":material/person:"}
last = len(st.session_state.chat) - 1
for i, msg in enumerate(st.session_state.chat):
    with st.chat_message(msg["role"], avatar=AVATARS[msg["role"]]):
        st.markdown(plain(msg["content"]) if msg["role"] == "user" else msg["content"])
        if msg.get("voice"):
            st.caption("Voice message")
        if msg.get("ticket"):
            ticket_card(msg["ticket"])
        if msg.get("sources"):
            st.markdown(f"<div class='sources'>Source: {config.HANDBOOK_NAME}, page "
                        f"{', '.join(map(str, msg['sources']))}</div>", unsafe_allow_html=True)
        if msg.get("calls"):                     # on a phone, these dial the number
            with st.container(horizontal=True):
                for label, link in msg["calls"]:
                    st.link_button(label, link, type="primary")
        if i == last and msg.get("options"):
            # Quick replies under the latest answer: tapping one is the same as typing it
            choice = st.pills("Quick replies", msg["options"], key=f"options_{i}", format_func=plain,
                              label_visibility="collapsed")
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
    st.warning(mic_problem)

# ---------- Two doors into the same agent: voice and text ----------
# The student talks; the assistant always answers in writing.
st.session_state.setdefault("mic_round", 0)
recording = st.audio_input(
    "Prefer to talk? Record a voice message", key=f"mic_{st.session_state.mic_round}",
    help="First time: click Allow when your browser asks to use the microphone. If it says permission "
         "denied, click the icon left of the web address, set Microphone to Allow, then reload the page.")
typed = st.chat_input("Type your message")
st.markdown("<div class='av-foot'>Avila University Housing · Prototype by Avila AI students</div>",
            unsafe_allow_html=True)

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
    st.session_state.chat.append({"role": "user", "content": user_text, "voice": channel == "voice"})
    with st.spinner("Thinking..."):
        reply = agent.respond(user_text, st.session_state.agent_state, channel=channel)
    add_reply(reply)
    st.rerun()
