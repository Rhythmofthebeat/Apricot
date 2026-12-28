"""Run with the project venv:  .venv/bin/python tests/smoke/smoke_scheduling.py

Employer proposes interview times -> candidate sees and accepts one, through the REAL routes
and templates on a THROWAWAY in-memory SQLite DB (own Flask app, never create_app). Checks the
times read "3:00 PM EST" instead of raw "15:00", and that the zone is validated and kept."""
import json, sys
from pathlib import Path
from unittest import mock

REPO = str(Path(__file__).resolve().parent.parent.parent)
sys.path.insert(0, REPO)

import jinja2
from flask import Flask
from flask_login import LoginManager

from website import db, limiter
from website.models import User, Company, Job, Application, MeetingProposal, MeetingRoom, Notification
from website.timefilters import register_time_filters
from website.candidate import candidate
from website.employer import employer
from website.views import views
import website.employer as employer_mod
import website.candidate as candidate_mod

URI = "sqlite:///:memory:"
app = Flask(__name__, template_folder=REPO + "/website/templates")
app.config.update(SECRET_KEY="t", SQLALCHEMY_DATABASE_URI=URI, TESTING=True, SERVER_NAME="localhost",
                  PUBLIC_BASE_URL="http://localhost", DAILY_API_KEY="x", RATELIMIT_ENABLED=False)
app.jinja_loader = jinja2.ChoiceLoader([
    jinja2.DictLoader({"base.html": "{% block head %}{% endblock %}{% block content %}{% endblock %}{% block scripts %}{% endblock %}"}),
    app.jinja_loader])
db.init_app(app); limiter.init_app(app)
lm = LoginManager(app); lm.user_loader(lambda uid: db.session.get(User, int(uid)))
register_time_filters(app)
app.add_template_filter(lambda s: json.loads(s) if s else [], "from_json")
app.add_template_filter(lambda d: "just now", "time_ago")
for bp in (candidate, employer, views):
    app.register_blueprint(bp)
assert str(app.config["SQLALCHEMY_DATABASE_URI"]) == URI
with app.app_context():
    assert str(db.engine.url) == URI
    db.create_all()

passed = failed = 0
def check(name, cond, extra=""):
    global passed, failed
    print("PASS" if cond else "FAIL", name, "" if cond else extra)
    passed += bool(cond); failed += (not cond)

with app.app_context():
    emp = User(email="e@x.com", role="employer", first_name="Erin"); cu = User(email="c@x.com", role="candidate", first_name="Cam")
    db.session.add_all([emp, cu]); db.session.commit()
    co = Company(owner_user_id=emp.id, name="Acme"); db.session.add(co); db.session.commit()
    job = Job(company_id=co.id, title="Backend Eng", description="x", category="Other"); db.session.add(job); db.session.commit()
    ap = Application(job_id=job.id, candidate_user_id=cu.id, resume_text="r"); db.session.add(ap); db.session.commit()
    EID, CID, AID = emp.id, cu.id, ap.id

def login(c, uid):
    with c.session_transaction() as s:
        s["_user_id"] = str(uid); s["_fresh"] = True

ec, cc = app.test_client(), app.test_client()
login(ec, EID); login(cc, CID)

sent = []
def fake_email(**kw): sent.append(kw)
with mock.patch.object(employer_mod, "send_branded_email", fake_email):
    r = ec.post(f"/employer/applications/{AID}/propose-times", data={
        "date_1": "2026-12-30", "time_1": "15:00", "date_2": "2027-01-04", "time_2": "09:30",
        "tz": "America/New_York", "notes": "bring a laptop"})
check("employer proposes times", r.status_code == 302, r.status_code)
body = sent[0]["body_html"] + sent[0]["plain_text"] if sent else ""
check("email shows 3:00 PM with the zone", "Wed, Dec 30 at 3:00 PM EST" in body, body[:300])
check("email never shows raw 24-hour text", "15:00" not in body and "09:30" not in body)
check("second slot is friendly too", "Mon, Jan 4, 2027 at 9:30 AM EST" in body)

with app.app_context():
    slots = json.loads(MeetingProposal.query.filter_by(application_id=AID).first().slots)
check("zone is stored with each slot", all(s["tz"] == "America/New_York" for s in slots), slots)

r = cc.get("/candidate/interviews")
html = r.get_data(as_text=True)
check("candidate page renders", r.status_code == 200, r.status_code)
check("candidate sees friendly time", "Wed, Dec 30 at 3:00 PM EST" in html)
check("exact UTC instant is attached for the viewer's own zone", 'data-utc="2026-12-30T20:00:00Z"' in html)
check("no raw 15:00 on the page", "15:00" not in html)

with mock.patch("daily_utils.create_room", lambda key: {"name": "room1", "url": "https://x.daily.co/room1"}), \
     mock.patch.object(candidate_mod, "send_branded_email", fake_email):
    with app.app_context():
        pid = MeetingProposal.query.filter_by(application_id=AID, status="pending").first().id
    r = cc.post(f"/candidate/proposals/{pid}/accept", data={"slot": "0"})
check("candidate accepts a slot", r.status_code == 302, r.status_code)
with app.app_context():
    room = MeetingRoom.query.filter_by(application_id=AID).first()
    note = Notification.query.filter_by(user_id=EID).order_by(Notification.id.desc()).first()
    check("room remembers the zone", room and room.scheduled_tz == "America/New_York" and room.scheduled_time == "15:00")
    check("employer notification reads 3:00 PM", note and "3:00 PM EST" in note.message and "15:00" not in note.message, note.message if note else None)
check("confirmation email reads 3:00 PM", any("3:00 PM EST" in (m.get("body_html", "") + m.get("plain_text", "")) for m in sent[1:]))
check("employer meetings page shows it nicely", "3:00 PM" in ec.get("/employer/meetings").get_data(as_text=True))

# a forged / junk zone must never be trusted
with mock.patch.object(employer_mod, "send_branded_email", fake_email):
    ec.post(f"/employer/applications/{AID}/propose-times", data={"date_1": "2026-12-31", "time_1": "10:00", "tz": "../../etc/passwd"})
with app.app_context():
    s2 = json.loads(MeetingProposal.query.filter_by(application_id=AID, status="pending").first().slots)
check("junk time zone is discarded, not stored", s2[0]["tz"] is None, s2)
check("times without a zone still read cleanly", "Thu, Dec 31 at 10:00 AM" in cc.get("/candidate/interviews").get_data(as_text=True))
print(f"\n{passed} passed, {failed} failed"); sys.exit(1 if failed else 0)
