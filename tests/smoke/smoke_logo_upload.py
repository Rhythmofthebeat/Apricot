"""Run with the project venv:  .venv/bin/python tests/smoke/smoke_logo_upload.py

Company-logo upload through the REAL route on a THROWAWAY in-memory DB, writing into a
temp folder (never the repo's static dir). Covers the formats people really upload, and
that a logo survives the host wiping its disk."""
import io, os, shutil, sys, tempfile
from pathlib import Path

REPO = str(Path(__file__).resolve().parent.parent.parent)
sys.path.insert(0, REPO)

import jinja2
from flask import Flask
from flask_login import LoginManager
from PIL import Image

from website import db, limiter
from website.models import User, Company
from website.employer import employer
from website.logos import restore_missing_logos

TMP = tempfile.mkdtemp(prefix="logos_smoke_")
URI = "sqlite:///:memory:"
app = Flask(__name__, template_folder=REPO + "/website/templates")
app.config.update(SECRET_KEY="t", SQLALCHEMY_DATABASE_URI=URI, TESTING=True, SERVER_NAME="localhost",
                  LOGOS_DIR=TMP, RATELIMIT_ENABLED=False)
app.jinja_loader = jinja2.ChoiceLoader([jinja2.DictLoader({"base.html": "{% block content %}{% endblock %}"}), app.jinja_loader])
db.init_app(app); limiter.init_app(app)
lm = LoginManager(app); lm.user_loader(lambda uid: db.session.get(User, int(uid)))
app.register_blueprint(employer)
assert str(app.config["SQLALCHEMY_DATABASE_URI"]) == URI
with app.app_context():
    assert str(db.engine.url) == URI
    db.create_all()
    emp = User(email="e@x.com", role="employer"); db.session.add(emp); db.session.commit()
    co = Company(owner_user_id=emp.id, name="Acme"); db.session.add(co); db.session.commit()
    EID, CO = emp.id, co.id

passed = failed = 0
def check(name, cond, extra=""):
    global passed, failed
    print("PASS" if cond else "FAIL", name, "" if cond else extra)
    passed += bool(cond); failed += (not cond)

c = app.test_client()
with c.session_transaction() as s:
    s["_user_id"] = str(EID); s["_fresh"] = True

def img(fmt, size=(600, 300), mode="RGB", color=(30, 100, 220), **kw):
    b = io.BytesIO(); Image.new(mode, size, color).save(b, fmt, **kw); return b.getvalue()

def upload(data, name):
    return c.post("/employer/company/logo", data={"logo": (io.BytesIO(data), name)},
                  content_type="multipart/form-data", follow_redirects=False)

def company():
    with app.app_context():
        co = db.session.get(Company, CO)
        return co.logo_filename, co.logo_data, co.logo_version

def flashes():
    with c.session_transaction() as s:
        return [m for _, m in s.get("_flashes", [])]

for label, data, name in [("PNG", img("PNG"), "logo.png"), ("JPEG", img("JPEG"), "logo.jpg"),
                          ("WebP", img("WEBP"), "logo.webp"), ("GIF", img("GIF"), "logo.gif"),
                          ("UPPERCASE name", img("PNG"), "LOGO.PNG"),
                          ("transparent PNG", img("PNG", mode="RGBA", color=(0, 0, 0, 0)), "t.png")]:
    before = company()[2] or 0
    upload(data, name)
    fn, blob, ver = company()
    check(f"{label} uploads", fn == f"company_{CO}.png" and blob and ver == before + 1, flashes())
    check(f"{label}: stored file is a real PNG", Image.open(io.BytesIO(blob)).format == "PNG")

try:
    import pillow_heif
    hb = io.BytesIO(); pillow_heif.from_pillow(Image.new("RGB", (400, 400), (200, 50, 50))).save(hb, format="HEIF")
    upload(hb.getvalue(), "IMG_1234.HEIC")
    check("iPhone HEIC uploads", company()[1] and Image.open(io.BytesIO(company()[1])).format == "PNG", flashes())
except ImportError:
    print("SKIP HEIC")

exif = Image.Exif(); exif[274] = 6
upload(img("JPEG", (400, 200), exif=exif), "phone.jpg")
check("sideways phone photo is stored upright", Image.open(io.BytesIO(company()[1])).size == (200, 400))
upload(img("PNG", (3000, 2000)), "big.png")
check("large logo is shrunk to 800px max", max(Image.open(io.BytesIO(company()[1])).size) == 800)

good = company()[1]
for label, data, name, want in [
    ("text renamed .png", b"i am a resume", "x.png", "doesn't look like an image"),
    ("empty file", b"", "x.png", "empty"),
    ("PDF renamed .jpg", b"%PDF-1.4 hello", "x.jpg", "doesn't look like an image"),
    ("SVG with script", b"<svg><script>alert(1)</script></svg>", "x.png", "doesn't look like an image"),
    ("damaged image", b"\x89PNG\r\n\x1a\n" + b"junk" * 100, "x.png", "damaged"),
    ("9 MB image", b"\x89PNG\r\n\x1a\n" + b"0" * (9 * 1024 * 1024), "x.png", "too large"),
    ("unsupported extension", img("PNG"), "x.exe", "Unsupported file type")]:
    upload(data, name)
    check(f"rejects {label} with a clear message", any(want in m for m in flashes()), flashes())
    check(f"...and keeps the existing logo ({label})", company()[1] == good)

# the host wipes its disk on deploy; the logo must come back
fn = company()[0]
shutil.rmtree(TMP); os.makedirs(TMP)
check("disk wipe really removed the file", not os.path.exists(os.path.join(TMP, fn)))
n = restore_missing_logos(app)
check("logo is restored from the database at startup", n == 1 and os.path.exists(os.path.join(TMP, fn)))
check("restored file matches what was uploaded", open(os.path.join(TMP, fn), "rb").read() == good)
check("restoring again changes nothing", restore_missing_logos(app) == 0)

c.post("/employer/company/settings", data={"action": "remove_logo"})
fn2, blob2, _ = company()
check("remove logo clears file reference and stored bytes", fn2 is None and blob2 is None, flashes())
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{passed} passed, {failed} failed"); sys.exit(1 if failed else 0)
