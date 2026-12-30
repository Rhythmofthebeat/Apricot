"""Run:  .venv/bin/python tests/test_live_interview.py
Pure tests for the live-interview transcript builder - no Flask, no DB, no network."""
import importlib.util
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "live_interview", Path(__file__).resolve().parent.parent / "website" / "live_interview.py")
li = importlib.util.module_from_spec(spec)
spec.loader.exec_module(li)

failed = 0


def check(name, cond):
    global failed
    print("PASS" if cond else "FAIL", name)
    failed += 0 if cond else 1


t = li.LiveTranscript()
# Interviewer asks Q1; candidate answers; the candidate's transcription lands
# AFTER the interviewer has already started Q2 - order must still be Q1, A1, Q2.
t.handle({"type": "conversation.item.added", "item": {"id": "a1"}})
t.handle({"type": "response.output_audio_transcript.done", "item_id": "a1", "transcript": "Tell me about yourself."})
t.handle({"type": "conversation.item.added", "item": {"id": "u1"}, "previous_item_id": "a1"})
t.handle({"type": "conversation.item.added", "item": {"id": "a2"}, "previous_item_id": "u1"})
t.handle({"type": "response.output_audio_transcript.done", "item_id": "a2", "transcript": "And why this role?"})
changed = t.handle({"type": "conversation.item.input_audio_transcription.completed",
                    "item_id": "u1", "transcript": " I built payment systems. "})
check("transcription event reports a change", changed is True)
check("late candidate transcript keeps conversation order",
      [(e["role"], e["text"]) for e in t.log()] == [
          ("assistant", "Tell me about yourself."), ("user", "I built payment systems."),
          ("assistant", "And why this role?")])
check("empty transcript ignored", t.handle({"type": "conversation.item.input_audio_transcription.completed",
                                            "item_id": "u2", "transcript": "  "}) is False)
check("not ending yet", t.ending is False)
t.handle({"type": "response.done", "response": {"output": [{"type": "function_call", "name": "end_interview"}]}})
check("end_interview tool call detected", t.ending is True)
t2 = li.LiveTranscript()
t2.handle({"type": "response.done", "response": {"output": [{"type": "function_call", "name": "other"}]}})
check("other tool calls don't end it", t2.ending is False)
check("unknown events are harmless", li.LiveTranscript().handle({"type": "session.updated"}) is False)
cfg = li.live_session_config("INSTR", "gpt-realtime", "marin")
check("session carries instructions + end tool", cfg["instructions"] == "INSTR" and cfg["tools"][0]["name"] == "end_interview")

# ── conduct limits ──
check("profanity detected", li.is_profane("this is bullshit, you idiot") and li.is_profane("Fuck off"))
check("ordinary words are not profanity",
      not li.is_profane("I managed a class of 30 and a Scunthorpe assistant, hell of a project, damn good results"))
check("severe check fails open with no key", li.is_severe("anything", None) is False)

tr = li.ConductTracker(None)
tr.add("shit"); tr.add("a normal answer"); tr.add("this is fucking stupid")
check("two profane turns do not end the interview", tr.strikes == 2 and not tr.should_end)
tr.add("bitch")
check("three profane turns end it", tr.should_end)
sv = li.ConductTracker("k")
orig = li.is_severe
li.is_severe = lambda text, key: "THREAT" in text
sv.add("normal"); check("clean turn is fine", not sv.should_end)
sv.add("THREAT here"); check("one severe turn alone does NOT end it (could be a mishearing)", not sv.should_end and sv.severe)
sv.add("shit"); check("a severe turn plus one more offence does", sv.should_end)

sent = []
class FakeWS:
    def send(self, m): sent.append(m)
sb = li.SidebandSession(1, "call", "k", 60, lambda t: None)
sb.transcript.entries["u1"] = {"role": "user", "text": "shit"}
sb.transcript.entries["u2"] = {"role": "user", "text": "fuck this"}
sb._screen_conduct(FakeWS())
check("two strikes: interview continues", not sent and not sb.conduct_end_at)
sb.transcript.entries["u3"] = {"role": "user", "text": "bitch"}
sb._screen_conduct(FakeWS())
check("third strike makes the interviewer close out", len(sent) == 1 and "end_interview" in sent[0])
check("a system note is recorded", sb.transcript.log()[-1] == {"role": "system_note", "text": li.CONDUCT_END_NOTE})
sb._screen_conduct(FakeWS())
check("close-out is only sent once", len(sent) == 1)
li.is_severe = orig

# ── registry / concurrency helpers ──
a = li.SidebandSession(101, "c1", "k", 60, lambda t: None)
b = li.SidebandSession(102, "c2", "k", 60, lambda t: None)
base_count = li.active_count()
li.register(a); li.register(b)
check("active sessions are counted", li.active_count() == base_count + 2 and li.is_active(101))
li.forget(a)
check("a finished session is forgotten", not li.is_active(101) and li.is_active(102))
other = li.SidebandSession(102, "c3", "k", 60, lambda t: None)
li.forget(other)   # a stale object must not evict the live one
check("forgetting a stale session leaves the current one", li.is_active(102))
li.pop(102)
check("pop removes it", li.active_count() == base_count)
sys.exit(1 if failed else 0)
