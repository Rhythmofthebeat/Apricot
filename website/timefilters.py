"""Jinja filters for meeting dates/times (see timefmt.py)."""
from markupsafe import Markup, escape

import timefmt


def register_time_filters(app):
    @app.template_filter('fmt_time')
    def fmt_time_filter(t):
        return timefmt.format_time(t)

    @app.template_filter('fmt_date')
    def fmt_date_filter(d):
        return timefmt.format_date(d)

    @app.template_filter('fmt_slot')
    def fmt_slot_filter(date, time=None, tz=None):
        """"Wed, Dec 30 at 3:00 PM EST". When the zone is known the span also
        carries the exact UTC instant, and a tiny script in base.html rewrites
        it in the VIEWER'S own time zone."""
        text = escape(timefmt.format_slot(date, time, tz))
        utc = timefmt.slot_to_utc_iso(date, time, tz)
        if utc:
            return Markup('<span class="slot-time" data-utc="%s">%s</span>') % (utc, text)
        return Markup(text)
