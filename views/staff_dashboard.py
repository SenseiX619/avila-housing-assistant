"""
views/staff_dashboard.py - what Residential Life staff and GAs see.

Design (Dec 8): a working tool, not a poster. Click any ticket (a table row, or Open on a board card) and a
ticket panel opens with everything about it and the actions: status, team, save. The live parts refresh every
5 seconds so a new ticket shows up by itself - but the refresh PAUSES while a ticket is open, and the filters
sit outside it, so nothing redraws under the mouse. No emoji: words and colour, like the student page.
"""

import hmac
import html
from datetime import datetime

import pandas as pd
import streamlit as st

import config
import notify
from phone_link import show_qr
from tickets import STATUSES, TicketStore, nice_hours, summary

store = TicketStore()
# Chart colours: Avila purple (open) and a darker Avila gold (resolved). Checked with the dataviz skill's
# validate_palette.py: colour-blind safe, distinct, and at least 3:1 against the white page.
OPEN_COLOR, RESOLVED_COLOR = "#6B3FA0", "#B8860B"
NOBODY = "Nobody yet"
FLAG_COLORS = {"Emergency": "#B42318", "Overdue": "#B42318", "Reopened": "#B54708", "Urgent": "#B54708",
               "On track": "#4B2A7B", "Resolved": "#067647", "Confirmed fixed": "#067647"}

st.markdown("""<style>
  [data-testid="stMainBlockContainer"] {padding-top: 2.2rem;}
  .av-head {display: flex; align-items: center; gap: 14px;}
  .av-mark {width: 44px; height: 44px; border-radius: 10px; background: #4B2A7B; color: #fff; flex: none;
            display: flex; align-items: center; justify-content: center;
            font: 600 1.55rem/1 Georgia, 'Times New Roman', serif; box-shadow: inset 0 -3px 0 #C9A227;}
  .av-uni {font-size: .7rem; letter-spacing: .22em; color: #6E6280; font-weight: 600;}
  .av-name {font: 400 1.38rem/1.2 Georgia, 'Times New Roman', serif; color: #1F1530;}
  .av-rule {height: 1px; background: #ECE8F1; margin: 14px 0 18px;}
  .note {border-radius: 8px; padding: 10px 14px; margin: 0 0 10px; font-size: .92rem; border: 1px solid;}
  .note b {font-weight: 700;}
  .note.red {background: #FEF3F2; border-color: #FECDCA; color: #7A271A;}
  .note.amber {background: #FFFAEB; border-color: #FEDF89; color: #7A2E0E;}
  .note.blue {background: #F4EFFA; border-color: #E3DDEC; color: #4B2A7B;}
  [data-testid="stMetric"] {background: #fff; border: 1px solid #E7E2EE; border-radius: 10px; padding: 10px 14px 8px;}
  [data-testid="stMetricLabel"] p {color: #6E6280;}
  .sect {font: 400 1.2rem/1.3 Georgia, 'Times New Roman', serif; color: #1F1530; margin: 18px 0 6px;}
  .muted {color: #6E6280; font-size: .85rem;}
  .flag {font-size: .7rem; font-weight: 700; letter-spacing: .06em; text-transform: uppercase;
         border: 1px solid currentColor; border-radius: 4px; padding: 1px 7px; white-space: nowrap;}
  .bhead {font-weight: 700; color: #1F1530; margin-bottom: 4px;}
  .bhead span {color: #6E6280; font-weight: 600; margin-left: 6px;}
  .bcode {font-weight: 700; color: #1F1530;}
  .tp-issue {font: 400 1.5rem/1.25 Georgia, 'Times New Roman', serif; color: #1F1530; margin: 4px 0 2px;}
  .tp-row {display: flex; gap: 10px; padding: 6px 0; border-bottom: 1px solid #F1EEF5; font-size: .9rem;}
  .tp-row span:first-child {color: #6E6280; width: 120px; flex: none;}
  .tp-quote {background: #F8F6FB; border-radius: 8px; padding: 10px 14px; color: #1F1530; font-size: .92rem;}
  .tl {display: flex; gap: 6px; flex-wrap: wrap; margin-top: 6px;}
  .tl div {background: #F8F6FB; border-radius: 6px; padding: 6px 10px; font-size: .8rem; color: #6E6280;}
  .tl div b {display: block; color: #1F1530; font-size: .82rem;}
</style>""", unsafe_allow_html=True)


