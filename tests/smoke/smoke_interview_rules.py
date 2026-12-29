"""Run with the project venv:  .venv/bin/python tests/smoke/smoke_interview_rules.py

Interview rules through the REAL routes on a THROWAWAY in-memory DB (own Flask app, OpenAI mocked):
  - everything the employer wrote reaches the real interview's instructions;
  - practice gets NONE of it (no questions, no private notes, no guidance) and asks general questions;
  - an answer that wasn't captured is asked again (nothing stored, capped), not an error;
  - progress text never contains a number of questions."""
import io, json, os, re, subprocess, sys
from pathlib import Path
from unittest import mock

REPO = str(Path(__file__).resolve().parent.parent.parent)
sys.path.insert(0, REPO)

import jinja2
from flask import Flask
from flask_login import LoginManager

from website import db, limiter
from website.models import User, Company, Job, Application
import website.candidate as cm
from website.candidate import candidate
import ai_services

URI = "sqlite:///:memory:"
app = Flask(__name__, template_folder=REPO + "/website/templates")
app.config.update(SECRET_KEY="t", SQLALCHEMY_DATABASE_URI=URI, TESTING=True, SERVER_NAME="localhost",
                  PUBLIC_BASE_URL="http://localhost", LIVE_INTERVIEW_ENABLED=True, OPENAI_API_KEY="k",
                  OPENAI_REALTIME_MODEL="gpt-realtime", OPENAI_REALTIME_VOICE="cedar",
                  LIVE_INTERVIEW_MAX_SECONDS=600, RATELIMIT_ENABLED=False, SIMLI_API_KEY="simli-key", SIMLI_ENABLED=True, SIMLI_FACE_ID="face")
app.jinja_loader = jinja2.ChoiceLoader([jinja2.DictLoader({"base.html": "{% block head %}{% endblock %}{% block content %}{% endblock %}{% block scripts %}{% endblock %}"}), app.jinja_loader])
db.init_app(app); limiter.init_app(app)
lm = LoginManager(app); lm.user_loader(lambda uid: db.session.get(User, int(uid)))
app.register_blueprint(candidate)
assert str(app.config["SQLALCHEMY_DATABASE_URI"]) == URI
with app.app_context():
    assert str(db.engine.url) == URI
    db.create_all()

passed = failed = 0
def check(name, cond, extra=""):
    global passed, failed
    print("PASS" if cond else "FAIL", name, "" if cond else extra)
    passed += bool(cond); failed += (not cond)

FOCUS = "EMPLOYER-GUIDANCE-if-they-mention-Kafka-probe-partition-keys"
EQ = "EMPLOYER-QUESTION-describe-a-system-you-scaled"
NOTE = "EMPLOYER-PRIVATE-NOTE-listen-for-numbers"
with app.app_context():
    emp = User(email="e@x.com", role="employer"); cu = User(email="c@x.com", role="candidate", first_name="Cam")
    db.session.add_all([emp, cu]); db.session.commit()
    co = Company(owner_user_id=emp.id, name="Acme"); db.session.add(co); db.session.commit()
    job = Job(company_id=co.id, title="Backend Engineer", description="Python and Postgres APIs", category="Other",
              interview_length="standard", interview_focus=FOCUS,
              interview_questions=json.dumps([{"q": EQ, "note": NOTE}, {"q": "EMPLOYER-QUESTION-two", "note": ""}, "EMPLOYER-QUESTION-three"]))
    db.session.add(job); db.session.commit()
    ap = Application(job_id=job.id, candidate_user_id=cu.id, resume_text="r"); db.session.add(ap); db.session.commit()
    JID, AID, CID = job.id, ap.id, cu.id
c = app.test_client()
with c.session_transaction() as s:
    s["_user_id"] = str(CID); s["_fresh"] = True

# ---- 1. the REAL interview carries everything the employer wrote ----
real = ai_services.build_interview_system_prompt("Backend Engineer", "d", interview_length="standard", interview_focus=FOCUS,
        interview_questions=[{"q": EQ, "note": NOTE}, "EMPLOYER-QUESTION-three"], practice_mode=False)
live = ai_services.build_interview_system_prompt("Backend Engineer", "d", interview_focus=FOCUS,
        interview_questions=[{"q": EQ, "note": NOTE}], live=True)
