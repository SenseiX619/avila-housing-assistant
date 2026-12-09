"""
tests/test_flows.py - offline checks for the 5 demo flows. No internet, no Groq key.

Run from the project folder:
    python -m unittest discover -s tests -v        (or double-click test.bat)

How it stays offline and safe:
- FAKE_LLM=1 swaps the real AI for fake_llm.py (a simple rule-based stand-in).
- Every test uses a temporary database and log, so your real tickets
  (data/tickets.db) and data/conversation_log.jsonl are never touched.
- Some tests replace the AI's analysis with a fixed one ("the AI said X") to check
  that Python makes the right decision anyway - that's how we test the safety nets.
"""

import io
import logging
import math
import os
import shutil
import struct
import sys
import tempfile
import unittest
import warnings
import wave
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["FAKE_LLM"] = "1"                     # set BEFORE config is imported

import config                                    # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="avila-tests-"))
config.DB_FILE = TMP / "tickets.db"              # set BEFORE tickets.py is imported
config.TICKET_EMAIL_TO = config.SMTP_USER = config.SMTP_APP_PASSWORD = ""   # tests never send real email
config.STAFF_PASSWORD = ""                       # dashboard open in tests; the lock tests set their own password

import agent                                     # noqa: E402
import llm                                       # noqa: E402
import notify                                    # noqa: E402
import voice                                     # noqa: E402
from knowledge import Retriever                  # noqa: E402
from streamlit.testing.v1 import AppTest         # noqa: E402
from tickets import TicketStore                  # noqa: E402

agent.LOG_FILE = TMP / "conversation_log.jsonl"


def setUpModule():
    # Hide two harmless notes from Streamlit so real failures stand out: a pandas deprecation
    # notice from its chart code, and "missing ScriptRunContext" from running pages in a test.
    # (Done here, not at the top, because the test runner resets warning filters when it starts.)
    warnings.filterwarnings("ignore", message="The inplace keyword")
    logging.getLogger("streamlit.runtime.scriptrunner_utils.script_run_context").addFilter(
        lambda record: "missing ScriptRunContext" not in record.getMessage())


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)       # delete the temporary database and log


def signed_in(name="Test Student", email="test.student@avila.edu") -> dict:
    """A chat where this (made-up) student has signed in. Repairs need it; questions and emergencies don't."""
    return {"student": {"name": name, "email": email, "home": None}}


def ai_said(intent, language="English", ticket_id=None, **ticket):
    """A fixed ANALYZE result, so we can check what Python does with it."""
    return {"language": language, "intent": intent, "search_query": "", "ticket": ticket,
            "ticket_id": ticket_id, "cancel": False}


def wav(volume: float, seconds: float = 1.0, silence_before: float = 0.0) -> bytes:
    """A 16-bit test recording like the mic sends: optional silence, then a tone (volume 0 = silence)."""
    rate = 16000
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\0\0" * int(silence_before * rate) + b"".join(
            struct.pack("<h", int(volume * 32767 * math.sin(i / 8))) for i in range(int(seconds * rate))))
    return buf.getvalue()