def header(subtitle: str = "Housing &amp; Maintenance · Staff") -> None:
    st.markdown(f"<div class='av-head'><div class='av-mark'>A</div><div><div class='av-uni'>AVILA UNIVERSITY</div>"
                f"<div class='av-name'>{subtitle}</div></div></div><div class='av-rule'></div>",
                unsafe_allow_html=True)


def staff_signed_in() -> bool:
    """Staff only: this page can change or wipe every ticket, and the QR code puts the app on the
    audience's phones. Asks for STAFF_PASSWORD once per browser tab. No password set -> open, with a warning."""
    if not config.STAFF_PASSWORD:
        st.sidebar.caption("No staff password set: anyone with the link can open this page. "
                           "Add STAFF_PASSWORD to .env.")
        return True
    if st.session_state.get("staff_ok"):
        return True
    with st.form("staff_login"):
        typed = st.text_input("Staff password", type="password")
        if st.form_submit_button("Open the dashboard", type="primary"):
            # compare_digest: checks the whole password, so timing can't give away how much was right
            if hmac.compare_digest(typed.encode(), config.STAFF_PASSWORD.encode()):
                st.session_state.staff_ok = True
                st.rerun()
            st.error("Wrong password.")
    return False


header()
if not staff_signed_in():
    st.stop()                                # nothing below (tickets, Reset demo, status changes) is shown

st.session_state.setdefault("open_ticket", None)
st.session_state.setdefault("table_gen", 0)        # a new table key clears its row selection

with st.sidebar:
    show_qr(width=200)                       # the audience scans this on the projector
    st.divider()
    st.caption("DEMO TOOLS")
    # Two clicks on purpose (open, then confirm), so a stray click on stage can't wipe the board.
    with st.popover("Reset demo", width="stretch"):
        st.write("Deletes **all** tickets, numbers them from AV-1001 again, "
                 "and loads 12 clearly-fake sample tickets with a history (some fixed, one reopened). "
                 "A backup copy of everything is saved first, in data/backups.")
        if st.button("Yes, reset the demo", type="primary", width="stretch"):
            saved = store.reset_demo()
            st.session_state.reset_done = (len(store.all()), saved.name)
            st.session_state.open_ticket = None
            st.rerun()
        if st.button("Delete all tickets (no samples)", width="stretch"):
            store.reset_demo()
            store.clear()
            st.session_state.open_ticket = None
            st.rerun()
    if reset := st.session_state.pop("reset_done", None):
        count, backup_name = reset
        st.success(f"Demo reset: {count} sample tickets. The next new ticket is AV-{1001 + count}. "
                   f"Backup saved: data/backups/{backup_name}")
    if not notify.is_configured():
        st.caption("Emails to staff are off (no email settings in .env). Tickets still save and show here.")


def badge(t: dict) -> str:
    """The ticket's state in one or two words (shown in colour AND words, never colour alone)."""
    if t["status"] == "Resolved":
        return "Confirmed fixed" if t["student_feedback"] == "fixed" else "Resolved"
    if t["overdue"]:
        return "Overdue"
    if t["student_feedback"] == "not fixed":
        return "Reopened"                    # staff said fixed, the student said it isn't
    if t["urgency"] == "emergency":
        return "Emergency"
    return "Urgent" if t["urgency"] == "urgent" else "On track"


def flag_html(t: dict) -> str:
    word = badge(t)
    return f"<span class='flag' style='color:{FLAG_COLORS[word]}'>{word}</span>"