for label, p in (("recorded", real), ("live", live)):
    check(f"real {label} interview includes the employer's guidance", FOCUS in p)
    check(f"real {label} interview includes the employer's written questions", EQ in p)
    check(f"real {label} interview includes the employer's private note", NOTE in p)
    check(f"real {label} interview tells the AI to re-ask a cut-off answer", "that same question again" in p and "INCOMPLETE" in p)

# ---- 2. practice gets none of it, through every practice route ----
cap = {}
class FakeResp:
    def raise_for_status(self): pass
    def json(self): return {"value": "ek_test"}
def fake_post(url, json=None, **kw): cap["live_body"] = json; return FakeResp()
with mock.patch.object(cm.httpx, "post", fake_post):
    r = c.post(f"/jobs/{JID}/practice-live/session")
instr = cap["live_body"]["session"]["instructions"]
check("practice LIVE: no employer guidance", FOCUS not in instr)
check("practice LIVE: no employer questions", "EMPLOYER-QUESTION" not in instr)
check("practice LIVE: no private notes", NOTE not in instr)
check("practice LIVE: asks for GENERAL questions", "GENERAL questions" in instr and "PRACTICE" in instr)
check("practice LIVE: told not to resemble the real interview", "must not reveal or resemble the real one" in instr)

seen = {}
def fake_turn(role, desc, user_message, history, **kw):
    seen.update(kw); return "Tell me about a time you resolved a disagreement."
with mock.patch.object(cm, "run_interview_turn", fake_turn), mock.patch.object(cm, "synthesize_speech_data_url", lambda t: None):
    r = c.post(f"/jobs/{JID}/practice-chat", data={"history": "[]", "user_message": "", "wrap_up": "false"})
check("practice CHAT: employer guidance not passed", seen.get("interview_focus") is None, seen)
check("practice CHAT: employer questions not passed", seen.get("interview_questions") is None)
check("practice CHAT: runs in practice mode", seen.get("practice_mode") is True)

pq = {}
def fake_preview(title, desc, **kw): pq.update(kw); return ["Tell me about yourself."]
with mock.patch.object(cm, "generate_interview_question_preview", fake_preview):
    r = c.post(f"/jobs/{JID}/practice-questions")
check("practice SAMPLE QUESTIONS: employer guidance not passed", pq.get("interview_focus") is None, pq)

# ---- 3. an answer that wasn't captured is asked again ----
asked = []
def fake_tts(text, path, **kw): open(path, "wb").write(b"mp3"); asked.append(text)
def fake_download(src, dst): open(dst, "wb").write(b"webm")
state = {"text": ""}
with mock.patch.object(cm, "run_interview_turn", lambda *a, **k: "Tell me about a system you scaled."), \
     mock.patch.object(cm, "synthesize_speech", fake_tts), mock.patch.object(cm, "download_interview_answer_to_file", fake_download), \
     mock.patch.object(cm, "extract_audio_for_transcription", lambda p: p), mock.patch.object(cm, "transcribe_audio", lambda p: state["text"]), \
     mock.patch.object(cm.live_interview, "is_severe", lambda text, key: False):
    r = c.post(f"/jobs/{JID}/apply/{AID}/interview-chat", data={"wrap_up": "false", "retry_count": "0"})
    check("interview opens with the first question", r.status_code == 200 and "scaled" in r.get_json()["reply"], r.data)
    def log():
        with app.app_context():
            return json.loads(db.session.get(Application, AID).interview_audio_log or "[]")
    before = len(log())
    for label, text in (("silence", ""), ("a cut-off one-word blip", "uh")):
        state["text"] = text
        r = c.post(f"/jobs/{JID}/apply/{AID}/interview-chat", data={"video_path": f"{AID}/1.webm", "has_video": "false", "retry_count": "0"})
        j = r.get_json()
        check(f"{label}: interviewer asks again (no error)", r.status_code == 200 and j.get("retry") is True and "once more" in j["reply"], r.data)
        check(f"{label}: the same question is repeated", "Tell me about a system you scaled." in j["reply"])
        check(f"{label}: it is spoken aloud", bool(j.get("reply_audio_url")))
        check(f"{label}: nothing stored - conversation unchanged", len(log()) == before)
    r = c.post(f"/jobs/{JID}/apply/{AID}/interview-chat", data={"video_path": f"{AID}/1.webm", "has_video": "false", "retry_count": "3"})
    check("after 3 retries it shows a helpful error instead of looping", r.status_code == 400 and "microphone" in r.get_json()["error"], r.data)
    state["text"] = "I built a payment service that handled two million events a second."
    r = c.post(f"/jobs/{JID}/apply/{AID}/interview-chat", data={"video_path": f"{AID}/2.webm", "has_video": "false", "retry_count": "2"})
    check("a real answer after a retry proceeds normally", r.status_code == 200 and not r.get_json().get("retry"), r.data)

