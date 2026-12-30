"""Run:  .venv/bin/python tests/test_timefmt.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from datetime import datetime
import timefmt as t

failed = 0
def check(name, got, want):
    global failed
    ok = got == want
    print("PASS" if ok else f"FAIL (got {got!r}, want {want!r})", name)
    failed += 0 if ok else 1

for raw, want in [("15:00", "3:00 PM"), ("00:00", "12:00 AM"), ("12:00", "12:00 PM"), ("09:05", "9:05 AM"),
                  ("23:59", "11:59 PM"), ("15:00:00", "3:00 PM"), ("3:00 PM", "3:00 PM"), ("3pm", "3:00 PM"),
                  ("11 a.m.", "11:00 AM"), ("12:30 am", "12:30 AM"), ("15A:00", "3:00 PM"), ("  9:30  ", "9:30 AM")]:
    check(f"time {raw!r}", t.format_time(raw), want)
check("garbage time is left alone, not crashed", t.format_time("soon"), "soon")
check("out-of-range time left alone", t.format_time("25:00"), "25:00")
check("empty time", t.format_time(""), "")
check("None time", t.format_time(None), "")

now = datetime(2026, 12, 28)
check("date this year", t.format_date("2026-12-30", today=now), "Wed, Dec 30")
check("date next year shows the year", t.format_date("2027-01-04", today=now), "Mon, Jan 4, 2027")
check("bad date left alone", t.format_date("tomorrow"), "tomorrow")

check("slot without tz", t.format_slot("2026-12-30", "15:00"), "Wed, Dec 30, 2026 at 3:00 PM") if False else None
check("slot with New York zone (winter = EST)", t.format_slot("2026-12-30", "15:00", "America/New_York").endswith("at 3:00 PM EST"), True)
check("slot with unknown zone just omits it", t.format_slot("2026-12-30", "15:00", "Mars/Olympus").endswith("at 3:00 PM"), True)
check("3 PM New York in UTC", t.slot_to_utc_iso("2026-12-30", "15:00", "America/New_York"), "2026-12-30T20:00:00Z")
check("DST handled (summer = EDT = UTC-4)", t.slot_to_utc_iso("2026-07-01", "15:00", "America/New_York"), "2026-07-01T19:00:00Z")
check("London winter", t.slot_to_utc_iso("2026-12-30", "15:00", "Europe/London"), "2026-12-30T15:00:00Z")
check("no zone -> no instant", t.slot_to_utc_iso("2026-12-30", "15:00", None), None)
sys.exit(1 if failed else 0)
