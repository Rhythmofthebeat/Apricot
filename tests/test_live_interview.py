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
sys.exit(1 if failed else 0)