# ---- 4. progress never reveals a number of questions ----
with app.app_context():
    a2 = Application(job_id=JID, candidate_user_id=CID, resume_text="r2"); db.session.add(a2); db.session.commit(); A2 = a2.id
html = c.get(f"/jobs/{JID}/apply/{A2}/interview").get_data(as_text=True)
check("start screen does not state a number of questions", not re.search(r"\b\d+\s*[–-]\s*\d+\s+questions", html) and "questions left" not in html)
for path in ("website/templates/ai_interview.html", "website/templates/practice_interview.html"):
    s = open(os.path.join(REPO, path)).read()
    check(f"{os.path.basename(path)}: no 'N questions left' text", "questions left" not in s and "question left" not in s)
src = open(os.path.join(REPO, "website/templates/ai_interview.html")).read()
fn = re.search(r"function estimateLeftText\(current, total\) \{.*?\n\}", src, re.S).group(0)
out = subprocess.run(["node", "-e", fn + "\nconsole.log(JSON.stringify([0,1,2,3,4,5,6,7,8,9].map(n=>estimateLeftText(n,7))))"], capture_output=True, text=True).stdout
labels = json.loads(out)
check("progress labels are words only, never digits", all(not re.search(r"\d", l) for l in labels), labels)
check("progress goes from getting started to nearly done", labels[0] == "Just getting started" and labels[-1] == "Nearly done", labels)

# ---- 5. the paid video avatar is for the REAL interview only, never practice ----
for path in ("website/templates/practice_interview.html", "website/templates/practice_hub.html"):
    src = open(os.path.join(REPO, path)).read().lower()
    check(f"{os.path.basename(path)} has no video-avatar code", "simli" not in src and "avatar-token" not in src)
practice_html = c.get(f"/jobs/{JID}/practice").get_data(as_text=True).lower()
check("the rendered practice page never loads the video avatar", "simli" not in practice_html and "avatar-token" not in practice_html and "vendor/" not in practice_html)
real_html = c.get(f"/jobs/{JID}/apply/{A2}/interview").get_data(as_text=True).lower()
check("the real interview page does offer it", "simli-client.bundle.js" in real_html and "avatar-token" in real_html)
r = c.post(f"/jobs/{JID}/apply/{AID}/interview-live/avatar-token")
check("no token while no real live interview is running (no way to burn minutes)", r.status_code == 409 and r.get_json()["enabled"] is False, r.data)
with app.app_context():
    other = User(email="other@x.com", role="candidate"); db.session.add(other); db.session.commit(); OTHER = other.id
co = app.test_client()
with co.session_transaction() as s2:
    s2["_user_id"] = str(OTHER); s2["_fresh"] = True
check("another candidate cannot get a token for someone else's interview", co.post(f"/jobs/{JID}/apply/{AID}/interview-live/avatar-token").status_code == 403)
with mock.patch.object(cm.live_interview, "is_active", lambda app_id: True), mock.patch.object(cm.live_interview, "mint_avatar_token", lambda k, f, m: "tok123"):
    r = c.post(f"/jobs/{JID}/apply/{AID}/interview-live/avatar-token")
check("with a real running live interview, the owner gets a short-lived token", r.status_code == 200 and r.get_json() == {"enabled": True, "session_token": "tok123"}, r.data)
check("the API key itself is never sent to the browser", b"simli-key" not in r.data)
print(f"\n{passed} passed, {failed} failed"); sys.exit(1 if failed else 0)