class AgentFlows(unittest.TestCase):
    """The brain on its own: message in, reply (and maybe a ticket) out."""

    def setUp(self):
        self.store = TicketStore()
        self.store.clear()
        self.agent = agent.HousingAgent(Retriever(config.KNOWLEDGE_FILE), self.store)
        self.state = signed_in()                 # one student's conversation memory (signed in)

    def say(self, message, channel="text"):
        return self.agent.respond(message, self.state, channel=channel)

    def test_a_handbook_question_cites_a_page(self):
        """(a) 'Can my friend stay over this weekend?' -> handbook answer with a page citation"""
        self.assertTrue(self.agent.retriever.ready, "Handbook not loaded - run: python ingest.py")
        reply = self.say("Can my friend stay over this weekend?")
        self.assertEqual(reply.kind, "answer")
        self.assertIn("(Handbook p.", reply.text)
        self.assertTrue(reply.sources, "the answer should list its handbook pages")

    def test_a_citations_use_the_printed_page_number(self):
        """(a) the Lockouts section is printed as p. 14 (PDF page 15): we cite 14, what students see"""
        lockouts = [c for c in self.agent.retriever.chunks if "LOCKOUTS" in c["text"]]
        self.assertTrue(lockouts, "Handbook not loaded - run: python ingest.py")
        self.assertEqual((lockouts[0]["page"], lockouts[0]["pdf_page"]), (14, 15))

    def test_a_sources_list_only_the_pages_the_answer_cites(self):
        """(a) the 'Sources' line shows the pages the answer cites, not every page we searched"""
        with mock.patch("llm.chat_json", return_value=ai_said("question")), \
             mock.patch("llm.chat", return_value="A lockout costs $25 after the third time (Handbook p. 14)."):
            reply = self.say("I got locked out of my room. Is there a fee?")
        self.assertEqual(reply.sources, [14])

    def test_b_voice_repair_asks_for_details_then_creates_ticket(self):
        """(b) mic: 'My heater isn't working' -> asks hall + room -> ticket saved as Voice"""
        first = self.say("My heater isn't working", channel="voice")
        self.assertEqual(first.kind, "ask_details")
        self.assertIn("Tap your hall", first.text)
        self.assertEqual(first.options, config.BUILDINGS)

        second = self.say("Thompson 1214", channel="voice")
        self.assertEqual(second.kind, "ticket")
        self.assertEqual((second.ticket["building"], second.ticket["room"]), ("Thompson Hall", "1214"))
        self.assertEqual(second.ticket["channel"], "voice")
        self.assertEqual([t["code"] for t in self.store.all()], [second.ticket["code"]])

    def test_b_tap_through_a_repair_without_any_ai_call(self):
        """(b) tap 'Report a repair' -> 'No heat' -> 'Thompson Hall' -> type 1214: EMERGENCY repair, zero AI calls"""
        no_ai = mock.Mock(side_effect=AssertionError("a tapped button must not call the AI"))
        with mock.patch("llm.chat_json", no_ai), mock.patch("llm.chat", no_ai):
            self.assertIn("🔥 No heat", self.say(agent.REPAIR).options)
            self.assertEqual(self.say("🔥 No heat").options, config.BUILDINGS)
            self.assertIn("room number", self.say("Thompson Hall").text)
            done = self.say("1214")
        self.assertEqual(done.kind, "ticket")
        t = done.ticket
        self.assertEqual((t["category"], t["urgency"], t["building"], t["room"]),
                         ("Heating/AC", "urgent", "Thompson Hall", "1214"))
        self.assertIn(agent.MY_TICKET, done.options)

    def test_main_menu_buttons(self):
        """the main buttons: question -> example questions, my ticket -> asks the number, emergency -> call buttons"""
        self.assertEqual(self.say(agent.QUESTION).options, agent.EXAMPLE_QUESTIONS)
        self.assertIn("ticket number", self.say(agent.MY_TICKET).text)
        emergency = self.say(agent.EMERGENCY)
        self.assertEqual(emergency.calls, [agent.CALL_911, agent.CALL_SAFETY])
        self.assertEqual(agent.CALL_SAFETY[1], "tel:+18169856079")

    def test_b_repair_net_catches_ai_calling_it_smalltalk(self):
        """(b) safety net: the AI says 'smalltalk' for a repair -> still becomes a repair"""
        with mock.patch("llm.chat_json", return_value=ai_said("smalltalk")):
            reply = self.say("hey, my heater isn't working", channel="voice")
        self.assertEqual(reply.kind, "ask_details")
        self.assertNotIn(agent.GREETING, reply.text)

    def test_b_repair_net_understands_phone_apostrophes(self):
        """(b) phones type a curly apostrophe ("isn’t"): the repair net still recognises it"""
        self.assertTrue(agent.REPAIR_PATTERN.search("My heater isn’t working"))
        self.assertTrue(agent.REPAIR_PATTERN.search("The door won’t lock"))

    def test_c_spanish_reply_english_ticket(self):
        """(c) Spanish repair -> reply translated to Spanish, ticket saved in English"""
        analysis = ai_said("maintenance", language="Spanish", building="Wylie Hall", room="1408",
                           issue="Bathroom leak", category="Plumbing", urgency="urgent")
        with mock.patch("llm.chat_json", return_value=analysis):
            reply = self.say("Mi baño tiene una fuga en Wylie 1408")
        self.assertEqual(reply.kind, "ticket")
        self.assertTrue(reply.text.startswith("[FAKE TRANSLATION]"), "reply should be translated")
        self.assertEqual(reply.ticket["issue"], "Bathroom leak")
        self.assertEqual(reply.ticket["language"], "Spanish")
        self.assertEqual(reply.ticket["urgency"], "urgent")

    def test_d_smoke_calls_campus_safety_first(self):
        """(d) smoke from an outlet -> Campus Safety first, 911 as the backup, then the emergency ticket"""
        reply = self.say("There's smoke coming from an outlet in Buchanan 502")
        self.assertEqual(reply.kind, "emergency")
        self.assertEqual(reply.ticket["urgency"], "emergency")
        self.assertEqual((reply.ticket["building"], reply.ticket["room"]), ("Buchanan Hall", "502"))
        self.assertLess(reply.text.index(config.CAMPUS_SAFETY_PHONE), reply.text.index("911"))
        self.assertLess(reply.text.index("911"), reply.text.index(reply.ticket["code"]))
        self.assertEqual(reply.calls, [agent.CALL_SAFETY, agent.CALL_911])

    def test_d_real_fire_calls_911_first(self):
        """(d) a real fire -> 911 first, then Campus Safety, then the emergency ticket"""
        reply = self.say("There's a fire in Buchanan 502!")
        self.assertEqual(reply.kind, "emergency")
        self.assertLess(reply.text.index("911"), reply.text.index(config.CAMPUS_SAFETY_PHONE))
        self.assertLess(reply.text.index(config.CAMPUS_SAFETY_PHONE), reply.text.index(reply.ticket["code"]))
        self.assertEqual(reply.calls, [agent.CALL_911, agent.CALL_SAFETY])

    def test_d_fire_alarm_says_leave_the_building_first(self):
        """(d) fire alarm going off -> leave the building first, then Campus Safety, 911 as the backup"""
        reply = self.say("The fire alarm is going off in Wylie")
        self.assertEqual(reply.kind, "emergency")
        self.assertLess(reply.text.index("leave the building"), reply.text.index(config.CAMPUS_SAFETY_PHONE))
        self.assertLess(reply.text.index(config.CAMPUS_SAFETY_PHONE), reply.text.index("911"))

    def test_d_spanish_fire_calls_911_first(self):
        """(d) a fire reported in Spanish -> 911 first (read from the AI's English summary)"""
        analysis = ai_said("emergency", language="Spanish", building="Wylie Hall", room="1408",
                           issue="Fire in the room", urgency="emergency")
        with mock.patch("llm.chat_json", return_value=analysis):
            reply = self.say("¡Hay un incendio en mi cuarto! Wylie 1408")
        self.assertLess(reply.text.index("911"), reply.text.index(config.CAMPUS_SAFETY_PHONE))

    def test_d_rules_question_about_smoking_is_not_an_emergency(self):
        """(d) 'Can I smoke in my room?' -> safety reminder first, then a normal handbook answer"""
        with mock.patch("llm.chat_json", return_value=ai_said("question")):
            reply = self.say("Can I smoke in my room?")
        self.assertEqual(reply.kind, "answer")
        self.assertTrue(reply.text.startswith(agent.SAFETY_REMINDER))
        self.assertFalse(self.state.get("draft"), "a rules question must not start an emergency ticket")

    def test_d_beeping_smoke_detector_is_an_urgent_repair(self):
        """(d) beeping smoke detector -> safety reminder first, then an URGENT repair (not an emergency)"""
        analysis = ai_said("maintenance", building="Wylie Hall", room="1410",
                           issue="Smoke detector beeping", urgency="normal")
        with mock.patch("llm.chat_json", return_value=analysis):
            reply = self.say("My smoke detector keeps beeping, I'm in Wylie 1410")
        self.assertEqual(reply.kind, "ticket")
        self.assertEqual(reply.ticket["urgency"], "urgent")
        self.assertTrue(reply.text.startswith(agent.SAFETY_REMINDER))

    def test_d_ai_alone_cannot_call_off_danger_words(self):
        """(d) safety net: the AI says 'question' for real smoke -> still an emergency"""
        with mock.patch("llm.chat_json", return_value=ai_said("question")):
            reply = self.say("There's smoke coming out of my outlet")
        self.assertEqual(reply.kind, "emergency")

    def test_d_danger_net_reads_the_ai_english_summary(self):
        """(d) safety net: smoke reported in Spanish, AI files it as a repair -> still an emergency"""
        analysis = ai_said("maintenance", language="Spanish", building="Buchanan Hall", room="502",
                           issue="Smoke coming from an outlet", urgency="normal")
        with mock.patch("llm.chat_json", return_value=analysis):
            reply = self.say("Sale humo de un enchufe en Buchanan 502")
        self.assertEqual(reply.kind, "emergency")
        self.assertEqual(reply.ticket["urgency"], "emergency")

    def test_d_emergency_net_catches_ai_calling_it_a_repair(self):
        """(d) safety net: the AI says 'maintenance' for smoke -> still an emergency"""
        analysis = ai_said("maintenance", building="Buchanan Hall", room="502",
                           issue="Outlet smoking", urgency="normal")
        with mock.patch("llm.chat_json", return_value=analysis):
            reply = self.say("There's smoke coming from an outlet in Buchanan 502")
        self.assertEqual(reply.kind, "emergency")
        self.assertEqual(reply.ticket["urgency"], "emergency")

    def test_d_emergency_is_never_downgraded(self):
        """(d) an emergency stays an emergency when the room comes in a later message"""
        self.say("There's smoke in the hallway!")
        analysis = ai_said("maintenance", building="Buchanan Hall", room="502", urgency="normal")
        with mock.patch("llm.chat_json", return_value=analysis):
            reply = self.say("Buchanan 502")
        self.assertEqual(reply.ticket["urgency"], "emergency")
        self.assertEqual(len(self.store.all()), 1, "the room goes on the alert staff already have")

    def test_e_status_of_my_ticket(self):
        """(e) 'What's the status of my ticket?' -> this conversation's latest ticket, live status"""
        self.say("My heater isn't working")
        code = self.say("Thompson 1214").ticket["code"]

        reply = self.say("What's the status of my ticket?")
        self.assertEqual(reply.kind, "status")
        self.assertIn(code, reply.text)
        self.assertIn("Submitted", reply.text)

        self.store.update_status(code, "In Progress")          # staff update it on the dashboard
        self.assertIn("In Progress", self.say("What's the status of my ticket?").text)

    def test_e_status_in_a_new_conversation_asks_for_the_number(self):
        """(e) new conversation: asks for the ticket number, then looks it up (it's this student's ticket)"""
        code = self.store.create("Wylie Hall", "1408", "Sink leaking", student_email="test.student@avila.edu")["code"]
        self.assertEqual(self.say("What's the status of my ticket?").kind, "ask_details")
        reply = self.say(f"It's {code}")
        self.assertEqual(reply.kind, "status")
        self.assertIn(f"Ticket {code} (Sink leaking", reply.text)

    def test_e_unknown_ticket_number(self):
        """(e) a ticket number that doesn't exist -> says so instead of guessing"""
        self.assertIn("couldn't find", self.say("What's the status of AV-9999?").text)

    # ---------- task 4: when the AI misbehaves ----------
    def test_out_of_tokens_switches_model_without_waiting(self):
        """task 5: the main model is out of free tokens -> the backup answers at once, and the main
        model rests (is skipped) until Groq says it's ready again"""
        class OutOfTokens(Exception):
            status_code = 429
            response = mock.Mock(headers={"retry-after": "7"})

        def create(model, **kwargs):
            calls.append(model)
            if model == "main":
                raise OutOfTokens()
            return mock.Mock(choices=[mock.Mock(message=mock.Mock(content="hi"))])

        calls = []
        client = mock.Mock()
        client.chat.completions.create = create
        with mock.patch.object(config, "FAKE_LLM", False), mock.patch.object(llm, "_groq", return_value=client), \
             mock.patch.object(llm, "_available_models", ["main", "backup"]), \
             mock.patch.object(llm, "_resting_until", {}):
            self.assertEqual(llm.chat([{"role": "user", "content": "x"}]), "hi")
            self.assertEqual(llm.chat([{"role": "user", "content": "y"}]), "hi")
        self.assertEqual(calls, ["main", "backup", "backup"], "the 2nd message skips the resting model")

    def test_broken_json_is_retried_once(self):
        """the AI's first answer isn't JSON, the retry is -> the retry is used, the problem noted"""
        problems = []
        with mock.patch("llm.chat", side_effect=["Sure! Here you go:", '{"intent": "question"}']):
            self.assertEqual(llm.chat_json([], problems), {"intent": "question"})
        self.assertEqual(len(problems), 1)

    def test_broken_json_twice_raises(self):
        with mock.patch("llm.chat", return_value="I can't do JSON today"), self.assertRaises(llm.BadJSON):
            llm.chat_json([])

    def last_log_rows(self, n=3):
        return agent.LOG_FILE.read_text(encoding="utf-8").splitlines()[-n:]

    def test_ai_down_emergency_still_handled(self):
        """the AI is unreachable -> rule-based fallback: smoke still gets the safety message and a ticket"""
        with mock.patch("llm.chat", side_effect=RuntimeError("The AI service is unavailable right now")):
            reply = self.say("There's smoke coming from an outlet in Buchanan 502")
        self.assertEqual(reply.kind, "emergency")
        self.assertEqual((reply.ticket["building"], reply.ticket["room"]), ("Buchanan Hall", "502"))
        self.assertTrue(any('"used_fallback": true' in row for row in self.last_log_rows()))

    def test_ai_sends_garbage_repair_still_works(self):
        """the AI sends non-JSON twice on every message -> a repair still becomes a ticket"""
        with mock.patch("llm.chat", return_value="hmm"):
            self.assertEqual(self.say("My heater isn't working").kind, "ask_details")
            reply = self.say("Thompson 1214")
        self.assertEqual(reply.kind, "ticket")
        self.assertEqual((reply.ticket["building"], reply.ticket["room"]), ("Thompson Hall", "1214"))

    def test_sloppy_json_shape_does_not_crash(self):
        """valid JSON with the wrong shape ('ticket': 'none', odd intent) -> handled, no error"""
        sloppy = {"intent": ["?"], "ticket": "none", "language": None, "cancel": "yes"}
        with mock.patch("llm.chat_json", return_value=sloppy):
            reply = self.say("Can my friend stay over this weekend?")
        self.assertEqual(reply.kind, "answer")

    def test_errors_are_logged_not_shown(self):
        """an unexpected error -> a friendly message with buttons; the technical detail goes to the log"""
        with mock.patch.object(self.agent.retriever, "search", side_effect=ValueError("index exploded")):
            reply = self.say("Can my friend stay over this weekend?")
        self.assertEqual(reply.kind, "error")
        self.assertNotIn("index exploded", reply.text)
        self.assertEqual(reply.options, agent.MAIN_MENU)
        self.assertTrue(any("index exploded" in row for row in self.last_log_rows()))

    # ---------- ticket emails (all faked - nothing is really sent) ----------
    def email_settings(self):
        return mock.patch.multiple(config, TICKET_EMAIL_TO="staff@example.edu", SMTP_USER="team@gmail.com",
                                   SMTP_APP_PASSWORD="fake app password")

    def test_every_new_ticket_is_emailed(self):
        """a finished repair report hands the new ticket to the emailer"""
        with mock.patch.object(notify, "send_ticket_email") as send:
            for message in (agent.REPAIR, "🔥 No heat", "Thompson Hall", "1214"):
                ticket = self.say(message).ticket
        send.assert_called_once()
        self.assertEqual(send.call_args.args[0]["code"], ticket["code"])

    def test_repeating_the_room_corrects_the_ticket(self):
        """speech misheard the room ("two twenty" for 222); saying it again fixes that ticket - no duplicate,
        an UPDATED email"""
        heater = dict(issue="Heater not working", building="Villa Ventura", category="Heating/AC", urgency="urgent")
        with mock.patch.object(notify, "send_ticket_email") as send:
            with mock.patch("llm.chat_json", return_value=ai_said("maintenance", room="220", **heater)):
                first = self.say("Villa Ventura, room two twenty", channel="voice").ticket
            with mock.patch("llm.chat_json", return_value=ai_said("maintenance", room="222", **heater)):
                fixed = self.say("Villa Ventura, room two twenty-two", channel="voice")
        self.assertEqual(fixed.ticket["code"], first["code"])
        self.assertEqual(fixed.ticket["room"], "222")
        self.assertIn("Fixed!", fixed.text)
        self.assertEqual(len(self.store.all()), 1, "no duplicate ticket")
        self.assertEqual(send.call_args.kwargs["update"], "Room corrected")

    def test_a_different_problem_is_a_new_ticket(self):
        """a new problem in the same hall is a new ticket, not a correction"""
        with mock.patch("llm.chat_json", return_value=ai_said("maintenance", issue="Heater not working",
                                                               building="Wylie Hall", room="1408")):
            first = self.say("My heater is broken, Wylie 1408").ticket
        with mock.patch("llm.chat_json", return_value=ai_said("maintenance", issue="Sink leaking",
                                                               building="Wylie Hall", room="1410")):
            second = self.say("Also the sink in Wylie 1410 is leaking").ticket
        self.assertNotEqual(first["code"], second["code"])

    # ---------- routing: the room must belong to the hall (config.ROOM_RANGES) ----------
    def no_ai(self):
        no_ai = mock.Mock(side_effect=AssertionError("a tapped button must not call the AI"))
        return mock.patch("llm.chat_json", no_ai), mock.patch("llm.chat", no_ai)

    def test_room_ranges(self):
        """Thompson 1100-1300, Wylie 1400-1600, Buchanan 400-600, Villa Ventura 100-361 (both ends included)"""
        for room, hall in [("1100", "Thompson Hall"), ("1300", "Thompson Hall"), ("1400", "Wylie Hall"),
                           ("1600", "Wylie Hall"), ("400", "Buchanan Hall"), ("600", "Buchanan Hall"),
                           ("100", "Villa Ventura"), ("150", "Villa Ventura"), ("350", "Villa Ventura"), ("361", "Villa Ventura"), ("Room 1450", "Wylie Hall"),
                           ("14-50", "Wylie Hall"), ("1210b", "Thompson Hall")]:
            self.assertEqual(agent.hall_for_room(room), hall, room)
        for room in ["1099", "1301", "1350", "700", "99", "362", "399", "3-2", "B12", "99999", "", None]:
            self.assertIsNone(agent.hall_for_room(room), room)

    def test_ac_button_keeps_its_capitals(self):
        """Repair -> AC: 'Got it: AC not working' (it used to say 'aC'), and 'No heat' still reads 'no heat'"""
        json_off, chat_off = self.no_ai()
        with json_off, chat_off:
            self.say(agent.REPAIR)
            reply = self.say("❄️ AC")
        self.assertIn("Got it: AC not working.", reply.text)
        with json_off, chat_off:
            self.say(agent.REPAIR)
            reply = self.say("🔥 No heat")
        self.assertIn("Got it: no heat.", reply.text)

    def test_invalid_room_is_asked_again(self):
        """'Wylie 99999' -> no ticket, says Wylie's rooms are 1400-1600 and asks again; '1450' -> the ticket"""
        with mock.patch("llm.chat_json", return_value=ai_said("maintenance", building="Wylie Hall", room="99999",
                                                               issue="Sink leaking")):
            reply = self.say("My sink is leaking, Wylie 99999")
        self.assertEqual(reply.kind, "ask_details")
        self.assertIn("isn't an Avila housing room", reply.text)
        self.assertIn("1400-1600", reply.text)
        self.assertEqual(self.store.all(), [], "no ticket for a room that doesn't exist")
        done = self.say("1450")
        self.assertEqual((done.kind, done.ticket["building"], done.ticket["room"]), ("ticket", "Wylie Hall", "1450"))

    def test_spoken_dashes_are_not_a_room(self):
        """speech wrote "3-2" for three twenty-two -> not a Villa Ventura room, so it's asked again (no ticket)"""
        with mock.patch("llm.chat_json", return_value=ai_said("maintenance", building="Villa Ventura", room="3-2",
                                                               issue="Heater not working")):
            reply = self.say("Villa Ventura, room three to two", channel="voice")
        self.assertEqual(reply.kind, "ask_details")
        self.assertIn("100-361", reply.text)
        self.assertEqual(self.store.all(), [])

    def test_room_in_the_wrong_hall_offers_the_right_one(self):
        """'Thompson 1450' (a Wylie number) -> no ticket; one tap on 'Wylie Hall, room 1450' fixes it, no AI"""
        with mock.patch("llm.chat_json", return_value=ai_said("maintenance", building="Thompson Hall", room="1450",
                                                               issue="Heater not working")):
            reply = self.say("My heater isn't working, Thompson 1450")
        self.assertEqual(reply.kind, "ask_details")
        self.assertIn("1100-1300", reply.text)
        self.assertEqual(reply.options, ["Wylie Hall, room 1450"])
        self.assertEqual(self.store.all(), [])
        json_off, chat_off = self.no_ai()
        with json_off, chat_off:
            done = self.say("Wylie Hall, room 1450")
        self.assertEqual((done.kind, done.ticket["building"], done.ticket["room"]), ("ticket", "Wylie Hall", "1450"))

    def test_room_number_alone_fills_in_the_hall(self):
        """tap Report a repair -> No heat -> type '1450' without a hall: a Wylie Hall ticket, zero AI calls"""
        json_off, chat_off = self.no_ai()
        with json_off, chat_off:
            self.say(agent.REPAIR)
            self.say("🔥 No heat")
            done = self.say("1450")
        self.assertEqual((done.kind, done.ticket["building"], done.ticket["room"]), ("ticket", "Wylie Hall", "1450"))

    def test_unknown_hall_is_asked_again(self):
        """a hall that isn't one of the four -> says so and shows the four hall buttons"""
        with mock.patch("llm.chat_json", return_value=ai_said("maintenance", building="Marian Center",
                                                               issue="Sink leaking")):
            reply = self.say("My sink is leaking in the Marian Center")
        self.assertIn("I don't know a hall called Marian Center", reply.text)
        self.assertEqual(reply.options, config.BUILDINGS)
        self.assertEqual(self.store.all(), [])

    def test_emergency_room_alone_fills_in_the_hall(self):
        """'smoke in room 1450' -> emergency ticket for Wylie Hall 1450 (emergencies are never held back)"""
        reply = self.say("There's smoke in room 1450!")
        self.assertEqual(reply.kind, "emergency")
        self.assertEqual((reply.ticket["building"], reply.ticket["room"]), ("Wylie Hall", "1450"))

    def test_sample_tickets_use_real_rooms(self):
        """the demo's sample tickets all fit their hall's room range"""
        self.store.load_sample_tickets()
        for t in self.store.all():
            self.assertEqual(agent.hall_for_room(t["room"]), t["building"], t["code"])

    # ---------- step 3: emergencies are never queued ----------
    def test_danger_net_catches_gas_and_ceiling_leaks(self):
        """the backup danger-word list (used when the AI misses it or is down) knows gas and ceiling leaks"""
        for message in ["It smells like gas in my room", "I think there's a gas leak", "the stove is leaking gas",
                        "Water is coming through the ceiling", "My ceiling is leaking"]:
            self.assertTrue(agent.EMERGENCY_PATTERN.search(message), message)
        for message in ["My ceiling fan is broken", "Can I have a gas grill?", "The sink is leaking"]:
            self.assertFalse(agent.EMERGENCY_PATTERN.search(message), message)

    def test_ai_down_gas_smell_calls_911_first(self):
        """the AI is unreachable and someone smells gas -> 911 first, emergency ticket"""
        with mock.patch("llm.chat", side_effect=RuntimeError("The AI service is unavailable right now")):
            reply = self.say("It smells like gas in Wylie 1450")
        self.assertEqual(reply.kind, "emergency")
        self.assertLess(reply.text.index("911"), reply.text.index(config.CAMPUS_SAFETY_PHONE))
        self.assertEqual((reply.ticket["building"], reply.ticket["room"], reply.ticket["urgency"]),
                         ("Wylie Hall", "1450", "emergency"))

    def test_emergency_alerts_staff_before_the_room_is_known(self):
        """'smoke in the hallway!' -> staff get the emergency ticket AT ONCE; the hall and room are added later
        to that same ticket (one ticket, a 'Location added' email)"""
        with mock.patch.object(notify, "send_ticket_email") as send:
            first = self.say("There's smoke in the hallway!")
            self.assertEqual(first.kind, "emergency")
            self.assertEqual((first.ticket["building"], first.ticket["urgency"]), (agent.NO_LOCATION, "emergency"))
            self.assertIn(first.ticket["code"], first.text)
            send.assert_called_once()                                  # emailed before we know where
            self.assertEqual(self.say("The smoke is getting worse!").ticket["code"], first.ticket["code"], "no second alert")
            self.say("Buchanan Hall")
            done = self.say("502")
        self.assertEqual(done.ticket["code"], first.ticket["code"])
        self.assertEqual((done.ticket["building"], done.ticket["room"]), ("Buchanan Hall", "502"))
        self.assertEqual(len(self.store.all()), 1)
        self.assertEqual(send.call_args.kwargs["update"], "Location added")

    def test_no_heat_is_an_urgent_repair(self):
        """(b) 'My heater isn't working' -> an URGENT repair (the handbook's 2 days), not an emergency"""
        self.say("My heater isn't working", channel="voice")
        reply = self.say("Thompson 1214", channel="voice")
        self.assertEqual(reply.kind, "ticket")
        self.assertEqual(reply.ticket["urgency"], "urgent")
        self.assertIn("within 2 days", reply.text)
        self.assertIn(config.CAMPUS_SAFETY_PHONE, reply.text, "after-hours advice is still there")

    def test_heat_stays_urgent_even_if_the_ai_says_emergency(self):
        """the AI files 'no heat' as an emergency -> still an urgent repair, not the emergency flow"""
        with mock.patch("llm.chat_json", return_value=ai_said("emergency", building="Thompson Hall", room="1214",
                                                               issue="No heat in the room", urgency="emergency")):
            reply = self.say("There's no heat in my room, Thompson 1214")
        self.assertEqual((reply.kind, reply.ticket["urgency"]), ("ticket", "urgent"))

    def test_smoke_from_the_heater_is_still_an_emergency(self):
        """a danger word always wins, even with a heater in the sentence"""
        reply = self.say("There's smoke coming out of my heater in Thompson 1214")
        self.assertEqual((reply.kind, reply.ticket["urgency"]), ("emergency", "emergency"))

    def test_cant_wait_repairs(self):
        """a door that won't lock or an overflow can't wait (emergency repair); heating is urgent; others normal"""
        for message in ["Our door won’t lock", "The toilet is overflowing", "My lock is broken"]:
            self.assertTrue(agent.CANT_WAIT.search(message), message)
        for message in ["There's no heat in my room", "The heating isn't working", "My heater won't turn on"]:
            self.assertFalse(agent.CANT_WAIT.search(message), message)
            self.assertTrue(agent.HEAT.search(message), message)
        for message in ["The sink is leaking", "My AC is not working", "The light in my closet is out"]:
            self.assertFalse(agent.CANT_WAIT.search(message), message)
        with mock.patch("llm.chat_json", return_value=ai_said("maintenance", building="Wylie Hall", room="1450",
                                                               issue="Door won't lock", urgency="urgent")):
            self.assertEqual(self.say("My door won't lock, Wylie 1450").ticket["urgency"], "emergency")
        with mock.patch("llm.chat_json", return_value=ai_said("maintenance", building="Wylie Hall", room="1452",
                                                               issue="Sink leaking", urgency="normal")):
            self.assertEqual(self.say("My sink is leaking, Wylie 1452").ticket["urgency"], "normal")

    def test_lockout_says_who_can_let_you_in(self):
        """'I'm locked out' -> who can let them in comes first, with a call button; no repair ticket"""
        with mock.patch("llm.chat_json", return_value=ai_said("maintenance")):
            reply = self.say("I'm locked out of my room")
        self.assertTrue(reply.text.startswith(agent.LOCKOUT_HELP))
        self.assertEqual(reply.calls, [agent.CALL_SAFETY])
        self.assertEqual(self.store.all(), [])
        self.assertFalse(self.state.get("draft"))

    def test_lockout_fee_question_still_answered(self):
        """'I got locked out... Is there a fee?' -> lockout help first, then the handbook answer and its page"""
        with mock.patch("llm.chat_json", return_value=ai_said("question")),              mock.patch("llm.chat", return_value="A lockout costs $25 after the third time (Handbook p. 14)."):
            reply = self.say("I got locked out of my room. Is there a fee?")
        self.assertTrue(reply.text.startswith(agent.LOCKOUT_HELP))
        self.assertIn("$25", reply.text)
        self.assertEqual(reply.sources, [14])

    def test_ai_down_lockout_still_gets_help(self):
        with mock.patch("llm.chat", side_effect=RuntimeError("The AI service is unavailable right now")):
            reply = self.say("I'm locked out of my room")
        self.assertEqual(reply.text, agent.LOCKOUT_HELP)
        self.assertEqual(reply.calls, [agent.CALL_SAFETY])

    def test_emergency_email_is_high_priority(self):
        ticket = self.store.create("Wylie Hall", "1450", "Smoke from outlet", "Electrical", "emergency")
        self.assertEqual(notify.ticket_email(ticket)["Importance"], "High")
        normal = self.store.create("Wylie Hall", "1450", "Sink leaking")
        self.assertIsNone(notify.ticket_email(normal)["Importance"])

    # ---------- step 4: the full life of a ticket, and back to the student ----------
    def test_ticket_lifecycle_records_who_and_when(self):
        """Submitted -> Assigned (who + when) -> In Progress -> Resolved (when); reopening clears 'resolved'"""
        t = self.store.create("Wylie Hall", "1450", "Sink leaking")
        self.assertEqual((t["status"], t["assigned_to"], t["assigned_at"], t["resolved_at"]),
                         ("Submitted", None, None, None))
        t = self.store.update_status(t["code"], "Assigned", assigned_to="Plumbing")
        self.assertEqual((t["status"], t["assigned_to"]), ("Assigned", "Plumbing"))
        assigned_at = t["assigned_at"]
        self.assertTrue(assigned_at)
        t = self.store.update_status(t["code"], "In Progress")
        self.assertEqual((t["assigned_to"], t["assigned_at"]), ("Plumbing", assigned_at), "assignee and time kept")
        t = self.store.update_status(t["code"], "Resolved")
        self.assertTrue(t["resolved_at"])
        self.assertFalse(t["overdue"])
        t = self.store.update_status(t["code"], "In Progress")
        self.assertIsNone(t["resolved_at"])

    def test_old_database_is_upgraded(self):
        """a database from before v1.18 (no assignee columns, status 'Open') still opens, as 'Submitted'"""
        import sqlite3
        path = TMP / "old.db"
        with sqlite3.connect(path) as db:
            db.execute("""CREATE TABLE tickets (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, building TEXT, room TEXT, issue TEXT NOT NULL,
                category TEXT, urgency TEXT, status TEXT DEFAULT 'Open', language TEXT, channel TEXT,
                student_message TEXT)""")
            db.execute("""INSERT INTO tickets (code, created_at, updated_at, building, room, issue, urgency, status)
                          VALUES ('AV-1001', '2026-11-01T10:00:00', '2026-11-01T10:00:00', 'Wylie Hall', '1450',
                                  'Sink leaking', 'normal', 'Open')""")
        t = TicketStore(path).get("AV-1001")
        self.assertEqual((t["status"], t["assigned_to"], t["reports"], t["email_status"]), ("Submitted", None, 1, None))

    def test_status_says_who_has_it(self):
        """(e) status -> 'Assigned to Plumbing', then 'In Progress (Plumbing is on it)'"""
        code = self.store.create("Wylie Hall", "1450", "Sink leaking", student_email="test.student@avila.edu")["code"]
        self.store.update_status(code, "Assigned", assigned_to="Plumbing")
        self.assertIn("Assigned to Plumbing", self.say(f"What's the status of {code}?").text)
        self.store.update_status(code, "In Progress")
        self.assertIn("In Progress (Plumbing is on it)", self.say(f"What's the status of {code}?").text)

    def test_staff_updates_reach_the_student_chat(self):
        """staff move the ticket on the dashboard -> an 'Update' message in that student's chat, once"""
        for message in (agent.REPAIR, "💧 Leak / plumbing", "Wylie Hall", "1450"):
            code = (self.say(message).ticket or {}).get("code")
        self.assertEqual(self.agent.ticket_updates(self.state), [], "nothing changed yet")
        self.store.update_status(code, "Assigned", assigned_to="Plumbing")
        updates = self.agent.ticket_updates(self.state)
        self.assertEqual(len(updates), 1)
        self.assertIn(f"Update: ticket {code}", updates[0].text)
        self.assertIn("Assigned to Plumbing", updates[0].text)
        self.assertEqual(self.agent.ticket_updates(self.state), [], "each change is told once")

    def resolve_and_check(self):
        code = self.store.create("Wylie Hall", "1450", "Sink leaking", student_email="test.student@avila.edu")["code"]
        self.say(f"What's the status of {code}?")                 # this chat now watches the ticket
        self.store.update_status(code, "Resolved", assigned_to="Plumbing")
        update = self.agent.ticket_updates(self.state)[0]
        self.assertIn("Did that fix it?", update.text)
        self.assertEqual(update.options, [agent.FIXED_YES, agent.FIXED_NO])
        return code

    def test_resolved_ticket_confirmed_fixed(self):
        """Resolved -> 'Did that fix it?' -> yes: the student confirmed it; the loop is closed"""
        code = self.resolve_and_check()
        with mock.patch.object(notify, "send_ticket_email") as send:
            reply = self.say(agent.FIXED_YES)
        self.assertIn("closed", reply.text)
        send.assert_not_called()
        t = self.store.get(code)
        self.assertEqual((t["status"], t["student_feedback"]), ("Resolved", "fixed"))
        self.assertIn("You confirmed it's fixed", self.say(f"What's the status of {code}?").text)
        self.assertEqual(self.agent.ticket_updates(self.state), [])

    def test_resolved_ticket_not_fixed_is_reopened(self):
        """Resolved -> 'Did that fix it?' -> no: reopened, back to the same team, and staff are emailed"""
        code = self.resolve_and_check()
        with mock.patch.object(notify, "send_ticket_email") as send:
            reply = self.say(agent.FIXED_NO)
        self.assertIn("reopened", reply.text)
        self.assertIn("REOPENED", send.call_args.kwargs["update"])
        t = self.store.get(code)
        self.assertEqual((t["status"], t["assigned_to"], t["student_feedback"], t["resolved_at"]),
                         ("Assigned", "Plumbing", "not fixed", None))
        self.assertEqual(self.agent.ticket_updates(self.state), [], "no 'Update' about the student's own answer")

    # ---------- step 5: the numbers for leadership ----------
    def test_summary_numbers(self):
        """response time = report -> assigned; time to fix = report -> resolved; on time = by the handbook deadline"""
        from datetime import datetime, timedelta
        import tickets as ticket_module
        start = datetime(2026, 11, 1, 9, 0)
        fast = self.store.create("Wylie Hall", "1450", "Sink leaking", urgency="normal", created_at=start)["code"]
        late = self.store.create("Wylie Hall", "1452", "Heater out", urgency="urgent", created_at=start)["code"]
        waiting = self.store.create("Wylie Hall", "1454", "Pests", created_at=start)["code"]
        self.store._update(fast, {"status": "Resolved", "assigned_at": "2026-11-01T11:00:00",
                                  "resolved_at": "2026-11-02T09:00:00", "student_feedback": "fixed"})
        self.store._update(late, {"status": "Resolved", "assigned_at": "2026-11-01T13:00:00",
                                  "resolved_at": "2026-11-05T09:00:00"})       # 4 days: past the 2-day deadline
        s = ticket_module.summary(self.store.all())
        self.assertEqual((s["total"], s["open"], s["resolved"]), (3, 1, 2))
        self.assertAlmostEqual(s["avg_assign_hours"], 3.0)                   # (2 h + 4 h) / 2; "waiting" not counted
        self.assertAlmostEqual(s["avg_fix_hours"], 60.0)                     # (24 h + 96 h) / 2
        self.assertEqual((s["on_time"], s["confirmed"]), (1, 1))

    def test_summary_with_nothing_to_measure(self):
        import tickets as ticket_module
        s = ticket_module.summary([])
        self.assertEqual((s["avg_assign_hours"], s["avg_fix_hours"], s["on_time"]), (None, None, 0))
        self.assertEqual(ticket_module.nice_hours(None), "-")
        self.assertEqual([ticket_module.nice_hours(h) for h in (0.4, 3.5, 50)], ["24 min", "3.5 hours", "2.1 days"])

    def test_sample_history_shows_every_flag(self):
        """the demo samples include waiting, assigned, in progress, fixed, fixed late, unconfirmed and reopened"""
        self.store.load_sample_tickets()
        all_tickets = self.store.all()
        self.assertEqual({t["status"] for t in all_tickets}, {"Submitted", "Assigned", "In Progress", "Resolved"})
        self.assertTrue(any(t["student_feedback"] == "not fixed" and not t["overdue"] for t in all_tickets),
                        "a reopened ticket that shows as Reopened, not Overdue")
        self.assertTrue(any(t["resolved_at"] and t["resolved_at"] > t["due_at"] for t in all_tickets), "one late fix")

    # ---------- step 6: the same problem reported twice ----------
    def sink(self, room="1450", issue="Sink leaking", urgency="normal", category="Plumbing"):
        return mock.patch("llm.chat_json", return_value=ai_said("maintenance", building="Wylie Hall", room=room,
                                                                 issue=issue, category=category, urgency=urgency))

    def test_same_problem_twice_in_one_chat(self):
        """the same student reports the same leak again -> reminded of their ticket; no 2nd ticket, no 2nd email"""
        with mock.patch.object(notify, "send_ticket_email") as send:
            with self.sink():
                first = self.say("My sink is leaking, Wylie 1450").ticket
            with self.sink(issue="Bathroom sink leaking under the cabinet"):
                again = self.say("The sink in Wylie 1450 is leaking")
        self.assertEqual(again.ticket["code"], first["code"])
        self.assertIn("You already reported this", again.text)
        self.assertEqual(len(self.store.all()), 1)
        self.assertEqual(self.store.get(first["code"])["reports"], 1)
        send.assert_called_once()

    def test_roommate_report_is_added_to_the_open_ticket(self):
        """a roommate (another chat) reports the same leak -> added to that ticket: 2 reports, one update email"""
        with self.sink():
            first = self.say("My sink is leaking, Wylie 1450").ticket
        roommate = signed_in("Roommate", "roommate@avila.edu")
        with self.sink(issue="Sink is leaking"), mock.patch.object(notify, "send_ticket_email") as send:
            reply = self.agent.respond("Our sink is leaking, Wylie 1450", roommate)
        self.assertEqual(reply.ticket["code"], first["code"])
        self.assertIn("This was already reported", reply.text)
        t = self.store.get(first["code"])
        self.assertEqual(t["reports"], 2)
        self.assertIn("Also reported: Our sink is leaking", t["student_message"])
        self.assertIn("Reported again (2 reports)", send.call_args.kwargs["update"])
        self.assertIn(first["code"], roommate["my_tickets"], "the roommate can check its status too")

    def test_more_serious_report_raises_the_ticket(self):
        """'outlet not working' is open; then 'smoke from the outlet' -> same ticket, now EMERGENCY, staff told"""
        code = self.store.create("Buchanan Hall", "502", "Desk lamp outlet not working", "Electrical")["code"]
        with mock.patch.object(notify, "send_ticket_email") as send:
            reply = self.say("There's smoke coming from an outlet in Buchanan 502")
        self.assertEqual(reply.kind, "emergency")
        self.assertEqual(reply.ticket["code"], code)
        self.assertEqual(self.store.get(code)["urgency"], "emergency")
        self.assertIn("now an EMERGENCY", send.call_args.kwargs["update"])
        self.assertLess(reply.text.index(config.CAMPUS_SAFETY_PHONE), reply.text.index(code), "safety first")

    def test_not_duplicates(self):
        """a different problem in the same room, the same problem next door, or a resolved one -> new tickets"""
        with self.sink():
            first = self.say("My sink is leaking, Wylie 1450").ticket
        with self.sink(issue="Toilet clogged"):
            toilet = self.say("And my toilet is clogged, Wylie 1450").ticket
        with self.sink(room="1452"):
            next_door = self.agent.respond("My sink is leaking, Wylie 1452", signed_in("Next Door", "nd@avila.edu")).ticket
        self.store.update_status(first["code"], "Resolved")
        with self.sink():
            back_again = self.agent.respond("My sink is leaking again, Wylie 1450", signed_in("B", "b@avila.edu")).ticket
        codes = {first["code"], toilet["code"], next_door["code"], back_again["code"]}
        self.assertEqual(len(codes), 4)

    def test_same_problem_rule(self):
        import tickets as ticket_module
        same = lambda a, ca, b, cb: ticket_module.same_problem({"issue": a, "category": ca}, {"issue": b, "category": cb})
        self.assertTrue(same("Heater not working", "Heating/AC", "No heat", "Heating/AC"))
        self.assertTrue(same("Wi-Fi keeps dropping", "Internet", "Wi-Fi or internet not working", "Internet"))
        self.assertTrue(same("My air conditioning is broken", "Heating/AC", "AC not working", "Heating/AC"))
        self.assertFalse(same("Sink leaking", "Plumbing", "Toilet clogged", "Plumbing"))
        self.assertFalse(same("No heat", "Heating/AC", "AC not working", "Heating/AC"))
        self.assertFalse(same("leaking bathroom sink", "Plumbing", "toilet clogged and sink leaking", "Plumbing"),
                         "a new fixture (toilet) is a new problem, even with sink in it")
        self.assertTrue(same("leaking bathroom sink", "Plumbing", "sink dripping", "Plumbing"))

    # ---------- step 7: "Talk to a person" ----------
    def test_talk_to_a_person_asks_then_sends(self):
        """'Can I talk to a real person?' -> what should I send? -> the question goes to staff as Q-1001 + email"""
        with mock.patch("llm.chat_json", return_value=ai_said("smalltalk")):
            ask = self.say("Can I talk to a real person?")
        self.assertEqual(ask.text, agent.ASK_FOR_QUESTION)
        with mock.patch("llm.chat_json", return_value=ai_said("question")), \
             mock.patch.object(notify, "send_handoff_email") as send:
            sent = self.say("Can I paint an accent wall in my room?")
        self.assertEqual(sent.kind, "handoff")
        handoff = self.store.handoffs()[0]
        self.assertRegex(handoff["code"], r"^Q-\d{4}$")
        self.assertEqual((handoff["question"], handoff["status"]), ("Can I paint an accent wall in my room?", "Waiting"))
        self.assertIn(handoff["code"], sent.text)
        self.assertIn(config.CAMPUS_SAFETY_PHONE, sent.text)
        self.assertEqual(send.call_args.args[0]["code"], handoff["code"])

    def test_handbook_cant_answer_offers_a_person(self):
        """nothing in the handbook -> 'Talk to a person' is the first button; one tap sends THAT question, no AI"""
        with mock.patch("llm.chat_json", return_value=ai_said("question")), \
             mock.patch.object(self.agent.retriever, "search", return_value=[]):
            reply = self.say("Can I bring my own mini fridge from home?")
        self.assertEqual(reply.options[0], agent.HUMAN)
        json_off, chat_off = self.no_ai()
        with json_off, chat_off:
            sent = self.say(agent.HUMAN)
        self.assertEqual(sent.kind, "handoff")
        self.assertEqual(self.store.handoffs()[0]["question"], "Can I bring my own mini fridge from home?")

    def test_unsure_answer_offers_a_person(self):
        with mock.patch("llm.chat_json", return_value=ai_said("question")), \
             mock.patch("llm.chat", return_value="I'm not sure - please email HOUSING@avila.edu."):
            reply = self.say("Can I bring a hamster?")
        self.assertEqual(reply.options[0], agent.HUMAN)

    def test_question_in_the_same_message_is_sent(self):
        with mock.patch("llm.chat_json", return_value=ai_said("question")):
            sent = self.say("Can I talk to my RA about a roommate conflict that keeps getting worse?")
        self.assertEqual(sent.kind, "handoff")
        self.assertIn("roommate conflict", self.store.handoffs()[0]["question"])

    def test_danger_beats_talk_to_a_person(self):
        reply = self.say("I need to talk to someone, there's smoke in my room!")
        self.assertEqual(reply.kind, "emergency")
        self.assertEqual(self.store.handoffs(), [])

    def test_tapping_another_button_cancels_the_question(self):
        self.say(agent.HUMAN)
        self.assertTrue(self.state.get("handoff_pending"))
        self.assertIn("🔥 No heat", self.say(agent.REPAIR).options)
        self.assertFalse(self.state.get("handoff_pending"))
        self.assertEqual(self.store.handoffs(), [])

    def test_staff_answer_reaches_the_chat(self):
        """staff answer Q-1001 on the dashboard -> 'Housing staff answered your question' in that chat, once"""
        with mock.patch("llm.chat_json", return_value=ai_said("question")):
            self.say("Can I talk to my RA about a roommate conflict that keeps getting worse?")
        self.assertEqual(self.agent.ticket_updates(self.state), [])
        code = self.store.handoffs()[0]["code"]
        self.store.answer_handoff(code, "Yes - your RA can meet you tonight at 7 in the Wylie lobby.")
        updates = self.agent.ticket_updates(self.state)
        self.assertEqual(len(updates), 1)
        self.assertIn(f"Housing staff answered your question ({code}): Yes - your RA can meet you", updates[0].text)
        self.assertEqual(self.agent.ticket_updates(self.state), [], "told once")

    def test_question_in_another_language_is_sent_in_english_too(self):
        with mock.patch("llm.chat_json", return_value=dict(ai_said("question", language="Spanish"), wants_person=True)):
            self.say("¿Puedo hablar con una persona real sobre un conflicto con mi compañera de cuarto?")
        question = self.store.handoffs()[0]["question"]
        self.assertTrue(question.startswith("[FAKE TRANSLATION]"), question)
        self.assertIn("(in Spanish: ¿Puedo hablar", question)

    def test_handoff_email_content(self):
        handoff = self.store.create_handoff("Can I paint an accent wall?")
        email = notify.handoff_email(handoff)
        self.assertIn(handoff["code"], email["Subject"])
        self.assertIn("Can I paint an accent wall?", email.get_content())

    # ---------- step 8: failed emails are visible; Reset demo backs up first ----------
    @staticmethod
    def email_result(result):
        """Stand-in for the emailer that 'sends' at once and reports this result."""
        return lambda item, on_done=None, **kwargs: on_done(result)

    def test_failed_ticket_email_is_saved_on_the_ticket(self):
        """no internet -> the ticket is still saved, and remembers its email failed (for the dashboard)"""
        with mock.patch.object(notify, "send_ticket_email", side_effect=self.email_result("failed: OSError: no internet")):
            for message in (agent.REPAIR, "💧 Leak / plumbing", "Wylie Hall", "1450"):
                ticket = self.say(message).ticket
        saved = self.store.get(ticket["code"])
        self.assertEqual(saved["email_status"], "failed: OSError: no internet")
        failed_tickets, failed_questions = self.store.failed_emails()
        self.assertEqual(([t["code"] for t in failed_tickets], failed_questions), ([ticket["code"]], []))

    def test_sent_ticket_email_is_saved_too(self):
        with mock.patch.object(notify, "send_ticket_email", side_effect=self.email_result("sent")):
            for message in (agent.REPAIR, "💧 Leak / plumbing", "Wylie Hall", "1450"):
                ticket = self.say(message).ticket
        self.assertEqual(self.store.get(ticket["code"])["email_status"], "sent")
        self.assertEqual(self.store.failed_emails(), ([], []))

    def test_failed_question_email_is_saved(self):
        with mock.patch("llm.chat_json", return_value=ai_said("question")), \
             mock.patch.object(notify, "send_handoff_email", side_effect=self.email_result("failed: timeout")):
            self.say("Can I talk to my RA about a roommate conflict that keeps getting worse?")
        self.assertEqual([h["code"] for h in self.store.failed_emails()[1]], [self.store.handoffs()[0]["code"]])

    def test_reset_demo_backs_up_first(self):
        """Reset demo saves a copy of the old tickets in backups/ first, and keeps the newest 10"""
        import sqlite3
        import tickets as ticket_module
        self.store.create("Wylie Hall", "1450", "A real-looking ticket staff would hate to lose")
        saved = self.store.reset_demo()
        self.assertEqual(saved.parent.name, "backups")
        copy = sqlite3.connect(saved)                    # (closed straight after: Windows can't delete open files)
        issues = [row[0] for row in copy.execute("SELECT issue FROM tickets")]
        copy.close()
        self.assertEqual(issues, ["A real-looking ticket staff would hate to lose"])
        for _ in range(ticket_module.KEEP_BACKUPS + 2):
            self.store.reset_demo()
        self.assertEqual(len(list(saved.parent.glob("tickets-before-reset-*.db"))), ticket_module.KEEP_BACKUPS)

    # ---------- student sign-in (v1.23) ----------
    def test_guest_repair_waits_for_sign_in_then_goes_in(self):
        """a guest reports a leak -> asked to sign in (report kept, no ticket yet); signing in sends it"""
        guest = {}
        with mock.patch.object(notify, "send_ticket_email") as send:
            for message in (agent.REPAIR, "💧 Leak / plumbing", "Wylie Hall"):
                self.agent.respond(message, guest)
            waiting = self.agent.respond("1450", guest)
            self.assertEqual(waiting.kind, "sign_in")
            self.assertEqual(self.store.all(), [], "no ticket until we know who to contact")
            send.assert_not_called()
            replies = self.agent.sign_in(guest, "Maria Garcia", "Maria.Garcia.Demo@avila.edu")
        self.assertIn("Hi Maria!", replies[0].text)
        ticket = replies[1].ticket
        self.assertEqual((ticket["building"], ticket["room"]), ("Wylie Hall", "1450"))
        self.assertEqual((ticket["student_name"], ticket["student_email"]), ("Maria Garcia", "maria.garcia.demo@avila.edu"))
        send.assert_called_once()

    def test_guests_can_still_ask_and_get_emergency_help(self):
        """no sign-in needed for questions, emergencies (smoke, no heat) or a person"""
        self.assertEqual(self.agent.respond("Can my friend stay over this weekend?", {}).kind, "answer")
        smoke = self.agent.respond("There's smoke coming from an outlet in Buchanan 520", {})
        self.assertEqual((smoke.kind, smoke.ticket["urgency"]), ("emergency", "emergency"))
        self.assertEqual(smoke.ticket["student_name"], None)
        guest = {}
        self.agent.respond("My heater isn't working", guest)
        no_heat = self.agent.respond("Thompson 1230", guest)
        self.assertEqual(no_heat.kind, "sign_in", "heating is a normal (urgent) repair: it needs a sign-in")

    def test_sign_in_brings_back_earlier_tickets(self):
        """signed in on another device -> 'Check my ticket' finds the ticket made earlier; 'my room' is offered"""
        with self.sink(room="1460"):
            code = self.say("My sink is leaking, Wylie 1460").ticket["code"]
        phone = {}
        replies = self.agent.sign_in(phone, "Test Student", "TEST.student@avila.edu")
        self.assertIn("1 open ticket", replies[0].text)
        self.assertIn(code, self.agent.respond(agent.MY_TICKET, phone).text)
        self.agent.respond(agent.REPAIR, phone)
        self.assertEqual(self.agent.respond("🧊 Appliance", phone).options[0], "📍 Wylie Hall, room 1460")

    def test_my_room_button(self):
        """a demo student's room is one tap: '📍 Thompson Hall, room 1230' -> ticket, zero AI calls"""
        state = {}
        self.agent.sign_in(state, "Maria Garcia", "maria.garcia.demo@avila.edu", ("Thompson Hall", "1230"))
        json_off, chat_off = self.no_ai()
        with json_off, chat_off:
            self.agent.respond(agent.REPAIR, state)
            options = self.agent.respond("💧 Leak / plumbing", state).options
            self.assertEqual(options[0], "📍 Thompson Hall, room 1230")
            done = self.agent.respond(options[0], state)
        self.assertEqual((done.ticket["building"], done.ticket["room"], done.ticket["student_name"]),
                         ("Thompson Hall", "1230", "Maria Garcia"))

    def test_student_details_never_reach_the_ai(self):
        """the AI sees the conversation and the repair, never the student's name or email"""
        sent = []
        with mock.patch("llm.chat_json", side_effect=lambda messages, problems=None: sent.append(messages)
                        or ai_said("maintenance", issue="Sink leaking", building="Wylie Hall", room="1460")):
            self.say("My sink is leaking, Wylie 1460")
        self.assertNotIn("test.student@avila.edu", str(sent))
        self.assertNotIn("Test Student", str(sent))

    def test_demo_students_have_free_valid_rooms(self):
        """demo students' rooms are real and have no sample ticket, so a demo repair is always new"""
        self.store.reset_demo()
        taken = {(t["building"], t["room"]) for t in self.store.all()}
        for demo in config.DEMO_STUDENTS:
            self.assertEqual(agent.hall_for_room(demo["room"]), demo["building"], demo["name"])
            self.assertNotIn((demo["building"], demo["room"]), taken, demo["name"])
            self.assertTrue(demo["email"].endswith("@avila.edu"))

    def test_staff_email_says_who_reported_it(self):
        ticket = self.store.create("Wylie Hall", "1460", "Sink leaking", student_name="Maria Garcia",
                                   student_email="maria.garcia.demo@avila.edu")
        self.assertIn("Reported by: Maria Garcia <maria.garcia.demo@avila.edu>", notify.ticket_email(ticket).get_content())

    # ---------- privacy: students see only their own tickets (v1.26) ----------
    def test_cannot_look_up_someone_elses_ticket(self):
        """someone else's ticket number -> the same 'couldn't find' answer as a number that doesn't exist"""
        theirs = self.store.create("Wylie Hall", "1460", "Sink leaking", student_email="someone.else@avila.edu")["code"]
        other = self.say(f"What's the status of {theirs}?")
        missing = self.say("What's the status of AV-9999?")
        self.assertIn(f"I couldn't find {theirs} among your tickets", other.text)
        self.assertNotIn("Sink leaking", other.text)
        self.assertIsNone(other.ticket, "no ticket card either")
        self.assertEqual(other.text.replace(theirs, "X"), missing.text.replace("AV-9999", "X"),
                         "exists or not: the same answer, so numbers can't be probed")
        self.assertNotIn(theirs, self.state["seen"], "and this chat doesn't watch it")

    def test_guest_sees_tickets_from_their_own_chat_only(self):
        """a guest's emergency ticket is theirs in that chat; another guest can't see it"""
        guest, stranger = {}, {}
        code = self.agent.respond("There's smoke coming from an outlet in Buchanan 520", guest).ticket["code"]
        self.assertEqual(self.agent.respond(f"What's the status of {code}?", guest).kind, "status")
        refused = self.agent.respond(f"What's the status of {code}?", stranger)
        self.assertIn("sign in at the top with the Avila email you used", refused.text)
        self.assertIsNone(refused.ticket)

    def test_signed_in_student_finds_their_ticket_by_number_on_any_device(self):
        code = self.store.create("Wylie Hall", "1460", "Sink leaking", student_email="maria.garcia.demo@avila.edu")["code"]
        phone = {}
        self.agent.sign_in(phone, "Maria Garcia", "maria.garcia.demo@avila.edu")
        reply = self.agent.respond(f"What's the status of {code}?", phone)
        self.assertIn(f"Ticket {code} (Sink leaking", reply.text)

    def test_roommate_can_follow_the_ticket_they_joined(self):
        with self.sink(room="1460"):
            code = self.say("My sink is leaking, Wylie 1460").ticket["code"]
        roommate = signed_in("Roommate", "roommate@avila.edu")
        with self.sink(room="1460", issue="Sink is leaking"):
            self.agent.respond("Our sink is leaking, Wylie 1460", roommate)
        self.assertIn(f"Ticket {code}", self.agent.respond(f"What's the status of {code}?", roommate).text)

    def test_ticket_email_content_and_sending(self):
        """the email says what, where, how urgent and the deadline, and goes to TICKET_EMAIL_TO"""
        ticket = self.store.create("Thompson Hall", "1214", "Heater not working", "Heating/AC", "urgent",
                                   channel="voice", student_message="My heater isn't working")
        results = []
        with self.email_settings(), mock.patch("smtplib.SMTP") as smtp:
            self.assertTrue(notify.send_ticket_email(ticket, on_done=results.append, background=False))
        server = smtp.return_value.__enter__.return_value
        server.login.assert_called_once_with("team@gmail.com", "fake app password")
        email = server.send_message.call_args.args[0]
        self.assertEqual(email["To"], "staff@example.edu")
        self.assertIn(ticket["code"], email["Subject"])
        self.assertIn("URGENT", email["Subject"])
        self.assertIn("Thompson Hall, room 1214", email.get_content())
        self.assertIn("My heater isn't working", email.get_content())
        self.assertEqual(results, ["sent"])

    def test_no_email_settings_no_email(self):
        """email not set up in .env -> nothing is sent, and the ticket still works"""
        ticket = self.store.create("Wylie Hall", "1408", "Sink leaking")
        with mock.patch("smtplib.SMTP") as smtp:
            self.assertFalse(notify.send_ticket_email(ticket, background=False))
        smtp.assert_not_called()

    def test_failed_email_never_breaks_anything(self):
        """wrong password or no internet -> 'failed: ...' in the log, no crash"""
        ticket = self.store.create("Wylie Hall", "1408", "Sink leaking")
        results = []
        with self.email_settings(), mock.patch("smtplib.SMTP", side_effect=OSError("no internet")):
            notify.send_ticket_email(ticket, on_done=results.append, background=False)
        self.assertTrue(results[0].startswith("failed: OSError"))

    def test_every_turn_is_logged(self):
        """every turn goes into the conversation log (here: the temporary test log)"""
        self.say("Can my friend stay over this weekend?")
        self.assertIn("Can my friend stay over this weekend?",
                      agent.LOG_FILE.read_text(encoding="utf-8").splitlines()[-1])