def note(kind: str, body: str) -> None:
    st.markdown(f"<div class='note {kind}'>{body}</div>", unsafe_allow_html=True)


def when(iso: str | None) -> str:
    return datetime.fromisoformat(iso).strftime("%b %d, %I:%M %p") if iso else "-"


def open_ticket(code: str) -> None:
    st.session_state.open_ticket = code
    st.rerun()


def plain_reason(status: str) -> str:
    """'failed: gaierror: [Errno 11001] getaddrinfo failed' -> 'no internet connection'."""
    text = status.lower()
    if "getaddrinfo" in text or "network is unreachable" in text or "no internet" in text:
        return "no internet connection"
    if "authentication" in text or "username and password" in text:
        return "Gmail rejected the email login - check SMTP_APP_PASSWORD in .env"
    if "timed out" in text or "timeout" in text:
        return "the email server didn't answer in time"
    return status.removeprefix("failed: ")[:120]


def email_problems() -> None:
    """A ticket whose email to staff failed is still saved and on this board - but nobody got the email.
    Say so, and offer to send them again."""
    failed_tickets, failed_questions = store.failed_emails()
    codes = [t["code"] for t in failed_tickets] + [h["code"] for h in failed_questions]
    if not codes:
        return
    reason = plain_reason((failed_tickets or failed_questions)[0]["email_status"])
    left, right = st.columns([4, 1], vertical_alignment="center")
    with left:
        note("amber", f"<b>The email to staff failed for {', '.join(codes)}.</b> They're saved here, but nobody was "
                      f"emailed ({html.escape(reason)}). Check the internet and the email settings in .env, then retry.")
    if right.button("Retry emails", key="retry_emails", width="stretch"):
        for ticket in failed_tickets:
            store.record_email(ticket["code"], "retrying")          # off the warning until the result comes back
            notify.send_ticket_email(ticket, update="Resent after a failed email",
                                     on_done=lambda result, code=ticket["code"]: store.record_email(code, result))
        for question in failed_questions:
            store.record_email(question["code"], "retrying")
            notify.send_handoff_email(question,
                                      on_done=lambda result, code=question["code"]: store.record_email(code, result))
        st.toast(f"Sending {len(codes)} email{'s' if len(codes) > 1 else ''} again...")


# ---------------------------------------------------------------- live: alerts and numbers (always refreshing)
@st.fragment(run_every=5)
def live_summary() -> None:
    tickets = store.all()
    open_tickets = [t for t in tickets if t["status"] != "Resolved"]
    for t in [t for t in open_tickets if t["urgency"] == "emergency"]:
        note("red", f"<b>EMERGENCY {html.escape(t['code'])}</b> &nbsp;·&nbsp; {html.escape(t['issue'])} &nbsp;·&nbsp; "
                    f"{html.escape(t['building'])}, room {html.escape(str(t['room']))}")
    waiting = store.handoffs(waiting_only=True)
    if waiting:
        note("amber", f"<b>{len(waiting)} student{'s' if len(waiting) > 1 else ''} waiting for a person</b> - "
                      f"answer below, under Questions for a person.")
    email_problems()

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Open tickets", len(open_tickets))
    c2.metric("Urgent / emergency", sum(t["urgency"] in ("urgent", "emergency") for t in open_tickets))
    c3.metric("Overdue", sum(t["overdue"] for t in open_tickets))
    c4.metric("Resolved", len(tickets) - len(open_tickets))

    # Honesty on the projector: sample tickets (Reset demo) are made up, and so are the numbers they make.
    samples = sum(t["channel"] == "sample" for t in tickets)
    if samples:
        note("blue", f"<b>Sample data:</b> {samples} of these tickets are made up for this demo (\"Via: Sample\"), "
                     f"and so are the numbers they produce. A pilot would give real ones.")
    if not tickets:
        note("blue", "No tickets yet. Report a repair in the chat, or use Reset demo in the sidebar for sample tickets.")
        return
    s = summary(tickets)
    st.markdown("<div class='sect'>How we're doing</div><div class='muted'>All tickets, timed from the moment the "
                "student reported it" + (" · includes sample tickets" if samples else "") + "</div>",
                unsafe_allow_html=True)
    d1, d2, d3, d4 = st.columns(4)
    d1.metric("Avg response time", nice_hours(s["avg_assign_hours"]),
              help="From the student's report until a team was assigned")
    d2.metric("Avg time to fix", nice_hours(s["avg_fix_hours"]),
              help="From the student's report until staff marked it resolved")
    d3.metric("Fixed on time", f"{s['on_time']} of {s['resolved']}" if s["resolved"] else "-",
              help="Resolved within the Housing Handbook deadline: 2 days urgent/emergency, 2 weeks regular")
    d4.metric("Confirmed by students", f"{s['confirmed']} of {s['resolved']}" if s["resolved"] else "-",
              help="Resolved tickets where the student answered 'Yes, it's fixed' in the chat")


