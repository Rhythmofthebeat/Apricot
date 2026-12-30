"""Run:  .venv/bin/python tests/test_hardening.py
Tests website/hardening.py on a bare Flask app - no database, no network."""
import importlib.util
import sys
from pathlib import Path

from flask import Flask, jsonify, request, session

spec = importlib.util.spec_from_file_location(
    "hardening", Path(__file__).resolve().parent.parent / "website" / "hardening.py")
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)

failed = 0


def check(name, cond):
    global failed
    print("PASS" if cond else "FAIL", name)
    failed += 0 if cond else 1


def make(behind_proxy):
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "x" * 32
    h.harden_app(app, behind_proxy=behind_proxy)

    @app.route("/ip")
    def ip():
        session["u"] = 1
        return jsonify(ip=request.remote_addr, scheme=request.scheme)

    @app.route("/page")
    def page():
        return "<html></html>"

    @app.route("/data")
    def data():
        return jsonify(ok=1)
    return app


prod = make(True).test_client()
r = prod.get("/ip", headers={"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"})
check("behind the proxy: real client IP is used", r.get_json()["ip"] == "203.0.113.9")
check("behind the proxy: https scheme is seen", r.get_json()["scheme"] == "https")
r2 = prod.get("/ip", headers={"X-Forwarded-For": "6.6.6.6, 203.0.113.9"})
check("a client-forged first hop is ignored (only the proxy's hop is trusted)", r2.get_json()["ip"] == "203.0.113.9")
cookie = r.headers.get("Set-Cookie", "")
check("session cookie is HttpOnly, SameSite=Lax and Secure",
      "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Secure" in cookie)

local = make(False).test_client()
r3 = local.get("/ip", headers={"X-Forwarded-For": "6.6.6.6"})
check("not behind a proxy: forwarded headers are NOT trusted (no IP spoofing)", r3.get_json()["ip"] != "6.6.6.6")
check("local cookie is not Secure-only (so http dev still works)", "Secure" not in r3.headers.get("Set-Cookie", ""))

page = prod.get("/page")
check("security headers present",
      page.headers["X-Content-Type-Options"] == "nosniff" and page.headers["X-Frame-Options"] == "SAMEORIGIN"
      and "Referrer-Policy" in page.headers)
check("HTML pages are not cached", page.headers.get("Cache-Control") == "no-store")
check("JSON responses are left alone", "no-store" not in prod.get("/data").headers.get("Cache-Control", ""))
sys.exit(1 if failed else 0)
