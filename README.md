# 🦅 Avila Housing Assistant

A free, 24/7 AI assistant for Avila University students living on campus. Students
**type or talk** to it in plain English (or any language), and it:

- **Answers housing questions** from the official 2026-27 Housing Handbook, citing the page
- **Creates maintenance tickets** by asking only for what's missing (building, room, issue)
- **Puts safety first:** the right number before anything else, as the handbook says: Campus Safety
  (816-985-6079) for smoke, sparks, flooding or alarms; 911 first for a real fire or someone hurt
- **Checks ticket status** ("what's happening with AV-1003?")
- **Tap instead of typing:** every reply has buttons for the next step, so a repair takes four taps

Housing staff get a **live dashboard** that flags overdue repairs using Avila's own
handbook deadlines (urgent: 2 days, regular: 2 weeks).

Built by Avila AI students. Total running cost for the prototype: **$0**.

---

## How it works

```mermaid
flowchart LR
    S[Student] -->|types| T[Text chat]
    S -->|speaks| W[Groq Whisper<br/>speech to text]
    W --> A
    T --> A[ANALYZE<br/>AI returns JSON:<br/>intent, language,<br/>keywords, ticket details]
    A --> D{Python decides}
    D -->|question| K[Search Housing Handbook<br/>BM25] --> Ans[Answer with page citation]
    D -->|maintenance| M[Ask for missing details] --> DB[(SQLite tickets)]
    D -->|emergency| E[Safety message first:<br/>Campus Safety, or 911 for fire] --> DB
    D -->|ticket status| DB
    DB --> Dash[Staff Dashboard<br/>live, overdue flags]
```

**The key idea:** the AI *understands* (messy language, any language), and plain Python
*decides* (search, ask, save). That keeps the agent predictable.

| File | Job |
|---|---|
| `app.py` | Front door: sets up the two pages |
| `views/student_chat.py` | Student screen: voice + text chat, ticket cards |
| `views/staff_dashboard.py` | Staff screen: live tickets, overdue flags, charts |
| `agent.py` | The brain: analyze, then act (5 intents) |
| `knowledge.py` / `ingest.py` | Handbook PDF -> chunks -> keyword search |
| `tickets.py` | SQLite database of tickets + handbook deadlines |
| `voice.py` | Speech in (Groq Whisper) + silent-mic detection. Replies are always written. |
| `llm.py` | The only file that talks to the AI (Groq, with a backup model) |
| `config.py` | Every setting: buildings, phone numbers, models, deadlines |
| `tests/test_flows.py` | Offline checks of the demo flows (double-click `test.bat`) |
| `BUILD_LOG.md` | How we built it, step by step: what, why, what broke |

---

## Run it on Windows

1. Get a free Groq API key at **console.groq.com** (no credit card).
2. Double-click **`setup.bat`** (installs everything + reads the handbook, 1-3 minutes).
3. Open **`.env`** in VS Code, paste your key after `GROQ_API_KEY=`, save.
4. Double-click **`run.bat`**. It checks everything, then opens the app in your browser.

Prefer the terminal? In VS Code's terminal (Command Prompt):
```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python ingest.py
python check_setup.py
streamlit run app.py
```

If the handbook download fails, open the handbook link from `config.py` in your browser,
save the PDF into `data/docs/`, and run `python ingest.py` again.

---

## Phones on demo day (secure link from this laptop)

Phones need an https link to use their microphone. Double-click **`run_online.bat`**: it checks
the setup, starts the app, gives it a free Cloudflare link (like `https://some-words.trycloudflare.com`,
no account needed) and opens the Staff Dashboard through it. The **QR code** in the dashboard's
sidebar points to that link, so the audience can scan it, and their tickets appear live on this
laptop's dashboard. Keep that window open; the link changes every time it starts.
(One-time install: `winget install Cloudflare.cloudflared`.)

## Demo script (Dec 9)

Open the **Student Assistant** on one screen and the **Staff Dashboard** on the other. On the dashboard, type the
staff password (`STAFF_PASSWORD` in `.env`), then in its sidebar click **🔄 Reset demo** -> **Yes, reset the demo**:
12 sample tickets with a history (AV-1001 to AV-1012) and one sample question. The blue "🧪 Sample data" note
says so on screen: tell the room the numbers are made up and a pilot would give real ones.

The demo rooms below have **no sample ticket**, so each repair is a new ticket (not "already reported").

