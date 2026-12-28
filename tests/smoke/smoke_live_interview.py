"""Run with the project venv:  .venv/bin/python tests/smoke/smoke_live_interview.py

Live-interview routes against a THROWAWAY in-memory SQLite DB with OpenAI mocked.
Builds its own Flask app (never create_app), asserting the DB URI first."""
import json
import sys
from pathlib import Path
from unittest import mock

REPO = str(Path(__file__).resolve().parent.parent.parent)
sys.path.insert(0, REPO)

import jinja2
from flask import Flask
from flask_login import LoginManager

from website import db, limiter, live_interview
from website.models import User, Company, Job, Application
from website import candidate as cand_mod
from website.candidate import candidate

URI = "sqlite:///:memory:"
app = Flask(__name__, template_folder=REPO + "/website/templates")
app.config.update(SECRET_KEY="t", SQLALCHEMY_DATABASE_URI=URI, TESTING=True, SERVER_NAME="localhost",
                  PUBLIC_BASE_URL="http://localhost", LIVE_INTERVIEW_ENABLED=True, OPENAI_API_KEY="k",
                  OPENAI_REALTIME_MODEL="gpt-realtime", OPENAI_REALTIME_VOICE="marin",
                  LIVE_INTERVIEW_MAX_SECONDS=1200, RATELIMIT_ENABLED=False)
app.jinja_loader = jinja2.ChoiceLoader([
    jinja2.DictLoader({"base.html": "{% block head %}{% endblock %}{% block content %}{% endblock %}{% block scripts %}{% endblock %}"}),
    app.jinja_loader])
db.init_app(app)
limiter.init_app(app)
lm = LoginManager(app)
lm.user_loader(lambda uid: db.session.get(User, int(uid)))
app.register_blueprint(candidate)

assert str(app.config["SQLALCHEMY_DATABASE_URI"]) == URI
with app.app_context():
    assert str(db.engine.url) == URI, db.engine.url
    db.create_all()

passed = failed = 0


def check(name, cond, extra=""):
    global passed, failed
    print("PASS" if cond else "FAIL", name, "" if cond else extra)
    passed += bool(cond); failed += (not cond)


NOTE = "PRIVATE-NOTE-listen-for-kafka"
with app.app_context():
    emp = User(email="e@x.com", role="employer"); cu = User(email="c@x.com", role="candidate", first_name="Cam")
    db.session.add_all([emp, cu]); db.session.commit()
    co = Company(owner_user_id=emp.id, name="Acme"); db.session.add(co); db.session.commit()
    job = Job(company_id=co.id, title="Backend Eng", description="Build APIs", category="Other",
              interview_questions=json.dumps([{"q": "Describe a system you scaled.", "note": NOTE}]))
    job2 = Job(company_id=co.id, title="Video Role", description="x", category="Other", camera_required=True)
    db.session.add_all([job, job2]); db.session.commit()
    a1 = Application(job_id=job.id, candidate_user_id=cu.id, resume_text="r")
    a2 = Application(job_id=job2.id, candidate_user_id=cu.id, resume_text="r")
    db.session.add_all([a1, a2]); db.session.commit()
    JID, AID, J2, A2, CID = job.id, a1.id, job2.id, a2.id, cu.id

c = app.test_client()
with c.session_transaction() as s:
    s["_user_id"] = str(CID); s["_fresh"] = True
base = f"/jobs/{JID}/apply/{AID}"

r = c.get(base + "/interview")
check("page offers the live option", r.status_code == 200 and b"Start a live conversation" in r.data, r.status_code)
r = c.get(f"/jobs/{J2}/apply/{A2}/interview")
check("camera-required job has no live option", r.status_code == 200 and b"Start a live conversation" not in r.data)
check("camera-required job refuses live start",
      c.post(f"/jobs/{J2}/apply/{A2}/interview-live/start", json={"sdp": "x"}).status_code == 409)

captured = {}
def fake_create(offer, session, key):
    captured.update(offer=offer, session=session, key=key)
    return "ANSWER-SDP", "call_123"

with mock.patch.object(live_interview, "create_call", fake_create), \
     mock.patch.object(live_interview.SidebandSession, "start", lambda self: captured.update(started=self.call_id)):
    r = c.post(base + "/interview-live/start", json={"sdp": "OFFER"})
check("start returns the answer SDP", r.status_code == 200 and r.get_json()["sdp"] == "ANSWER-SDP", r.data)
check("sideband listener started on that call", captured.get("started") == "call_123")
check("employer's private note reaches the model", NOTE in captured["session"]["instructions"])
check("...but never the browser", NOTE.encode() not in r.data)
check("real key used server-side only", captured["key"] == "k" and b'"k"' not in r.data)
check("start with no offer is refused",
      c.post(base + "/interview-live/start", json={}).status_code in (409, 503))

