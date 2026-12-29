"""Rules for the candidate data we keep and the (opt-in) dataset built from it.

Pure: no Flask, no DB. Two ideas:
  * Data is saved to the candidate's own account for their benefit (practice history).
  * It only goes into any wider dataset if the candidate separately opted in, and even
    then identifying details are stripped and the person is a one-way pseudonym.

Scrubbing is BEST-EFFORT (regexes can't catch every identifying detail in free text),
so exports are for internal analysis/model improvement and must not be sold or shared
as "fully anonymous" without a stronger review."""
import hashlib
import hmac
import re

CONSENT_VERSION = "1"     # bump to re-ask everyone when the wording or the uses change

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_URL = re.compile(r"(?:https?://|www\.)\S+|\b(?:linkedin|github|twitter|x|facebook|instagram)\.com/\S+", re.I)
_PHONE = re.compile(r"(?<!\w)(?:\+?\d{1,3}[\s.\-]?)?(?:\(\d{2,4}\)|\d{2,4})[\s.\-]?\d{3,4}[\s.\-]?\d{3,4}(?!\w)")
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_LONG_NUMBER = re.compile(r"\b\d{9,}\b")
_ZIP_ADDRESS = re.compile(r"\b\d{1,5}\s+[A-Z][A-Za-z0-9.\s]{2,30}\s(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct)\b\.?", re.I)


def scrub_pii(text, known_names=()):
    """Replace emails, phone numbers, links, street addresses, ID-like numbers and the
    person's own names with placeholders."""
    if not text:
        return ""
    out = str(text)
    out = _EMAIL.sub("[email]", out)
    out = _URL.sub("[link]", out)
    out = _SSN.sub("[id]", out)
    out = _ZIP_ADDRESS.sub("[address]", out)
    out = _PHONE.sub(lambda m: "[phone]" if len(re.sub(r"\D", "", m.group(0))) >= 7 else m.group(0), out)
    out = _LONG_NUMBER.sub("[number]", out)
    for name in sorted({n.strip() for n in known_names if n and len(n.strip()) >= 2}, key=len, reverse=True):
        out = re.sub(rf"\b{re.escape(name)}\b", "[name]", out, flags=re.I)
    return out


def pseudonym(user_id, secret):
    """A stable one-way id: records from the same person can be grouped, but the id can't
    be turned back into the user (or reproduced) without the server's secret."""
    return hmac.new(str(secret).encode(), f"candidate:{int(user_id)}".encode(), hashlib.sha256).hexdigest()[:16]


def name_hints(first_name=None, email=None, extra=()):
    names = [first_name or ""]
    if email and "@" in email:
        local = re.split(r"[._\-+0-9]", email.split("@")[0])
        names += [p for p in local if len(p) >= 3]
    return [n for n in [*names, *extra] if n]


def scrub_turns(turns, names=()):
    return [{"role": t.get("role"), "content": scrub_pii(t.get("content", ""), names)}
            for t in (turns or []) if t.get("role") in ("user", "assistant") and t.get("content")]


def record(kind, user_id, secret, names, **fields):
    """One dataset line. Never contains the user id, email or name."""
    rec = {"candidate": pseudonym(user_id, secret), "kind": kind}
    for k, v in fields.items():
        if isinstance(v, str):
            rec[k] = scrub_pii(v, names)
        else:
            rec[k] = v
    return rec


def scrub_obj(value, names=()):
    """scrub_pii over every string inside nested dicts/lists (coaching reports etc.)."""
    if isinstance(value, str):
        return scrub_pii(value, names)
    if isinstance(value, list):
        return [scrub_obj(v, names) for v in value]
    if isinstance(value, dict):
        return {k: scrub_obj(v, names) for k, v in value.items()}
    return value
