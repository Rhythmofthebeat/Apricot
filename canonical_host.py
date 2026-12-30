"""Send visitors on the old *.onrender.com address to the real domain."""
from urllib.parse import urlsplit

from flask import redirect, request


def redirect_render_host(app):
    @app.before_request
    def _to_public_domain():
        public = urlsplit(app.config.get("PUBLIC_BASE_URL") or "")
        host = request.host.split(":")[0].lower()
        # Page views only: a redirected POST (Stripe webhooks, form submits)
        # would be dropped or replayed as a GET.
        if request.method not in ("GET", "HEAD") or not host.endswith(".onrender.com"):
            return None
        if not public.netloc or public.hostname.endswith(".onrender.com"):
            return None
        return redirect(f"https://{public.netloc}{request.full_path.rstrip('?')}", code=301)