class Voice(unittest.TestCase):
    """Mic checks that don't need Whisper."""

    def test_silent_recording_is_detected(self):
        self.assertLess(voice.loudness(wav(0.0)), voice.SILENT)

    def test_normal_recording_passes(self):
        self.assertGreater(voice.loudness(wav(0.2)), voice.SILENT)

    def test_pause_before_speaking_still_counts(self):
        """3 seconds of silence, then quiet speech: still heard (the old average-loudness check said 'silent')"""
        self.assertGreater(voice.loudness(wav(0.01, seconds=0.3, silence_before=3)), voice.SILENT)

    def test_whisper_phantom_phrases_are_caught(self):
        for ghost in ["", "you", "Thank you.", "Thank you. Thank you.", "¡Gracias!",
                      "Subtítulos realizados por la comunidad de Amara.org"]:
            self.assertTrue(voice.is_ghost(ghost), ghost)
        for real in ["My heater isn't working", "Thank you so much for fixing my heater", "322", "Room 214."]:
            self.assertFalse(voice.is_ghost(real), real)


class Screens(unittest.TestCase):
    """The real Streamlit pages, run by AppTest (a headless browser stand-in)."""

    def setUp(self):
        TicketStore().clear()

    def chat(self, *messages, sign_in=True):
        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
        at.run()
        if sign_in:                                    # one tap on the first demo student
            at.button(key="demo_student_0").click().run()
        for message in messages:
            at.chat_input[0].set_value(message).run()
        self.assertFalse(at.exception, at.exception)
        return at

    @staticmethod
    def last_reply(at) -> str:
        return "\n".join(m.value for m in at.chat_message[-1].markdown)

    def dashboard(self):
        at = AppTest.from_file(str(ROOT / "views" / "staff_dashboard.py"), default_timeout=60)
        at.run()
        self.assertFalse(at.exception, at.exception)
        return at

    def test_chat_answers_with_sources(self):
        """(a) on screen: the answer shows a 'Sources: ... page' line"""
        reply = self.last_reply(self.chat("Can my friend stay over this weekend?"))
        self.assertIn("(Handbook p.", reply)
        self.assertIn("Source: Avila Housing Handbook", reply)

    def test_repair_ticket_appears_on_the_dashboard(self):
        """(b) on screen: a repair made in the chat shows up on the staff dashboard"""
        reply = self.last_reply(self.chat("My heater isn't working", "Thompson 1214"))
        self.assertIn("<span class='tcode'>AV-", reply)
        board = self.dashboard()
        self.assertEqual(next(m.value for m in board.metric if m.label == "Open tickets"), "1")
        self.assertIn("Thompson Hall 1214", board.dataframe[0].value["Where"].tolist())

    def test_reset_demo_restarts_numbering_and_loads_samples(self):
        """task 6: Reset demo -> only the 12 sample tickets, numbered AV-1001..AV-1012, next is AV-1013"""
        store = TicketStore()
        store.create("Wylie Hall", "1408", "Old test ticket")
        board = self.dashboard()
        next(b for b in board.button if b.label == "Yes, reset the demo").click().run()
        self.assertFalse(board.exception, board.exception)
        self.assertEqual(sorted(t["code"] for t in store.all()), [f"AV-{1001 + i}" for i in range(12)])
        self.assertTrue(any("next new ticket is AV-1013" in s.value for s in board.success))
        self.assertEqual(store.create("Thompson Hall", "1214", "New")["code"], "AV-1013")

    def test_phone_qr_code_on_the_dashboard(self):
        """phones: with an online address, the dashboard shows a QR code to the student page"""
        with mock.patch.dict(os.environ, {"APP_URL": "https://avila-housing.streamlit.app/staff_dashboard"}):
            import phone_link
            self.assertEqual(phone_link.app_url(), "https://avila-housing.streamlit.app")
            captions = " ".join(c.value for c in self.dashboard().caption)
        self.assertIn("Scan to open on your phone", captions)
        self.assertNotIn("streamlit.app", captions, "the QR is enough; no raw link on screen")

    def test_no_qr_code_for_this_computer_only(self):
        """phones can't open 'localhost', so offline the dashboard explains how to get a phone link"""
        with mock.patch.dict(os.environ, {"APP_URL": "http://localhost:8501"}):
            captions = " ".join(c.value for c in self.dashboard().caption)
        self.assertIn("put the app online first", captions)

    def locked_dashboard(self):
        with mock.patch.object(config, "STAFF_PASSWORD", "test-staff-pass"):
            at = AppTest.from_file(str(ROOT / "views" / "staff_dashboard.py"), default_timeout=60)
            at.run()
        self.assertFalse(at.exception, at.exception)
        return at

    def test_dashboard_is_locked_without_the_password(self):
        """staff lock: with a password set, the dashboard shows no tickets and no Reset button until it's typed"""
        TicketStore().create("Wylie Hall", "1450", "Sink leaking")
        at = self.locked_dashboard()
        self.assertEqual(len(at.dataframe), 0, "no ticket table before the password")
        self.assertEqual(len(at.metric), 0, "no counters before the password")
        self.assertFalse(any(b.label == "Yes, reset the demo" for b in at.button), "no Reset demo before the password")
        self.assertEqual(at.text_input[0].label, "Staff password")

    def test_wrong_staff_password_stays_locked(self):
        at = self.locked_dashboard()
        with mock.patch.object(config, "STAFF_PASSWORD", "test-staff-pass"):
            at.text_input[0].input("guess")
            at.button[0].click().run()
        self.assertIn("Wrong password.", [e.value for e in at.error])
        self.assertEqual(len(at.metric), 0)

    def test_right_staff_password_opens_the_dashboard(self):
        TicketStore().create("Wylie Hall", "1450", "Sink leaking")
        at = self.locked_dashboard()
        with mock.patch.object(config, "STAFF_PASSWORD", "test-staff-pass"):
            at.text_input[0].input("test-staff-pass")
            at.button[0].click().run()
        self.assertFalse(at.exception, at.exception)
        self.assertEqual(next(m.value for m in at.metric if m.label == "Open tickets"), "1")
        self.assertTrue(any(b.label == "Yes, reset the demo" for b in at.button))

    def test_no_staff_password_warns(self):
        """no STAFF_PASSWORD in .env -> the dashboard still opens (for practice) but says it's unlocked"""
        captions = " ".join(c.value for c in self.dashboard().caption)
        self.assertIn("No staff password set", captions)

    def test_resolved_on_the_dashboard_shows_in_the_chat(self):
        """on screen: the student reports a repair; staff resolve it; the chat shows the update with Yes/No"""
        at = self.chat("My heater isn't working", "Thompson 1214")
        code = TicketStore().all()[0]["code"]
        TicketStore().update_status(code, "Resolved", assigned_to="Heating & AC")
        at.run()                                       # what the 5-second check does by itself
        self.assertFalse(at.exception, at.exception)
        self.assertIn(f"Update: ticket {code}", self.last_reply(at))
        # (Streamlit shows a button's leading emoji as its icon, so the options read without it)
        self.assertEqual(list(at.pills[0].options), ["Yes, it's fixed", "No, still broken"])
        at.pills[0].set_value(agent.FIXED_YES).run()
        self.assertFalse(at.exception, at.exception)
        self.assertIn("closed", self.last_reply(at))
        self.assertEqual(TicketStore().get(code)["student_feedback"], "fixed")

    @staticmethod
    def notes(board) -> str:
        """the dashboard's coloured notes (emergency, waiting, failed email, sample data) are HTML blocks"""
        return " ".join(m.value for m in board.markdown if "class='note" in m.value)

    def open_on_dashboard(self, code: str):
        """what clicking a table row (or Open on a board card) does: the ticket's panel opens"""
        board = self.dashboard()
        board.session_state["open_ticket"] = code
        board.run()
        self.assertFalse(board.exception, board.exception)
        return board

    def test_assign_on_the_dashboard(self):
        """on screen: open a ticket, pick a status and a team, Save -> saved, and the table shows it"""
        code = TicketStore().create("Wylie Hall", "1450", "Sink leaking")["code"]
        board = self.open_on_dashboard(code)
        self.assertTrue(any("<div class='tp-issue'>Sink leaking</div>" in m.value for m in board.markdown))
        board.selectbox(key=f"status_{code}").set_value("Assigned")
        board.selectbox(key=f"team_{code}").set_value("Plumbing")
        board.button(key=f"save_{code}").click().run()
        self.assertFalse(board.exception, board.exception)
        t = TicketStore().get(code)
        self.assertEqual((t["status"], t["assigned_to"]), ("Assigned", "Plumbing"))
        self.assertTrue(any(f"Saved: {code} is now Assigned, assigned to Plumbing." in s.value for s in board.success))
        self.assertIn("Assigned · Plumbing", board.dataframe[0].value["Status"].tolist())

    def test_open_ticket_pauses_live_updates_and_closes(self):
        """an open ticket stops the 5-second redraw (so menus don't close under the mouse); Close resumes it"""
        code = TicketStore().create("Wylie Hall", "1450", "Sink leaking")["code"]
        board = self.open_on_dashboard(code)
        self.assertTrue(any("paused while a ticket is open" in c.value for c in board.caption))
        board.button(key="close_ticket").click().run()
        self.assertFalse(board.exception, board.exception)
        self.assertIsNone(board.session_state["open_ticket"])
        self.assertFalse(any("<div class='tp-issue'>" in m.value for m in board.markdown), "the panel is gone")
        self.assertFalse(any("paused" in c.value for c in board.caption))

    def test_board_card_open_button_opens_the_ticket(self):
        TicketStore().reset_demo()
        board = self.dashboard()
        board.session_state["view"] = "Board"
        board.run()
        board.button(key="open_AV-1012").click().run()
        self.assertFalse(board.exception, board.exception)
        self.assertEqual(board.session_state["open_ticket"], "AV-1012")
        self.assertTrue(any("<div class='tp-issue'>" in m.value for m in board.markdown))

    def test_ticket_panel_shows_the_students_words_safely(self):
        code = TicketStore().create("Wylie Hall", "1450", "Sink leaking", "Plumbing",
                                    student_message="<script>x</script> it drips")["code"]
        panel = " ".join(m.value for m in self.open_on_dashboard(code).markdown)
        self.assertIn("&lt;script&gt;x&lt;/script&gt; it drips", panel)
        self.assertNotIn("<script>", panel)

    def test_dashboard_is_emoji_free(self):
        import re as regex
        TicketStore().reset_demo()
        board = self.dashboard()
        shown = " ".join([m.value for m in board.markdown] + [c.value for c in board.caption]
                         + [b.label for b in board.button] + [m.label for m in board.metric]
                         + board.dataframe[0].value["Flag"].tolist())
        self.assertFalse(regex.findall("[\U0001F300-\U0001FAFF☀-➿]", shown))

    def test_reopened_flag_on_the_dashboard(self):
        store = TicketStore()
        code = store.create("Wylie Hall", "1450", "Sink leaking")["code"]
        store.update_status(code, "Resolved")
        store.record_feedback(code, fixed=False)
        self.assertIn("Reopened", self.dashboard().dataframe[0].value["Flag"].tolist())

    def test_dashboard_summary_tiles(self):
        """step 5: after Reset demo the dashboard shows response time, time to fix, on time, confirmed"""
        TicketStore().reset_demo()
        tiles = {m.label: m.value for m in self.dashboard().metric}
        self.assertEqual(tiles["Open tickets"], "7")
        self.assertEqual(tiles["Resolved"], "5")
        self.assertEqual(tiles["Avg response time"], "9.1 hours")
        self.assertEqual(tiles["Avg time to fix"], "5.1 days")
        self.assertEqual(tiles["Fixed on time"], "4 of 5")
        self.assertEqual(tiles["Confirmed by students"], "4 of 5")

    def test_report_count_on_the_dashboard(self):
        store = TicketStore()
        code = store.create("Wylie Hall", "1450", "Sink leaking", "Plumbing")["code"]
        store.add_report(code, "normal", "Our sink is leaking")
        self.assertIn("Sink leaking · 2 reports", self.dashboard().dataframe[0].value["Issue"].tolist())

    def test_answer_a_question_on_the_dashboard(self):
        """on screen: Reset demo -> 1 sample question waiting (warning at the top); answer it -> sent"""
        TicketStore().reset_demo()
        board = self.dashboard()
        self.assertIn("1 student waiting for a person", self.notes(board))
        board.text_area[0].input("Yes, with your RA's OK - paint it back before move-out.")
        next(b for b in board.button if b.label == "Send answer").click().run()
        self.assertFalse(board.exception, board.exception)
        self.assertEqual(TicketStore().handoffs()[0]["status"], "Answered")
        self.assertTrue(any("Answer sent for Q-1001" in s.value for s in board.success), "Reset demo restarts Q-1001")
        self.assertNotIn("waiting for a person", self.notes(board))

    def test_staff_answer_shows_in_the_chat_on_screen(self):
        at = self.chat("Can I talk to my RA about a roommate conflict that keeps getting worse?")
        code = TicketStore().handoffs()[0]["code"]
        self.assertIn(code, self.last_reply(at))
        TicketStore().answer_handoff(code, "Your RA will meet you tonight at 7.")
        at.run()                                       # what the 5-second check does by itself
        self.assertFalse(at.exception, at.exception)
        self.assertIn(f"Housing staff answered your question ({code}): Your RA will meet you tonight at 7.",
                      self.last_reply(at))

    def test_failed_emails_warning_and_retry_on_the_dashboard(self):
        """a failed email shows as a warning naming the ticket; Retry sends it again and the warning goes"""
        store = TicketStore()
        code = store.create("Wylie Hall", "1450", "Sink leaking")["code"]
        store.record_email(code, "failed: SMTPAuthenticationError: (535, b'Username and Password not accepted')")
        board = self.dashboard()
        warnings = self.notes(board)
        self.assertIn(f"The email to staff failed for {code}", warnings)
        self.assertIn("Gmail rejected the email login", warnings, "the reason in plain words")
        with mock.patch.object(notify, "send_ticket_email",
                               side_effect=lambda ticket, on_done=None, **kw: on_done("sent")) as send:
            next(b for b in board.button if b.label == "Retry emails").click().run()
        self.assertFalse(board.exception, board.exception)
        self.assertEqual(send.call_args.args[0]["code"], code)
        self.assertEqual(store.get(code)["email_status"], "sent")
        board.run()
        self.assertNotIn("email to staff failed", self.notes(board))

    def test_reset_demo_says_where_the_backup_is(self):
        board = self.dashboard()
        next(b for b in board.button if b.label == "Yes, reset the demo").click().run()
        self.assertTrue(any("Backup saved: data/backups/tickets-before-reset-" in s.value for s in board.success))

    def test_sign_in_on_screen(self):
        """on screen: the emergency line shows before sign-in; a bad email is refused; a demo student signs in"""
        at = self.chat(sign_in=False)
        self.assertTrue(any("No sign-in needed" in m.value for m in at.markdown))
        inputs = {i.label: i for i in at.text_input}
        inputs["Your name"].input("Maria")
        inputs["Avila email"].input("maria@gmail.com")
        next(b for b in at.button if b.label == "Sign in").click().run()
        self.assertIn("Please use your @avila.edu email.", [e.value for e in at.error])
        at.button(key="demo_student_1").click().run()
        self.assertFalse(at.exception, at.exception)
        self.assertTrue(any("Signed in as **Jordan Lee**" in c.value for c in at.caption))
        self.assertIn("Hi Jordan! You're signed in.", self.last_reply(at))

    def test_guest_repair_on_screen_opens_sign_in_then_sends(self):
        at = self.chat(sign_in=False)
        for tap in [agent.REPAIR, "💧 Leak / plumbing", "Wylie Hall"]:
            at.pills[0].set_value(tap).run()
        at.chat_input[0].set_value("1460").run()
        self.assertIn("please sign in", self.last_reply(at))
        self.assertEqual(TicketStore().all(), [])
        at.button(key="demo_student_0").click().run()
        self.assertFalse(at.exception, at.exception)
        self.assertIn("<span class='tcode'>AV-", self.last_reply(at))
        self.assertEqual(TicketStore().all()[0]["student_name"], "Maria Garcia")

    def test_dashboard_labels_sample_data(self):
        TicketStore().reset_demo()
        board = self.dashboard()
        self.assertIn("<b>Sample data:</b> 12 of these tickets", self.notes(board))
        self.assertIn("Sample", board.dataframe[0].value["Student"].tolist())

    def card_html(self, at) -> str:
        return next(m.value for m in at.chat_message[-1].markdown if "tcard" in m.value)

    def test_ticket_card_has_a_progress_tracker(self):
        """on screen: a new ticket's card shows Submitted as the current step, then follows staff updates"""
        at = self.chat("My heater isn't working", "Thompson 1230")
        card = self.card_html(at)
        self.assertIn("class='tstep now'><span class='tdot'></span>Submitted", card)
        self.assertIn("Due by", card)
        code = TicketStore().all()[0]["code"]
        TicketStore().update_status(code, "In Progress", assigned_to="Heating & AC")
        at.run()                                       # the 5-second check posts the update with its card
        card = self.card_html(at)
        self.assertIn("class='tstep done'><span class='tdot'>✓</span>Assigned", card)
        self.assertIn("class='tstep now'><span class='tdot'></span>In Progress", card)
        self.assertIn("Heating &amp; AC", card)

    def test_ticket_card_text_cannot_inject_html(self):
        """what a student typed is shown as text, never run as code on the page"""
        code = TicketStore().create("Wylie Hall", "1460", "<img src=x onerror=alert(1)> sink", "Plumbing",
                                    student_email=config.DEMO_STUDENTS[0]["email"])["code"]   # signed in as her
        card = self.card_html(self.chat(f"What's the status of {code}?"))
        self.assertIn("&lt;img src=x onerror=alert(1)&gt; sink", card)
        self.assertNotIn("<img", card)

    def test_board_view_shows_the_pipeline(self):
        """dashboard Board view: one column per status with its count, tickets as cards (resolved included)"""
        TicketStore().reset_demo()
        board = self.dashboard()
        board.session_state["view"] = "Board"
        board.run()
        self.assertFalse(board.exception, board.exception)
        html_parts = " ".join(m.value for m in board.markdown)
        for status, count in [("Submitted", 3), ("Assigned", 3), ("In Progress", 1), ("Resolved", 5)]:
            self.assertIn(f"<div class='bhead'>{status}<span>{count}</span></div>", html_parts)
        self.assertIn("AV-1012", html_parts)
        self.assertEqual(len(board.dataframe), 0, "the board replaces the table")

    def test_how_it_works_page(self):
        """the explainer page loads and covers the flow, safety, privacy and the pilot"""
        at = AppTest.from_file(str(ROOT / "views" / "how_it_works.py"), default_timeout=60)
        at.run()
        self.assertFalse(at.exception, at.exception)
        text = " ".join(m.value for m in at.markdown)
        for part in ["Rules decide", "Emergencies first", "Never makes up a policy", "Names stay out of the AI",
                     "One hall, one semester", config.CAMPUS_SAFETY_PHONE]:
            self.assertIn(part, text)

    def test_first_page_is_calm_and_emoji_free(self):
        """the first page: header, one question, the emergency line - and no emoji anywhere on it"""
        import re as regex
        at = self.chat(sign_in=False)
        shown = " ".join([m.value for m in at.markdown] + [c.value for c in at.caption])
        self.assertIn("How can we help?", shown)
        self.assertIn("AVILA UNIVERSITY", shown)
        self.assertIn(config.CAMPUS_SAFETY_PHONE, shown)
        emoji = regex.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")
        self.assertFalse(emoji.findall(shown), "no emoji in the page text")
        labels = list(at.pills[0].options)                  # the buttons as shown on screen
        self.assertEqual(labels[0], "Report a repair")
        self.assertFalse(any(emoji.findall(label) for label in labels))

    def test_hero_goes_away_once_the_conversation_starts(self):
        at = self.chat("Can my friend stay over this weekend?")
        self.assertFalse(any("How can we help?" in m.value for m in at.markdown))

    def test_emergency_alert_on_the_dashboard(self):
        """(d) on screen: an emergency shows as a red alert at the top of the dashboard"""
        self.chat("There's smoke coming from an outlet in Buchanan 502")
        alerts = self.notes(self.dashboard())
        self.assertIn("note red'><b>EMERGENCY AV-", alerts)
        self.assertIn("Buchanan Hall, room 502", alerts)

    def test_tap_through_a_repair_on_screen(self):
        """(b) on screen: tap the buttons, type the room, and the ticket card appears"""
        at = self.chat()
        for tap in [agent.REPAIR, "💧 Leak / plumbing", "Wylie Hall"]:
            at.pills[0].set_value(tap).run()
            self.assertFalse(at.exception, at.exception)
        self.assertIn("room number in Wylie Hall", self.last_reply(at))
        at.chat_input[0].set_value("1408").run()
        self.assertIn("<span class='tcode'>AV-", self.last_reply(at))
        self.assertEqual(len(at.pills), 1, "buttons only under the latest answer")

    def record(self, audio: bytes):
        at = self.chat(sign_in=False)                  # the mic needs no sign-in
        at.audio_input[0].set_value(("clip.wav", audio, "audio/wav")).run()
        self.assertFalse(at.exception, at.exception)
        return at

    def test_mic_has_a_permission_tip(self):
        """(b) on screen: the mic's ⓘ tip explains how to allow the microphone"""
        self.assertIn("set Microphone to Allow", self.chat().audio_input[0].help)

    def test_voice_recording_reaches_the_assistant(self):
        """(b) on screen: a recording is transcribed, shown with 🎤, and answered"""
        at = self.record(wav(0.2))
        said = [m.markdown[0].value for m in at.chat_message if m.name == "user"]
        self.assertEqual(said, ["The heater in my room is not working"])
        self.assertIn("Voice message", [c.value for c in at.chat_message[1].caption])
        self.assertIn("hall", self.last_reply(at).lower())

    def test_silent_recording_shows_a_mic_warning_and_is_logged(self):
        """(b) on screen: a silent recording gets a mic warning, and the attempt is in the log"""
        at = self.record(wav(0.0))
        self.assertIn("couldn't hear anything", " ".join(w.value for w in at.warning))
        self.assertEqual(len(at.chat_message), 1, "only the greeting - nothing was sent to the assistant")
        logged = agent.LOG_FILE.read_text(encoding="utf-8").splitlines()[-1]
        self.assertIn('"mic_problem": "I couldn\'t hear anything', logged)


if __name__ == "__main__":
    unittest.main(verbosity=2)
