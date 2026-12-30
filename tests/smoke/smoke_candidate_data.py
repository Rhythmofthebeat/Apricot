"""Run with the project venv:  .venv/bin/python tests/smoke/smoke_candidate_data.py

Candidate data rules through the REAL routes on a THROWAWAY in-memory DB (own Flask app, OpenAI mocked):
  practice sessions are saved to the candidate's own account (viewable/deletable by them only);
  wider use needs a separate opt-in; the admin dataset contains ONLY opted-in people, scrubbed and
  pseudonymous; withdrawing consent removes them; deleting the account removes everything."""
import json, sys
from pathlib import Path
from unittest import mock

REPO = str(Path(__file__).resolve().parent.parent.parent)
sys.path.insert(0, REPO)

import jinja2
from flask import Flask
from flask_login import LoginManager

from website import db, limiter
from website.models import User, Company, Job, Application, CandidateProfile, PracticeSession, DataUseConsent
import website.candidate as cm
import candidate_data
from website.candidate import candidate
from website.admin import admin_bp
from website.views import views
from website.employer import employer

URI = "sqlite:///:memory:"
app = Flask(__name__, template_folder=REPO + "/website/templates")
app.config.update(SECRET_KEY="test-secret-key", SQLALCHEMY_DATABASE_URI=URI, TESTING=True, SERVER_NAME="localhost",
                  PUBLIC_BASE_URL="http://localhost", RATELIMIT_ENABLED=False, OPENAI_API_KEY="k")
app.jinja_loader = jinja2.ChoiceLoader([jinja2.DictLoader({"base.html": "{% block head %}{% endblock %}{% block content %}{% endblock %}{% block scripts %}{% endblock %}"}), app.jinja_loader])
db.init_app(app); limiter.init_app(app)
lm = LoginManager(app); lm.user_loader(lambda uid: db.session.get(User, int(uid)))
from website.timefilters import register_time_filters
register_time_filters(app)
app.add_template_filter(lambda s: json.loads(s) if s else [], "from_json")
app.add_template_filter(lambda d: "just now", "time_ago")
for bp in (candidate, admin_bp, views, employer):
    app.register_blueprint(bp)
assert str(app.config["SQLALCHEMY_DATABASE_URI"]) == URI
with app.app_context():
    assert str(db.engine.url) == URI
    db.create_all()

passed = failed = 0
def check(name, cond, extra=""):
    global passed, failed
    print("PASS" if cond else "FAIL", name, "" if cond else str(extra)[:300])
    passed += bool(cond); failed += (not cond)

PII = "jane.doe@example.com"
with app.app_context():
    emp = User(email="e@x.com", role="employer"); admin = User(email="admin@x.com", role="candidate", is_admin=True)
    a = User(email="jane.doe@example.com", first_name="Jane", role="candidate")
    b = User(email="bob.smith@example.com", first_name="Bob", role="candidate")
    db.session.add_all([emp, admin, a, b]); db.session.commit()
    co = Company(owner_user_id=emp.id, name="Acme"); db.session.add(co); db.session.commit()
    job = Job(company_id=co.id, title="Backend Engineer", description="Python", category="Other"); db.session.add(job); db.session.commit()
    for u, name in ((a, "Jane Doe"), (b, "Bob Smith")):
        ap = Application(job_id=job.id, candidate_user_id=u.id,
                         resume_text=f"{name}\n{u.email}\nPhone 512-555-0187\nlinkedin.com/in/{name.split()[0].lower()}\n5 years Python.",
                         interview_transcript=f"assistant: Tell me about yourself.\nuser: I'm {name.split()[0]}, reach me at {u.email}",
                         interview_verdict="Yes")
        db.session.add(ap)
    db.session.add(CandidateProfile(user_id=a.id, resume_text="Jane Doe - jane.doe@example.com - 10 years of Kafka"))
    db.session.commit()
    JID, AID, BID, ADMIN, EMP = job.id, a.id, b.id, admin.id, emp.id

def client(uid):
    c = app.test_client()
    with c.session_transaction() as s:
        s["_user_id"] = str(uid); s["_fresh"] = True
    return c
ca, cb, cadmin = client(AID), client(BID), client(ADMIN)

class Row(dict):
    __getattr__ = dict.get

def sessions(uid):
    with app.app_context():
        return [Row(id=r.id, mode=r.mode, job_title=r.job_title, transcript=r.transcript, coaching=r.coaching)
                for r in PracticeSession.query.filter_by(user_id=uid).order_by(PracticeSession.id).all()]

# ---- practice sessions are saved to the candidate's own account ----
with mock.patch.object(cm, "run_interview_turn", lambda *a, **k: "Verdict: Yes\nWhy:\n+ clear"), \
     mock.patch.object(cm, "generate_interview_coaching", lambda **k: {"summary": "Good pacing. Jane could add numbers.", "tips": ["Add metrics", "Slow down"]}), \
     mock.patch.object(cm, "synthesize_speech_data_url", lambda t: None):
    r = ca.post(f"/jobs/{JID}/practice-chat", data={"history": json.dumps([{"role": "assistant", "content": "Tell me about yourself."}]),
                                                    "text_answer": f"I'm Jane, email {PII}, 10 years of Kafka.", "wrap_up": "true"})