live_summary()

# ---------------------------------------------------------------- the ticket list (controls OUTSIDE the refresh)
st.markdown("<div class='sect'>Tickets</div>", unsafe_allow_html=True)
f1, f2, f3 = st.columns([3, 1.4, 1.6], vertical_alignment="bottom")
f1.multiselect("Filter by building", config.BUILDINGS, key="bfilter", placeholder="All buildings")
f2.toggle("Show resolved", value=False, key="resolved")
f3.segmented_control("View", ["Table", "Board"], default="Table", key="view", label_visibility="collapsed")


def ticket_table(rows: list[dict]) -> None:
    table = pd.DataFrame([{
        "Ticket": t["code"],
        "Flag": badge(t),
        "Issue": t["issue"] + (f" · {t['reports']} reports" if (t["reports"] or 1) > 1 else ""),
        "Where": f"{t['building']} {t['room']}",
        "Student": t["student_name"] or ("Sample" if t["channel"] == "sample" else "Guest"),
        "Status": t["status"] + (f" · {t['assigned_to']}" if t["assigned_to"] else ""),
        "Due by": datetime.fromisoformat(t["due_at"]).strftime("%b %d"),
        "Via": t["channel"].title(),
    } for t in rows])
    styled = table.style.map(lambda word: f"color: {FLAG_COLORS.get(word, '#1F1530')}; font-weight: 600",
                             subset=["Flag"])
    st.caption("Click a ticket to open it.")
    event = st.dataframe(
        styled, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
        key=f"tickets_{st.session_state.table_gen}",
        column_config={"Ticket": st.column_config.TextColumn(width=75),
                       "Flag": st.column_config.TextColumn(width=100),
                       "Issue": st.column_config.TextColumn(width=210),
                       "Where": st.column_config.TextColumn(width=135),
                       "Student": st.column_config.TextColumn(width=110),
                       "Due by": st.column_config.TextColumn(width=65)})
    # The selection stays on the row after the page reruns, so only act when it points at a NEW ticket.
    if event.selection.rows and rows[event.selection.rows[0]]["code"] != st.session_state.open_ticket:
        open_ticket(rows[event.selection.rows[0]]["code"])


def board(tickets: list[dict]) -> None:
    """The pipeline: one column per status, each ticket a card with an Open button."""
    for column, status in zip(st.columns(len(STATUSES)), STATUSES):
        here = [t for t in tickets if t["status"] == status]
        column.markdown(f"<div class='bhead'>{status}<span>{len(here)}</span></div>", unsafe_allow_html=True)
        for t in here[:6]:
            with column.container(border=True):
                st.markdown(f"<span class='bcode'>{html.escape(t['code'])}</span> &nbsp;{flag_html(t)}<br>"
                            f"{html.escape(t['issue'])}<br><span class='muted'>{html.escape(t['building'])} "
                            f"{html.escape(str(t['room']))}"
                            f"{' · ' + html.escape(t['assigned_to']) if t['assigned_to'] else ''}</span>",
                            unsafe_allow_html=True)
                if st.button("Open", key=f"open_{t['code']}", type="tertiary"):
                    open_ticket(t["code"])
        if len(here) > 6:
            column.caption(f"+ {len(here) - 6} more (switch to Table to see them)")