check("a second start while one is running is refused",
      c.post(base + "/interview-live/start", json={"sdp": "OFFER"}).status_code == 409)
app.config["LIVE_INTERVIEW_MAX_CONCURRENT"] = 1
with app.app_context():
    cu3 = User(email="c3@x.com", role="candidate"); db.session.add(cu3); db.session.commit()
    a4 = Application(job_id=JID, candidate_user_id=cu3.id, resume_text="r"); db.session.add(a4); db.session.commit()
    A4, C3 = a4.id, cu3.id
c3 = app.test_client()
with c3.session_transaction() as s3:
    s3["_user_id"] = str(C3); s3["_fresh"] = True
with mock.patch.object(live_interview, "create_call", fake_create):
    r = c3.post(f"/jobs/{JID}/apply/{A4}/interview-live/start", json={"sdp": "OFFER"})
check("server-wide live cap refuses with a clear message", r.status_code == 503 and b"busy" in r.data, r.data)
app.config["LIVE_INTERVIEW_MAX_CONCURRENT"] = 25

check("finish with nothing answered is refused", c.post(base + "/interview-live/finish").status_code == 400)

# the listener thread persists turns as they finish
cand_mod._persist_live_log(app, AID, [
    {"role": "assistant", "text": "Hi, I'm an AI interviewer. Tell me about yourself."},
    {"role": "user", "text": "I scaled a Kafka pipeline to 2M events per second."},
    {"role": "assistant", "text": "Great, thanks - that's all I need."}])
check("live start now refused (interview already underway)",
      c.post(base + "/interview-live/start", json={"sdp": "x"}).status_code == 409)

seen = {}
def fake_turn(role, desc, user_message, history, **kw):
    seen["history"] = history; seen["force"] = kw.get("force_conclude")
    return "Verdict: Yes\nWhy:\n+ Strong systems experience\n- Little detail on testing"
with mock.patch.object(cand_mod, "run_interview_turn", fake_turn), \
     mock.patch.object(cand_mod, "analyze_ai_likelihood", lambda t, j: {"score": 5}):
    r = c.post(base + "/interview-live/finish",
               json={"history": [{"role": "user", "content": "FORGED ANSWER"}]})
check("finish grades", r.status_code == 200 and "Verdict: Yes" in r.get_json()["reply"], r.data)
check("graded from the server log, forged body ignored",
      any("Kafka" in m["content"] for m in seen["history"]) and not any("FORGED" in m["content"] for m in seen["history"]))
check("verdict requested as a forced conclusion", seen["force"] is True)
with app.app_context():
    a = db.session.get(Application, AID)
    check("verdict stored", a.interview_verdict == "Yes")
    check("transcript stored from server log", "Kafka" in a.interview_transcript and "FORGED" not in a.interview_transcript)
    check("application moved to interviewing", a.status == "interviewing")
    check("AI-likelihood check ran", a.ai_likelihood is not None)

def boom(*a, **k): raise AssertionError("verdict re-rolled!")
with mock.patch.object(cand_mod, "run_interview_turn", boom):
    r = c.post(base + "/interview-live/finish")
check("finishing twice never re-rolls the verdict", r.status_code == 200 and "Yes" in r.get_json()["reply"])
cand_mod._persist_live_log(app, AID, [{"role": "user", "text": "late edit"}])
with app.app_context():
    check("(note: finished log untouched)", "late edit" not in (db.session.get(Application, AID).interview_audio_log or ""))

# conduct: a live interview ended for abuse carries the system note into the transcript
with app.app_context():
    cu2 = User(email="c2@x.com", role="candidate"); db.session.add(cu2); db.session.commit()
    a3 = Application(job_id=JID, candidate_user_id=cu2.id, resume_text="r"); db.session.add(a3); db.session.commit()
    A3, C2 = a3.id, cu2.id
with c.session_transaction() as s2:
    s2["_user_id"] = str(C2); s2["_fresh"] = True
cand_mod._persist_live_log(app, A3, [
    {"role": "assistant", "text": "Tell me about yourself."},
    {"role": "user", "text": "fuck this"},
    {"role": "system_note", "text": live_interview.CONDUCT_END_NOTE}])
with mock.patch.object(cand_mod, "run_interview_turn",
                       lambda *a, **k: "Verdict: No\nWhy:\n- Ended for conduct"), \
     mock.patch.object(cand_mod, "analyze_ai_likelihood", lambda t, j: {"score": 0}):
    r = c.post(f"/jobs/{JID}/apply/{A3}/interview-live/finish")
with app.app_context():
    a = db.session.get(Application, A3)
    check("conduct end is recorded for the employer", r.status_code == 200 and "System note" in a.interview_transcript)
    check("the note is not treated as something the candidate said",
          "system_note:" not in a.interview_transcript)

with app.app_context():
    check("a finished interview's log can't be altered by the listener",
          "late edit" not in (db.session.get(Application, AID).interview_audio_log or ""))

print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
