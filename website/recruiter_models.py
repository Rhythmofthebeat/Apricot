from . import db
from sqlalchemy.sql import func


class EmailDraft(db.Model):
    """A recruiter email to a candidate. Always created as a draft; only goes
    out after the recruiter explicitly approves it (status -> sent)."""
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False, index=True)
    application_id = db.Column(db.Integer, db.ForeignKey("application.id"), nullable=False, index=True)
    created_by_user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    subject = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    stage = db.Column(db.String(20))
    status = db.Column(db.String(20), nullable=False, default="draft")  # draft | sent | failed
    created_at = db.Column(db.DateTime(timezone=True), default=func.now())
    sent_at = db.Column(db.DateTime(timezone=True))

    application = db.relationship("Application")