1. **Question (no sign-in needed):** "Can my friend stay over this weekend?" -> answer + handbook page.
2. **Sign in:** click **Sign in** (top right) and tap the demo student **Maria Garcia · Thompson 1230**.
   "Repairs need a name so staff know who to contact. In the pilot this is the Avila Microsoft login."
3. **Voice repair:** tap the mic, say *"The heater in my room isn't working,"* tap stop.
   Tap **My room · Thompson Hall, room 1230** (her room, one tap). No heat is an **URGENT repair** (the handbook's
   2-day repairs), not an emergency. **Switch screens: the ticket is already on the dashboard, with Maria's name.
   Click it:** a window opens with her words, the deadline and the history. Set Assigned + Heating & AC, Save -
   her chat shows the update within seconds.
4. **Tap-only repair:** Report a repair -> Leak / plumbing -> My room · Thompson Hall, room 1230.
   No sentences to type, no waiting for the AI.
5. **Another language:** type *"Mi baño tiene una fuga en Wylie 1470"*. The answer comes
   back in Spanish; the ticket is saved in English for staff.
6. **Safety:** "There's smoke coming from an outlet in Buchanan 530" -> call Campus Safety first
   (911 if there are flames or someone is hurt), then an EMERGENCY ticket, with call buttons.
   A real fire ("There's a fire in my kitchen") gets 911 first. Point out: emergencies never need a sign-in.
7. **Dashboard:** point at the ⚠️ OVERDUE flags: "these are Avila's own deadlines from the handbook."
   Switch the view from **📋 Table** to **🗂️ Board**: every ticket as a card, in one column per step.
   Then the **How we're doing** row: average response time, average time to fix, how many were fixed on
   time, and how many students confirmed the fix. The chart shows requests per hall, open and resolved.
8. **Closing the loop:** keep the student chat open. On the dashboard, under **Update a ticket**, pick the
   leak ticket from step 4, set **Resolved** and **Assigned to: Plumbing**, click Save. Within 5 seconds the chat
   says "📬 Update: ... is now Resolved. Did that fix it?". Tap **✅ Yes**: the dashboard flag becomes
   **✅ Confirmed fixed** (turn on "Show resolved tickets"). Tapping **❌ No** reopens it instead.
9. **A person when it matters:** in the chat, tap **🙋 Talk to a person** and type a question. On the dashboard,
   under **🙋 Questions for a person**, type an answer and click **Send answer**: it appears in the chat.

**For the Q&A:** open the **ℹ️ How it works** page (third in the menu). It shows the flow, safety, privacy
and the pilot on one screen - point at it when the questions start.

**Before you present:** run `run.bat` 30 minutes early, test the mic in the room, and keep
a screen recording of the demo as a backup. In the browser, click the mic icon in the address
bar and make sure the laptop's own microphone is selected, not a headset or game controller.

---

## Deploy it online for free (Streamlit Community Cloud)

The repo already includes the handbook index (`data/knowledge.json`) and pinned library versions.

1. Push this repo to GitHub (a **private** repo is fine). `.env` is never uploaded.
2. Go to **share.streamlit.io**, sign in with GitHub, click **Create app**, pick the repo,
   branch `main`, main file `app.py`. Under **Advanced settings** choose **Python 3.12**.
3. In **Advanced settings -> Secrets**, paste: `GROQ_API_KEY = "your-key"` (never in the repo).
4. Deploy. In the app's **Share** settings, make it private and invite teammates by email,
   so strangers can't use up the free AI quota.
5. Free apps sleep after 12 hours without visitors, so open the link before the demo.

The cloud link is https, so the mic works on phones too (allow the microphone when asked).

Note: tickets on the free cloud are stored in a file that resets when the app restarts.
That's fine for a demo; a real Avila rollout would use a hosted database.

---

## Backups and failed emails

- **Reset demo saves a backup first**, in `data/backups/` (the newest 10 are kept; they never go to GitHub).
  To undo a reset: close the app, copy the backup you want over `data/tickets.db`, start the app again.
- **If an email to staff fails** (no internet, wrong Gmail app password), the ticket is still saved and on the
  dashboard, and a yellow warning names it. Fix the cause, then click **📧 Retry emails**.

## Privacy and safety

- Uses **public** Avila information only. No student records, grades or IDs (FERPA-aware by design).
- Demo tickets are fake. Free AI tiers may use what you send to improve their products, so
  never type real personal information during demos.
