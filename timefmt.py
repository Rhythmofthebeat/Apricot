"""Human-friendly dates and times for meetings, emails and chat.

Pure (no Flask, no DB). Times are STORED as the plain strings a browser's
<input type="date"> / <input type="time"> produces ("2026-12-30", "15:00"), so
everything here is for DISPLAY: "Wed, Dec 30" and "3:00 PM", with the time zone
when we know it, and a UTC instant so the page can show it in the viewer's own
zone (a 3 PM New York interview must not read as 3 PM to someone in London).
"""
import re
from datetime import datetime, timezone

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None


def _parse_time(raw):
    """-> (hour24, minute) or None. Accepts "15:00", "15:00:00", "3:00 PM",
    "3pm", "3 p.m." and tolerates stray junk like "15A:00"."""
    if raw is None:
        return None
    s = str(raw).strip().lower()
    if not s:
        return None
    ampm = None
    m = re.search(r"\b(a|p)\.?\s*m\.?", s) or re.search(r"(\d)\s*(a|p)\.?m?\.?\s*$", s)
    if m:
        ampm = m.group(m.lastindex)
    nums = re.findall(r"\d+", s)
    if not nums:
        return None
    hour = int(nums[0])
    minute = int(nums[1]) if len(nums) > 1 else 0
    if ampm:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if ampm == "p" else 0)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def format_time(raw):
    """"15:00" -> "3:00 PM"; unparseable input is returned unchanged."""
    p = _parse_time(raw)
    if not p:
        return raw or ""
    h, m = p
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def format_date(raw, today=None):
    """"2026-12-30" -> "Wed, Dec 30" (year added when it isn't the current one)."""
    try:
        d = datetime.strptime(str(raw).strip()[:10], "%Y-%m-%d")
    except (ValueError, TypeError):
        return raw or ""
    today = today or datetime.now()
    year = f", {d.year}" if d.year != today.year else ""
    return f"{d.strftime('%a, %b')} {d.day}{year}"


def _zone(tz):
    if not tz or ZoneInfo is None:
        return None
    try:
        return ZoneInfo(tz)
    except Exception:
        return None


def zone_label(date, time, tz):
    """Short zone name for that moment ("EST", "GMT+1"), or "" if unknown."""
    z, p = _zone(tz), _parse_time(time)
    try:
        d = datetime.strptime(str(date).strip()[:10], "%Y-%m-%d")
    except (ValueError, TypeError):
        return ""
    if not z or not p:
        return ""
    return d.replace(hour=p[0], minute=p[1], tzinfo=z).tzname() or ""


def format_slot(date, time, tz=None):
    """"Wed, Dec 30 at 3:00 PM EST" (zone only when we know it)."""
    out = format_date(date)
    t = format_time(time)
    if t:
        out += f" at {t}"
    label = zone_label(date, time, tz)
    return f"{out} {label}".strip() if label else out


def slot_to_utc_iso(date, time, tz):
    """The exact instant as UTC ISO text, so the browser can render it in the
    viewer's own zone. None if the zone or time isn't known."""
    z, p = _zone(tz), _parse_time(time)
    try:
        d = datetime.strptime(str(date).strip()[:10], "%Y-%m-%d")
    except (ValueError, TypeError):
        return None
    if not z or not p:
        return None
    return d.replace(hour=p[0], minute=p[1], tzinfo=z).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def valid_zone(tz):
    """The zone name if it is a real IANA zone, else None (never trust a form field)."""
    tz = (tz or "").strip()
    return tz if tz and _zone(tz) is not None else None


def format_stamp(dt):
    """A message timestamp like "Dec 28, 3:05 PM" (UTC; the page re-renders it in the
    viewer's zone from the ISO value sent alongside)."""
    if not dt:
        return ""
    hour = dt.hour % 12 or 12
    return f"{dt.strftime('%b')} {dt.day}, {hour}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def iso_utc(dt):
    if not dt:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