# Live list: refreshes every 5 s - except while a ticket is open (then nothing moves under the mouse).
@st.fragment(run_every=None if st.session_state.open_ticket else 5)
def live_list() -> None:
    tickets = store.all()
    buildings = st.session_state.get("bfilter") or []
    in_buildings = [t for t in tickets if not buildings or t["building"] in buildings]
    if not tickets:
        return
    if st.session_state.get("view") == "Board":
        board(in_buildings)                   # the whole pipeline at a glance (resolved column included)
    else:
        shown = [t for t in in_buildings if st.session_state.get("resolved") or t["status"] != "Resolved"]
        if shown:
            ticket_table(shown)
        else:
            st.caption("No open tickets for this filter.")
    paused = " · paused while a ticket is open" if st.session_state.open_ticket else ""
    st.caption(f"Live · updated {datetime.now().strftime('%I:%M:%S %p')}{paused}")


live_list()


# ---------------------------------------------------------------- the ticket window (when a ticket is open)
def close_ticket() -> None:
    st.session_state.open_ticket = None
    st.session_state.table_gen += 1                  # a new table key clears its row selection


def ticket_panel(code: str) -> None:
    """Opens as a window over the page, so it's seen wherever the click was (table or board).
    The X, Esc or a click outside closes it (close_ticket), and so does the Close button."""
    t = store.get(code)
    if not t:
        close_ticket()
        return
    st.dialog(f"Ticket {code}", width="large", on_dismiss=close_ticket)(ticket_body)(t)


def ticket_body(t: dict) -> None:
    code = t["code"]
    with st.container():
        st.markdown(f"{flag_html(t)} &nbsp;<span class='muted'>{t['urgency'].title()} · {t['status']}</span>",
                    unsafe_allow_html=True)
        st.markdown(f"<div class='tp-issue'>{html.escape(t['issue'])}</div><div class='muted'>"
                    f"{html.escape(t['building'])} · Room {html.escape(str(t['room']))} · "
                    f"{html.escape(t['category'] or 'Other')}</div>", unsafe_allow_html=True)

        info, manage = st.columns([3, 2], gap="large")
        with info:
            reporter = (f"{t['student_name']} ({t['student_email']})" if t["student_name"]
                        else "Sample data" if t["channel"] == "sample" else "Guest (not signed in)")
            rows = [("Reported by", reporter), ("Reported", when(t["created_at"])),
                    ("Due by", datetime.fromisoformat(t["due_at"]).strftime("%b %d")
                     + (" - overdue" if t["overdue"] else "")),
                    ("Reports", f"{t['reports'] or 1} student(s)"),
                    ("Via", f"{t['channel'].title()} · {t['language']}"),
                    ("Email to staff", (t["email_status"] or "email off").capitalize())]
            st.markdown("".join(f"<div class='tp-row'><span>{k}</span><span>{html.escape(str(v))}</span></div>"
                                for k, v in rows), unsafe_allow_html=True)
            if t["student_message"]:
                st.markdown(f"<div class='sect' style='font-size:1rem'>The student's own words</div>"
                            f"<div class='tp-quote'>{html.escape(t['student_message'])}</div>", unsafe_allow_html=True)
            steps = [("Reported", when(t["created_at"])), ("Assigned", when(t["assigned_at"])),
                     ("Resolved", when(t["resolved_at"])),
                     ("Student", {"fixed": "Confirmed fixed", "not fixed": "Said not fixed"}.get(
                         t["student_feedback"], "-"))]
            st.markdown("<div class='tl'>" + "".join(f"<div><b>{k}</b>{v}</div>" for k, v in steps) + "</div>",
                        unsafe_allow_html=True)
        with manage:
            st.markdown("<div class='sect' style='margin-top:0'>Update</div>", unsafe_allow_html=True)
            new_status = st.selectbox("Status", STATUSES, key=f"status_{code}",
                                      index=STATUSES.index(t["status"]) if t["status"] in STATUSES else 0)
            people = [NOBODY, *config.ASSIGNEES]
            assignee = st.selectbox("Assigned to", people, key=f"team_{code}",
                                    index=people.index(t["assigned_to"]) if t["assigned_to"] in people else 0)
            if st.button("Save changes", type="primary", width="stretch", key=f"save_{code}"):
                store.update_status(code, new_status, assigned_to="" if assignee == NOBODY else assignee)
                st.session_state.saved = (f"Saved: {code} is now {new_status}"
                                          + (f", assigned to {assignee}." if assignee != NOBODY else ".")
                                          + " If the student's chat is open, they see it within seconds.")
                st.rerun()
            if saved := st.session_state.pop("saved", None):
                st.success(saved)
            if st.button("Close", key="close_ticket", width="stretch"):
                close_ticket()
                st.rerun()
            st.caption("The live list waits while a ticket is open, so nothing moves under the mouse.")


