"""Live (real-time voice) interviewer for REAL, graded interviews.

Why this is server-brokered instead of handing the browser a key like the
practice mode does: a graded transcript must never come from the candidate's
browser (that is exactly the hole the recorded interview was hardened
against). So here:

  1. The browser sends its WebRTC offer to OUR server.
  2. The server creates the call with the real API key (so the interviewer's
     instructions - including the employer's private per-question notes - never
     reach the browser) and returns the answer SDP.
  3. The server attaches a "sideband" WebSocket to the same call and records the
     transcript itself from OpenAI's events, persisting it as it goes.
  4. Grading uses only that server-side log.

Nothing here touches the database except `persist_transcript`, and nothing
imports Flask at module level, so the event handling is unit-testable.
"""
import json
import logging
import threading
import time

import httpx

logger = logging.getLogger(__name__)

CALLS_URL = "https://api.openai.com/v1/realtime/calls"
SIDEBAND_URL = "wss://api.openai.com/v1/realtime?call_id={call_id}"
END_TOOL_NAME = "end_interview"

END_INTERVIEW_TOOL = {
    "type": "function",
    "name": END_TOOL_NAME,
    "description": (
        "Call this once, right after you have said your short closing line, when you have enough "
        "signal to evaluate the candidate. Do not call it before then."
    ),
    "parameters": {"type": "object", "properties": {}, "required": []},
}


def live_session_config(instructions, model, voice):
    """The Realtime session both the practice and the real interview use."""
    return {
        "type": "realtime",
        "model": model,
        "instructions": instructions,
        "audio": {
            "output": {"voice": voice},
            "input": {
                "transcription": {"model": "gpt-4o-transcribe", "language": "en"},
                # Semantic VAD at low eagerness waits for the candidate to finish a
                # thought rather than cutting in on a pause; they can still
                # interrupt the interviewer.
                "turn_detection": {
                    "type": "semantic_vad", "eagerness": "low",
                    "create_response": True, "interrupt_response": True,
                },
            },
        },
        "tools": [END_INTERVIEW_TOOL],
        "tool_choice": "auto",
    }


class LiveTranscript:
    """Builds the ordered conversation from Realtime server events.

    Transcription of the candidate's speech completes asynchronously, so it can
    arrive after the interviewer has already started its next reply. Items are
    therefore ordered by the conversation's own item chain (`previous_item_id`),
    not by when a transcript happens to land."""

    def __init__(self):
        self.order = []
        self.entries = {}
        self.ending = False

    def _note(self, item_id, previous_id=None):
        if not item_id or item_id in self.order:
            return
        if previous_id and previous_id in self.order:
            self.order.insert(self.order.index(previous_id) + 1, item_id)
        else:
            self.order.append(item_id)

    def handle(self, ev):
        """Apply one server event. Returns True when the transcript changed."""
        t = ev.get("type")
        if t in ("conversation.item.added", "conversation.item.created"):
            item = ev.get("item") or {}
            self._note(item.get("id"), ev.get("previous_item_id"))
            return False
        if t == "conversation.item.input_audio_transcription.completed":
            text = (ev.get("transcript") or "").strip()
            if text and ev.get("item_id"):
                self._note(ev["item_id"])
                self.entries[ev["item_id"]] = {"role": "user", "text": text}
                return True
            return False
        if t == "response.output_audio_transcript.done":
            text = (ev.get("transcript") or "").strip()
            if text and ev.get("item_id"):
                self._note(ev["item_id"])
                self.entries[ev["item_id"]] = {"role": "assistant", "text": text}
                return True
            return False
        if t == "response.done":
            for o in (ev.get("response") or {}).get("output") or []:
                if o.get("type") == "function_call" and o.get("name") == END_TOOL_NAME:
                    self.ending = True
            return False
        return False

    def log(self):
        """Ordered [{role, text}] for everything with a finished transcript."""
        ordered = [i for i in self.order if i in self.entries]
        ordered += [i for i in self.entries if i not in self.order]
        return [dict(self.entries[i]) for i in ordered]


def create_call(offer_sdp, session, api_key):
    """Create the call with the real key. Returns (answer_sdp, call_id)."""
    resp = httpx.post(
        CALLS_URL,
        headers={"Authorization": f"Bearer {api_key}"},
        files={
            "sdp": (None, offer_sdp, "application/sdp"),
            "session": (None, json.dumps(session), "application/json"),
        },
        timeout=20,
    )
    resp.raise_for_status()
    call_id = (resp.headers.get("Location") or "").rstrip("/").split("/")[-1]
    if not call_id:
        raise RuntimeError("Realtime call created but no call id was returned")
    return resp.text, call_id


def hangup(call_id, api_key):
    try:
        httpx.post(f"{CALLS_URL}/{call_id}/hangup",
                   headers={"Authorization": f"Bearer {api_key}"}, timeout=10)
    except Exception:
        logger.exception("Realtime hangup failed for %s", call_id)


class SidebandSession:
    """One interview's server-side listener. Lives in this process; everything
    that matters is persisted to the database as it happens, so another worker
    (or a crash) can still finalise from the stored log."""

    def __init__(self, application_id, call_id, api_key, max_seconds, persist):
        self.application_id = application_id
        self.call_id = call_id
        self.api_key = api_key
        self.max_seconds = max_seconds
        self.persist = persist          # callable(list_of_turns)
        self.transcript = LiveTranscript()
        self.stop = False
        self.ws = None
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True,
                                       name=f"live-interview-{self.application_id}")
        self.thread.start()

    def _run(self):
        from websockets.sync.client import connect
        deadline = time.monotonic() + self.max_seconds
        try:
            with connect(SIDEBAND_URL.format(call_id=self.call_id),
                         additional_headers={"Authorization": f"Bearer {self.api_key}"},
                         open_timeout=15) as ws:
                self.ws = ws
                while not self.stop:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        logger.info("Live interview %s hit its time cap", self.application_id)
                        hangup(self.call_id, self.api_key)
                        break
                    try:
                        raw = ws.recv(timeout=min(left, 5))
                    except TimeoutError:
                        continue
                    try:
                        ev = json.loads(raw)
                    except (TypeError, ValueError):
                        continue
                    if self.transcript.handle(ev):
                        try:
                            self.persist(self.transcript.log())
                        except Exception:
                            logger.exception("Could not persist live transcript for %s", self.application_id)
        except Exception:
            # Connection closed (normal when the call ends) or never opened.
            logger.info("Live interview sideband for %s ended", self.application_id, exc_info=True)

    def close(self):
        """Stop listening and hang the call up; wait briefly so the last
        transcript events are persisted before anyone grades from the log."""
        self.stop = True
        hangup(self.call_id, self.api_key)
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout=4)
        try:
            if self.ws:
                self.ws.close()
        except Exception:
            pass


_SESSIONS = {}
_LOCK = threading.Lock()


def register(session):
    with _LOCK:
        old = _SESSIONS.get(session.application_id)
        _SESSIONS[session.application_id] = session
    if old:
        old.stop = True
    return session


def pop(application_id):
    with _LOCK:
        return _SESSIONS.pop(application_id, None)
