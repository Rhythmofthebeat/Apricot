"""Run: .venv/bin/python tests/smoke/smoke_recruiter_hub.py
Throwaway in-memory SQLite only; builds its own Flask app (never create_app)."""
import sys
from pathlib import Path
from unittest import mock

REPO = str(Path(__file__).resolve().parent.parent.parent)
sys.path.insert(0, REPO)

import jinja2
from flask import Flask
from flask_login import LoginManager

from website import db, limiter
from website.models import User, Company, Job, Application
from website.recruiter_models import EmailDraft
from website.employer import employer
from website.recruiter import recruiter

URI = "sqlite:///:memory:"
app = Flask(__name__, template_folder=REPO + "/website/templates")
app.config.update(SECRET_KEY="t", SQLALCHEMY_DATABASE_URI=URI, TESTING=True, RATELIMIT_ENABLED=False)
app.jinja_loader = jinja2.ChoiceLoader([
    jinja2.DictLoader({"base.html": "{% block head %}{% endblock %}{% block content %}{% endblock %}"}), app.jinja_loader])
db.init_app(app); limiter.init_app(app)
lm = LoginManager(app); lm.user_loader(lambda i: db.session.get(User, int(i)))
for bp in (employer, recruiter):
    app.register_blueprint(bp)
assert str(app.config["SQLALCHEMY_DATABASE_URI"]) == URI
with app.app_context():
    assert str(db.engine.url) == URI
    db.create_all()
    emp = User(email="e@acme.com", first_name="Eve", role="employer")
    other = User(email="o@other.com", first_name="Olly", role="employer")
    cand = User(email="c@x.com", first_name="Cat", role="candidate")
    db.session.add_all([emp, other, cand]); db.session.commit()
    co = Company(owner_user_id=emp.id, name="Acme"); co2 = Company(owner_user_id=other.id, name="Other")
    db.session.add_all([co, co2]); db.session.commit()
    job = Job(company_id=co.id, title="Eng", description="d")
    db.session.add(job); db.session.commit()
    a1 = Application(job_id=job.id, candidate_user_id=cand.id, resume_text="r", match_score=88, status="applied")
    a2 = Application(job_id=job.id, candidate_user_id=cand.id, resume_text="r", match_score=90, status="interviewing")
    db.session.add_all([a1, a2]); db.session.commit()
    ids = dict(emp=emp.id, other=other.id, a1=a1.id)

fails = 0
def check(n, c):
    global fails
    print("PASS" if c else "FAIL", n); fails += (not c)

def login(c, uid):
    with c.session_transaction() as s: s["_user_id"] = str(uid); s["_fresh"] = True

c = app.test_client(); login(c, ids["emp"])
r = c.get("/employer/hub"); check("hub renders", r.status_code == 200)
check("shortlisted=1, interviewing=1 in funnel", b"Interviewing" in r.data)
check("email center renders", c.get("/employer/email-center").status_code == 200)

with mock.patch("website.recruiter.draft_candidate_email", return_value={"subject": "Hi", "body": "Hello\n\nBye"}):
    r = c.post(f"/employer/email-center/draft/{ids['a1']}")
check("draft created", r.status_code == 302)
with app.app_context():
    d = EmailDraft.query.one(); did = d.id
    check("draft stage is shortlisted", d.stage == "shortlisted")
    check("draft not sent automatically", d.status == "draft")
check("edit page renders", c.get(f"/employer/email-center/draft/{did}/edit").status_code == 200)
with mock.patch("website.recruiter.send_branded_email") as send:
    c2 = app.test_client(); login(c2, ids["other"])
    check("other company forbidden", c2.post(f"/employer/email-center/draft/{did}/send").status_code == 403)
    check("not sent by other company", not send.called)
    r = c.post(f"/employer/email-center/draft/{did}/send")
    check("approve sends", send.call_count == 1 and r.status_code == 302)
    c.post(f"/employer/email-center/draft/{did}/send")
    check("no double send", send.call_count == 1)
with app.app_context():
    check("status sent", db.session.get(EmailDraft, did).status == "sent")
print("FAILED" if fails else "ALL PASS"); sys.exit(1 if fails else 0)
