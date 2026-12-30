"""Hiring-pipeline stage logic (pure, no Flask/DB).

Stages are mutually exclusive, so a candidate is counted in exactly one place.
"Shortlisted" is derived: an applicant still in the 'applied' status whose
resume match is strong. The moment their status moves to 'interviewing'
(or hired/rejected) they leave Shortlisted - they can never be counted twice.
"""

SHORTLIST_MIN_SCORE = 70

STAGES = ("applied", "shortlisted", "interviewing", "hired", "rejected")


def stage_for(status, match_score):
    status = (status or "applied").lower()
    if status == "applied":
        if match_score is not None and match_score >= SHORTLIST_MIN_SCORE:
            return "shortlisted"
        return "applied"
    if status in ("interviewing", "hired", "rejected"):
        return status
    return "applied"


def funnel(applications):
    """applications: iterable of objects with .status and .match_score.
    Returns {stage: count} with every stage present."""
    counts = {s: 0 for s in STAGES}
    for a in applications:
        counts[stage_for(a.status, a.match_score)] += 1
    return counts
