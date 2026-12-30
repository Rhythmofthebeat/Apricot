"""Production hardening that needs no database: real client IPs behind the
host's proxy, safe session cookies and baseline security headers.

Kept separate from create_app so it can be unit-tested on a bare Flask app."""
import logging
import os

from werkzeug.middleware.proxy_fix import ProxyFix

logger = logging.getLogger(__name__)

DEFAULT_DEV_SECRET = 'ebsjkfbsdjkfbjkdfb'


def running_behind_proxy():
    # Render sets RENDER=true. Locally nothing is in front of the app, and
    # trusting X-Forwarded-For there would let any client spoof its IP.
    return bool(os.environ.get('RENDER')) or os.environ.get('TRUST_PROXY') == '1'


def harden_app(app, behind_proxy=None):
    behind_proxy = running_behind_proxy() if behind_proxy is None else behind_proxy

    if behind_proxy:
        # One trusted hop (the host's load balancer). Without this every
        # request appears to come from the proxy's IP, so every per-IP rate
        # limit becomes ONE shared bucket for all users: a few people hitting
        # a limit would lock everybody out. It also fixes recorded IPs.
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Lax',          # blocks cross-site POSTs from carrying the session
        SESSION_COOKIE_SECURE=behind_proxy,     # https only in production
        REMEMBER_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_SAMESITE='Lax',
        REMEMBER_COOKIE_SECURE=behind_proxy,
    )

    if app.config.get('SECRET_KEY') == DEFAULT_DEV_SECRET and behind_proxy:
        logger.critical("SECRET_KEY is the built-in default in production - anyone can forge sessions. "
                        "Set a random SECRET_KEY now.")

    @app.after_request
    def _security_headers(resp):
        resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
        resp.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
        resp.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        # Pages that carry a user's interview, results or settings must not be
        # kept by shared caches or the back button after logout.
        if resp.mimetype == 'text/html':
            resp.headers.setdefault('Cache-Control', 'no-store')
        return resp

    return app