- The agent only answers from the handbook and says "I'm not sure" instead of inventing policies.
- API keys live in `.env`, which `.gitignore` keeps off GitHub.

---

## Time-travel through the build

Every step is a Git tag. Read `BUILD_LOG.md` alongside:

| Tag | Step |
|---|---|
| `v0.1-setup` | Project skeleton, config, secrets handling |
| `v0.2-knowledge` | Handbook PDF -> searchable chunks with page numbers |
| `v0.3-qa-chat` | Q&A agent + chat screen |
| `v0.4-tickets` | Maintenance tickets, emergencies, status checks |
| `v0.5-dashboard` | Live staff dashboard with overdue flags |
| `v0.6-voice` | Talk to it, hear it answer |
| `v0.7-polish` | Fixes after looking at it in a browser |
| `v1.0-demo` | Windows setup scripts, self-check, README |
| `v1.1-models` | Free gpt-oss models; checks which models the key can use |
| `v1.2-voice-fixes` | Silent-mic warning, repair safety net, written-only replies |
| `v1.3-safety-tiers` | Saved tests; Campus Safety first, 911 for real fires, no false alarms |
| `v1.4-click-first` | Buttons for every step, call buttons, shorter replies, mic fixes and logging |
| `v1.5-printed-pages` | Citations use the page numbers printed in the handbook |
| `v1.6-safe-json` | Retry broken AI answers, rule-based fallback, errors logged not shown |
| `v1.7-fast-failover` | Instant switch to a backup model when one runs out of free tokens |
| `v1.8-demo-ready` | Reset demo button, projector settings (light theme, no developer buttons), tidier table |
| `v1.9-cloud-ready` | Pinned versions, handbook index included, ready for a free cloud copy |
| `v1.10-phone-qr` | QR code to open the app on phones (works once the app is online) |
| `v1.11-laptop-link` | run_online.bat: secure link from this laptop for phones (Cloud copy froze) |
| `v1.12-ticket-emails` | Every new ticket is emailed to housing staff (settings in .env) |
| `v1.13-room-fixes` | Spoken room numbers accepted; repeating the room corrects the ticket |
| `v1.14-sturdy-link` | run_online.bat runs its own app, restarts it if it stops, link never freezes |
| `v1.15-staff-lock` | Staff Dashboard needs a password, so the audience can't reset the tickets |
| `v1.16-room-ranges` | Rooms must match their hall (Thompson 1100-1300, Wylie 1400-1600, Buchanan 400-600, Villa Ventura 200-300) |
| `v1.17-no-waiting` | Gas, ceiling leaks, no heat, doors that won't lock, lockouts: escalated, never queued |
| `v1.18-closed-loop` | Submitted -> Assigned -> In Progress -> Resolved; the student's chat updates by itself and asks "Did that fix it?" |
| `v1.19-summary` | "How we're doing": response time, time to fix, fixed on time, confirmed; requests by building |
| `v1.20-no-duplicates` | The same problem reported twice joins the open ticket ("2 reports") instead of a second one |
| `v1.21-talk-to-a-person` | "Talk to a person": the question goes to staff (Q-1001), their answer appears in the chat |
| `v1.22-safety-nets` | Failed staff emails show on the dashboard with a Retry button; Reset demo backs up first |
| `v1.23-sign-in` | Students sign in (name + Avila email, demo students) to report repairs; Sample data label |
| `v1.24-tracker` | Ticket cards show a progress tracker (Submitted -> Assigned -> In Progress -> Resolved); trust badges |
| `v1.25-board` | Dashboard Board view, card tiles and LIVE marker; new "How it works" page |
| `v1.26-privacy` | Students can only look up their own tickets; the same answer for any other number |
| `v1.27-classic` | Calm, professional first page: university header, no emoji, sign-in at the top right |
| `v1.28-name` | The name up front: "Avila University · Housing & Maintenance Assistant"; fewer distractions |
| `v1.29-staff-tool` | No heat = urgent (not emergency); click a ticket on the dashboard to manage it; no emoji |
| `v1.30-villas` | Villa Ventura rooms 100-361 (real rooms like 150 were refused); "AC" no longer shows as "aC" |

```
git checkout v0.3-qa-chat          # see the app as it was at that step
git diff v0.3-qa-chat v0.4-tickets # see exactly what one step added
git checkout main                  # back to the latest
```

## What's next (the agency roadmap)

Admissions assistant · International student assistant · Financial aid FAQ ·
real phone line (call-in voice agent) · Kansas City small-business receptionists.
