"""Pure signup validation helpers (no Flask/DB) so they can be unit-tested."""
import re

MIN_PASSWORD_LENGTH = 8

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")

# Throwaway-inbox providers: never acceptable for an employer account.
DISPOSABLE_EMAIL_DOMAINS = {
    "mailinator.com", "guerrillamail.com", "10minutemail.com", "tempmail.com",
    "temp-mail.org", "yopmail.com", "trashmail.com", "sharklasers.com",
    "getnada.com", "throwawaymail.com", "dispostable.com", "maildrop.cc",
}


def email_domain(email):
    email = (email or "").strip().lower()
    return email.rsplit("@", 1)[-1] if "@" in email else ""


def validate_password(password, email="", first_name=""):
    """Return a list of human-readable problems (empty list = acceptable)."""
    password = password or ""
    problems = []
    if len(password) < MIN_PASSWORD_LENGTH:
        problems.append(f"at least {MIN_PASSWORD_LENGTH} characters")
    if not re.search(r"[a-z]", password):
        problems.append("a lowercase letter")
    if not re.search(r"[A-Z]", password):
        problems.append("an uppercase letter")
    if not re.search(r"\d", password):
        problems.append("a number")
    lowered = password.lower()
    local = (email or "").split("@")[0].lower()
    if local and len(local) >= 4 and local in lowered:
        problems.append("no part of your email address")
    if first_name and len(first_name.strip()) >= 4 and first_name.strip().lower() in lowered:
        problems.append("not your name")
    return problems


def password_error_message(password, email="", first_name=""):
    problems = validate_password(password, email, first_name)
    if not problems:
        return None
    return "Password needs: " + ", ".join(problems) + "."


def validate_email(email, role, free_domains):
    """Return an error message, or None if the email is acceptable for the role."""
    email = (email or "").strip().lower()
    if not _EMAIL_RE.match(email):
        return "Enter a valid email address."
    domain = email_domain(email)
    if domain in DISPOSABLE_EMAIL_DOMAINS:
        return "Disposable email addresses aren't allowed. Please use a permanent address."
    if role == "employer" and domain in free_domains:
        return "Please sign up with your company email address, not a personal email provider."
    return None