check("practice run completes", r.status_code == 200 and r.get_json()["concluded"], r.data)
sa = sessions(AID)
check("it is saved to the candidate's own history", len(sa) == 1 and sa[0].mode == "recorded" and sa[0].job_title == "Backend Engineer")
check("transcript and coaching are stored", "Kafka" in sa[0].transcript and "Add metrics" in (sa[0].coaching or ""))
with mock.patch.object(cm, "generate_interview_coaching", lambda **k: {"summary": "ok"}):
    r = ca.post(f"/jobs/{JID}/practice-live/finish", json={"history": [{"role": "assistant", "content": "Hi"}, {"role": "user", "content": "Live answer about Postgres"}]})
check("a live practice is saved too", len(sessions(AID)) == 2 and sessions(AID)[1].mode == "live")
with mock.patch.object(cm, "generate_interview_coaching", lambda **k: None):
    ca.post(f"/jobs/{JID}/practice-live/finish", json={"history": [{"role": "assistant", "content": "Hi"}]})
check("a practice with no answers is not saved", len(sessions(AID)) == 2)

# ---- only the owner can see or delete them ----
h = ca.get("/candidate/practice-history").get_data(as_text=True)
check("owner sees their sessions", "Backend Engineer" in h and "Kafka" in h and "Add metrics" in h)
check("another candidate sees none of them", "Kafka" not in cb.get("/candidate/practice-history").get_data(as_text=True))
sid = sessions(AID)[0].id
check("another candidate cannot delete it", cb.post(f"/candidate/practice-history/{sid}/delete").status_code == 404 and len(sessions(AID)) == 2)
check("owner can delete it", ca.post(f"/candidate/practice-history/{sid}/delete").status_code == 302 and len(sessions(AID)) == 1)
check("employers cannot open a candidate's practice history", client(EMP).get("/candidate/practice-history").status_code == 403)

# ---- consent is separate, off by default, withdrawable ----
def consented(uid):
    with app.app_context():
        r = DataUseConsent.query.filter_by(user_id=uid).first()
        return Row(version=r.version) if r else None
check("nobody is opted in by default", consented(AID) is None and consented(BID) is None)
check("practice page shows the box unticked", 'id="dataConsentBox"' in ca.get(f"/jobs/{JID}/practice").get_data(as_text=True) and 'id="dataConsentBox" checked' not in ca.get(f"/jobs/{JID}/practice").get_data(as_text=True))
check("practice page no longer claims nothing is saved", "never saved" not in ca.get(f"/jobs/{JID}/practice").get_data(as_text=True))
r = ca.post("/candidate/data-consent", data={"consent": "1"})
check("candidate A opts in", r.get_json() == {"ok": True, "consented": True} and consented(AID).version == candidate_data.CONSENT_VERSION)
check("the box is ticked after opting in", 'id="dataConsentBox" checked' in ca.get(f"/jobs/{JID}/practice").get_data(as_text=True))

# ---- the admin dataset: opted-in only, scrubbed, pseudonymous ----
check("non-admins cannot download it", ca.get("/admin/candidate-dataset.jsonl").status_code == 403)
body = cadmin.get("/admin/candidate-dataset.jsonl").get_data(as_text=True)
recs = [json.loads(l) for l in body.splitlines() if l.strip()]
kinds = sorted(r["kind"] for r in recs)
check("admin gets practice + interview + resume records", {"practice_session", "interview", "resume"} <= set(kinds), kinds)
check("only the opted-in candidate is included", all(r["candidate"] == candidate_data.pseudonym(AID, "test-secret-key") for r in recs), [r["candidate"] for r in recs])
check("the non-consenting candidate's data is absent", "bob" not in body.lower() and "Bob" not in body)
check("email, phone, links and names are scrubbed", PII not in body and "555-0187" not in body and "linkedin.com" not in body and "Jane" not in body and "jane.doe" not in body.lower(), body[:400])
check("scrubbed placeholders are present", "[email]" in body and "[phone]" in body and "[link]" in body and "[name]" in body)
check("the useful content survives", "Kafka" in body and "5 years Python" in body)
check("no user id or email field in any record", all(not ({"user_id", "email", "name"} & set(r)) for r in recs))
check("?kind= limits what is exported", {json.loads(l)["kind"] for l in cadmin.get("/admin/candidate-dataset.jsonl?kind=practice").get_data(as_text=True).splitlines()} == {"practice_session"})
# an out-of-date consent (wording changed) stops counting until they re-agree
with app.app_context():
    DataUseConsent.query.filter_by(user_id=AID).first().version = "0"; db.session.commit()
check("consent to OLD wording no longer counts", cadmin.get("/admin/candidate-dataset.jsonl").get_data(as_text=True).strip() == "")
ca.post("/candidate/data-consent", data={"consent": "1"})
check("re-agreeing to the new wording counts again", cadmin.get("/admin/candidate-dataset.jsonl").get_data(as_text=True).strip() != "")
ca.post("/candidate/data-consent", data={"consent": "0"})
check("withdrawing consent removes them from the next export", consented(AID) is None and cadmin.get("/admin/candidate-dataset.jsonl").get_data(as_text=True).strip() == "")

# ---- deleting the account deletes the practice history and consent too ----
ca.post("/candidate/data-consent", data={"consent": "1"})
with mock.patch.object(cm, "delete_interview_videos", lambda app_id: None):
    r = ca.post("/account/delete", data={"confirm": "delete my account"})
check("account deletion goes through", r.status_code == 302, r.status_code)
check("practice history is deleted with the account", len(sessions(AID)) == 0)
check("the consent record is deleted with the account", consented(AID) is None)
print(f"\n{passed} passed, {failed} failed"); sys.exit(1 if failed else 0)
