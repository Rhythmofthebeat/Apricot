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
import re
import threading
import time

import httpx

logger = logging.getLogger(__name__)

CALLS_URL = "https://api.openai.com/v1/realtime/calls"
SIMLI_TOKEN_URL = "https://api.simli.ai/compose/token"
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
                # Cuts background noise/room echo, which speech recognition otherwise
                # sometimes "hears" as words (even in another language).
                "noise_reduction": {"type": "near_field"},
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
        self.notes = []   # system notes (e.g. ended for conduct), appended after the turns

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
        return [dict(self.entries[i]) for i in ordered] + [
            {"role": "system_note", "text": n} for n in self.notes]


# ── Conduct limits ──────────────────────────────────────────────────────────
# Profanity is a cheap word-list check (the moderation model deliberately
# doesn't flag ordinary swearing); harassment, hate, sexual and violent content
# goes to OpenAI's moderation endpoint. Both are counted by the SERVER, so the
# candidate can't talk the interviewer out of enforcing them.
MODERATION_URL = "https://api.openai.com/v1/moderations"
PROFANITY_RE = re.compile(
    r"\b(fuck\w*|motherfuck\w*|shit\w*|bullshit|bitch\w*|asshole\w*|dumbass|jackass|cunt\w*|bastard\w*"
    r"|dickhead|prick|wanker|twat|piss\s?off)\b", re.IGNORECASE)
SEVERE_CATEGORIES = ("harassment", "harassment/threatening", "hate", "hate/threatening",
                     "sexual", "sexual/minors", "violence", "violence/graphic")
PROFANITY_STRIKES_TO_END = 3
CONDUCT_END_NOTE = ("The interview was ended early by the system because of repeated or serious "
                    "inappropriate language from the candidate.")


def is_profane(text):
    return bool(PROFANITY_RE.search(text or ""))


def is_severe(text, api_key):
    """True if the moderation model flags the text for a severe category.
    Fails OPEN (False) on any error - a moderation outage must never end or
    fail someone's interview."""
    if not api_key or not (text or "").strip():
        return False
    try:
        r = httpx.post(MODERATION_URL, headers={"Authorization": f"Bearer {api_key}"},
                       json={"model": "omni-moderation-latest", "input": text[:4000]}, timeout=8)
        r.raise_for_status()
        cats = (r.json().get("results") or [{}])[0].get("categories") or {}
        return any(cats.get(c) for c in SEVERE_CATEGORIES)
    except Exception:
        logger.warning("Moderation check failed; treating as clean", exc_info=True)
        return False


class ConductTracker:
    """Counts offences across an interview. Feed it each candidate turn."""

    def __init__(self, api_key=None):
        self.api_key = api_key
        self.strikes = 0
        self.severe = False

    def add(self, text):
        if is_profane(text):
            self.strikes += 1
        if is_severe(text, self.api_key):
            # Speech recognition can mishear noise or silence as something awful,
            # so a single flagged turn must not end a candidate's interview: it
            # counts as two strikes, and it takes a third to end it.
            self.severe = True
            self.strikes += 2

    @property
    def should_end(self):
        return self.strikes >= PROFANITY_STRIKES_TO_END


def conduct_review(user_texts, api_key=None):
    """Convenience for the recorded flow: a tracker fed every candidate turn."""
    t = ConductTracker(api_key)
    for text in user_texts:
        t.add(text)
    return t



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


def mint_avatar_token(simli_key, face_id, max_seconds):
    """A short-lived Simli session token (valid 5 minutes) for the video avatar.
    The API key stays here; the browser only ever receives the token. The
    session itself is capped so a forgotten tab can't keep billing minutes."""
    r = httpx.post(
        SIMLI_TOKEN_URL, headers={"x-simli-api-key": simli_key}, timeout=10,
        json={"faceId": face_id, "maxSessionLength": int(max_seconds), "maxIdleTime": 60,
              "handleSilence": True},
    )
    r.raise_for_status()
    token = r.json().get("session_token")
    if not token:
        raise RuntimeError("Simli returned no session token")
    return token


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
        self.conduct = ConductTracker(api_key)
        self._screened = set()
        self.conduct_end_at = None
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
                        self._screen_conduct(ws)
                        try:
                            self.persist(self.transcript.log())
                        except Exception:
                            logger.exception("Could not persist live transcript for %s", self.application_id)
                    # Backstop: the interviewer was told to close out for
                    # conduct; if it hasn't ended the call shortly, we do.
                    if self.conduct_end_at and time.monotonic() > self.conduct_end_at:
                        hangup(self.call_id, self.api_key)
                        break
        except Exception:
            # Connection closed (normal when the call ends) or never opened.
            logger.info("Live interview sideband for %s ended", self.application_id, exc_info=True)
        finally:
            # However this thread ends, never leave a paid call running with
            # nobody listening (e.g. the sideband could not connect).
            hangup(self.call_id, self.api_key)
            forget(self)

    def _screen_conduct(self, ws):
        """Check each newly finished candidate turn once; on too many offences
        (or one severe one) tell the interviewer to wrap up and end the call."""
        for item_id, entry in list(self.transcript.entries.items()):
            if entry["role"] != "user" or item_id in self._screened:
                continue
            self._screened.add(item_id)
            self.conduct.add(entry["text"])
        if self.conduct.should_end and not self.conduct_end_at:
            self.transcript.notes.append(CONDUCT_END_NOTE)
            self.conduct_end_at = time.monotonic() + 25
            try:
                ws.send(json.dumps({"type": "response.create", "response": {"instructions": (
                    "The candidate has used inappropriate language. Do not ask another question. Say one brief, "
                    "polite closing line saying you'll end the interview here, then call end_interview.")}}))
            except Exception:
                logger.exception("Could not send conduct close-out for %s", self.application_id)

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


def forget(session):
    with _LOCK:
        if _SESSIONS.get(session.application_id) is session:
            del _SESSIONS[session.application_id]


def active_count():
    with _LOCK:
        return len(_SESSIONS)


def is_active(application_id):
    with _LOCK:
        return application_id in _SESSIONS