if st.session_state.open_ticket:
    ticket_panel(st.session_state.open_ticket)

# ---------------------------------------------------------------- questions for a person
st.markdown("<div class='sect'>Questions for a person</div>", unsafe_allow_html=True)
# Students who tapped "Talk to a person". The answer typed here appears in that student's chat by itself.
waiting = store.handoffs(waiting_only=True)
if not waiting:
    st.caption("No students are waiting for a person right now.")
for h in waiting:
    with st.container(border=True):
        st.markdown(f"<span class='bcode'>{html.escape(h['code'])}</span> &nbsp;<span class='muted'>asked "
                    f"{when(h['created_at'])} · {html.escape(h['language'] or 'English')}</span>"
                    f"<div class='tp-quote' style='margin-top:6px'>{html.escape(h['question'])}</div>",
                    unsafe_allow_html=True)
        answer = st.text_area("Your answer (it appears in the student's chat)", key=f"answer_{h['code']}")
        if st.button("Send answer", type="primary", key=f"send_{h['code']}"):
            if answer.strip():
                store.answer_handoff(h["code"], answer)
                st.session_state.answer_sent = (f"Answer sent for {h['code']}. If the student's chat is open, "
                                                f"they see it there.")
                st.rerun()
            st.warning("Type an answer first.")
if sent := st.session_state.pop("answer_sent", None):
    st.success(sent)

# ---------------------------------------------------------------- charts
all_tickets = store.all()
if all_tickets:
    st.markdown("<div class='sect'>Where the requests come from</div>", unsafe_allow_html=True)
    left, right = st.columns(2)
    with left:
        # Every request, open and resolved, per hall: which building keeps having problems.
        st.caption("Requests by building · open and resolved")
        places = config.BUILDINGS + sorted({t["building"] for t in all_tickets} - set(config.BUILDINGS))
        by_building = pd.DataFrame({
            "Open": [sum(t["building"] == b and t["status"] != "Resolved" for t in all_tickets) for b in places],
            "Resolved": [sum(t["building"] == b and t["status"] == "Resolved" for t in all_tickets) for b in places],
        }, index=places)
        st.bar_chart(by_building, color=[OPEN_COLOR, RESOLVED_COLOR], horizontal=True, stack=True,
                     x_label="", y_label="Requests")  # horizontal: Streamlit swaps the two labels
    open_now = [t for t in all_tickets if t["status"] != "Resolved"]
    if open_now:
        with right:
            st.caption("Open tickets by category")
            by_category = pd.Series([t["category"] for t in open_now]).value_counts()
            st.bar_chart(by_category, color=OPEN_COLOR, horizontal=True, x_label="", y_label="Open tickets")
