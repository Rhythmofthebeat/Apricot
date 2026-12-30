"""Recruiter hub (centralised dashboard) and the email center.

Kept separate from employer.py so that file doesn't keep growing."""
from datetime import datetime, timezone
from html import escape

from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, jsonify
from flask_login import login_required, current_user

from . import db, limiter
from .models import Job, Application
from .recruiter_models import EmailDraft
from .employer import employer_required, get_owned_company
from pipeline import funnel, stage_for, STAGES
from ai_services import draft_candidate_email
from email_utils import send_branded_email

recruiter = Blueprint("recruiter", __name__)


def _company_applications(company):
    job_ids = [j.id for j in Job.query.filter_by(company_id=company.id).all()]
    if not job_ids:
        return []
    return Application.query.filter(Application.job_id.in_(job_ids), Application.withdrawn.is_(False)).all()


@recruiter.route("/employer/hub")
@login_required
@employer_required
def hub():
    company = get_owned_company()
    jobs = Job.query.filter_by(company_id=company.id).order_by(Job.created_at.desc()).all()
    apps = _company_applications(company)
    counts = funnel(apps)
    top = sorted(
        [a for a in apps if a.status in ("applied", "interviewing") and a.match_score is not None],
        key=lambda a: a.match_score, reverse=True,
    )[:8]
    pending_drafts = EmailDraft.query.filter_by(company_id=company.id, status="draft").count()
    recent = sorted(apps, key=lambda a: a.created_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True)[:8]
    return render_template(
        "recruiter_hub.html", company=company, jobs=jobs, counts=counts, stages=STAGES,
        total=len(apps), top=top, recent=recent, pending_drafts=pending_drafts,
        open_jobs=sum(1 for j in jobs if j.status == "open"), stage_for=stage_for,
    )


@recruiter.route("/employer/email-center")
@login_required
@employer_required
def email_center():
    company = get_owned_company()
    apps = _company_applications(company)
    stage_filter = request.args.get("stage", "all")
    rows = [(a, stage_for(a.status, a.match_score)) for a in apps]
    if stage_filter in STAGES:
        rows = [r for r in rows if r[1] == stage_filter]
    drafts = (EmailDraft.query.filter_by(company_id=company.id)
              .order_by(EmailDraft.created_at.desc()).limit(50).all())
    return render_template("email_center.html", company=company, rows=rows, drafts=drafts,
                           stages=STAGES, stage_filter=stage_filter)


def _owned_application_or_404(company, application_id):
    app_ = Application.query.get_or_404(application_id)
    job = Job.query.get_or_404(app_.job_id)
    if job.company_id != company.id:
        abort(403)
    return app_, job


@recruiter.route("/employer/email-center/draft/<int:application_id>", methods=["POST"])
@login_required
@employer_required
@limiter.limit("30 per hour")
def create_draft(application_id):
    company = get_owned_company()
    app_, job = _owned_application_or_404(company, application_id)
    stage = stage_for(app_.status, app_.match_score)
    try:
        result = draft_candidate_email(
            job.title, company.name, app_.candidate.first_name or "there", stage,
            current_user.first_name or company.name, request.form.get("instructions", ""),
        )
    except Exception:
        flash("Couldn't generate a draft right now. Please try again.", "error")
        return redirect(url_for("recruiter.email_center"))
    draft = EmailDraft(company_id=company.id, application_id=app_.id, created_by_user_id=current_user.id,
                       subject=result["subject"][:200], body=result["body"], stage=stage)
    db.session.add(draft)
    db.session.commit()
    flash("Draft created. Review it, then approve to send.", "success")
    return redirect(url_for("recruiter.edit_draft", draft_id=draft.id))


def _owned_draft_or_404(company, draft_id):
    draft = EmailDraft.query.get_or_404(draft_id)
    if draft.company_id != company.id:
        abort(403)
    return draft


@recruiter.route("/employer/email-center/draft/<int:draft_id>/edit", methods=["GET", "POST"])
@login_required
@employer_required
def edit_draft(draft_id):
    company = get_owned_company()
    draft = _owned_draft_or_404(company, draft_id)
    if request.method == "POST" and draft.status == "draft":
        subject = (request.form.get("subject") or "").strip()
        body = (request.form.get("body") or "").strip()
        if not subject or not body:
            flash("Subject and body are required.", "error")
        else:
            draft.subject, draft.body = subject[:200], body
            db.session.commit()
            flash("Draft saved.", "success")
        return redirect(url_for("recruiter.edit_draft", draft_id=draft.id))
    return render_template("email_draft.html", company=company, draft=draft)


@recruiter.route("/employer/email-center/draft/<int:draft_id>/send", methods=["POST"])
@login_required
@employer_required
def send_draft(draft_id):
    """Recruiter approval step - the only path that actually sends."""
    company = get_owned_company()
    draft = _owned_draft_or_404(company, draft_id)
    if draft.status != "draft":
        flash("This email was already sent.", "error")
        return redirect(url_for("recruiter.email_center"))
    candidate = draft.application.candidate
    paragraphs = "".join(f"<p>{escape(p)}</p>" for p in draft.body.split("\n\n") if p.strip())
    try:
        send_branded_email(
            candidate.email, draft.subject, draft.subject, paragraphs, draft.body,
        )
    except Exception:
        draft.status = "failed"
        db.session.commit()
        flash("Sending failed. You can edit and try again.", "error")
        return redirect(url_for("recruiter.edit_draft", draft_id=draft.id))
    draft.status = "sent"
    draft.sent_at = datetime.now(timezone.utc)
    db.session.commit()
    flash(f"Email sent to {candidate.first_name or candidate.email}.", "success")
    return redirect(url_for("recruiter.email_center"))


@recruiter.route("/employer/email-center/draft/<int:draft_id>/delete", methods=["POST"])
@login_required
@employer_required
def delete_draft(draft_id):
    company = get_owned_company()
    draft = _owned_draft_or_404(company, draft_id)
    if draft.status == "draft" or draft.status == "failed":
        db.session.delete(draft)
        db.session.commit()
        flash("Draft deleted.", "success")
    return redirect(url_for("recruiter.email_center"))
