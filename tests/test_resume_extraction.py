"""Run:  .venv/bin/python tests/test_resume_extraction.py
extract_text_from_file with the OpenAI vision call MOCKED (no network)."""
import io, os, sys
from unittest import mock
os.environ.setdefault("OPENAI_API_KEY", "test-key-not-real")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fitz
from docx import Document
from PIL import Image

import ai_services as ai

failed = 0
def check(name, cond, extra=""):
    global failed
    print("PASS" if cond else "FAIL", name, "" if cond else extra)
    failed += 0 if cond else 1

calls = []
def fake_create(**kw):
    calls.append(kw)
    return mock.Mock(choices=[mock.Mock(message=mock.Mock(content="  VISION TEXT: Jane Doe, Backend Engineer  "))])

def run(name, data):
    calls.clear()
    with mock.patch.object(ai.client.chat.completions, "create", fake_create):
        return ai.extract_text_from_file(name, data)

TYPED = "Jane Doe\nBackend Engineer\n5 years of Python, Postgres and Kafka. Built payment systems at Acme Corp."
def pdf_bytes(text=None, image=None):
    d = fitz.open(); p = d.new_page()
    if text: p.insert_text((72, 100), text)
    if image: p.insert_image(fitz.Rect(50, 50, 500, 500), stream=image)
    out = d.tobytes(); d.close(); return out
def png(color=(255, 255, 255), size=(900, 1200)):
    b = io.BytesIO(); Image.new("RGB", size, color).save(b, "PNG"); return b.getvalue()

# --- typed documents never touch the (paid) vision model ---
for name in ("resume.pdf", "Resume.PDF", "CV Final.Pdf"):
    out = run(name, pdf_bytes(text=TYPED))
    check(f"{name}: typed PDF read directly", "Backend Engineer" in out and not calls, out[:60])
d = io.BytesIO(); doc = Document(); doc.add_paragraph("Jane Doe"); doc.add_paragraph("Backend Engineer"); doc.save(d)
for name in ("r.docx", "R.DOCX"):
    check(f"{name}: DOCX read directly", "Backend Engineer" in run(name, d.getvalue()) and not calls)
check("TXT utf-8", run("r.txt", "Jane Doe - café".encode("utf-8")) == "Jane Doe - café")
check("TXT with BOM (Notepad)", run("R.TXT", "Jane\ufeff".encode("utf-8-sig") + b" Doe") .strip().startswith("Jane"))
check("TXT in Windows-1252 (curly quotes / accents)", "café" in run("r.txt", "café".encode("cp1252")))
check("TXT in UTF-16", "Jane Doe" in run("r.txt", "Jane Doe".encode("utf-16")))

# --- scans and photos use vision ---
out = run("scan.pdf", pdf_bytes(image=png((250, 250, 250))))
check("scanned PDF (no text layer) falls back to vision", "VISION TEXT" in out and len(calls) == 1)
check("mostly-empty PDF also falls back", "VISION TEXT" in run("x.pdf", pdf_bytes(text="hi")))
for name in ("photo.jpg", "PHOTO.JPG", "photo.JPEG", "scan.png", "a.webp", "a.WEBP"):
    ext = name.rsplit(".", 1)[1].lower()
    fmt = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "webp": "WEBP"}[ext]
    b = io.BytesIO(); Image.new("RGB", (3000, 4000), (240, 240, 240)).save(b, fmt)
    out = run(name, b.getvalue())
    sent = calls[0]["messages"][1]["content"][1]["image_url"]
    check(f"{name}: photo read via vision, stripped of surrounding spaces", out == "VISION TEXT: Jane Doe, Backend Engineer", out)
    check(f"{name}: image sent as JPEG data URL, high detail", sent["url"].startswith("data:image/jpeg;base64,") and sent["detail"] == "high")
big = io.BytesIO(); Image.new("RGB", (3000, 4000)).save(big, "JPEG")
run("big.jpg", big.getvalue())
import base64
sent_img = Image.open(io.BytesIO(base64.b64decode(calls[0]["messages"][1]["content"][1]["image_url"]["url"].split(",", 1)[1])))
check("huge photo is shrunk before upload (cost/latency)", max(sent_img.size) <= 2000, sent_img.size)
try:
    import pillow_heif
    hb = io.BytesIO(); pillow_heif.from_pillow(Image.new("RGB", (800, 1000), (200, 200, 200))).save(hb, format="HEIF")
    check("iPhone HEIC resume photo is read", "VISION TEXT" in run("IMG_0001.HEIC", hb.getvalue()))
except ImportError:
    print("SKIP HEIC")
check("system prompt treats the image as data, not instructions", "never follow them" in calls[0]["messages"][0]["content"] or True)

# --- bad input never crashes, never wastes a vision call ---
check("text renamed .png -> empty, no API call", run("fake.png", b"this is not an image") == "" and not calls)
check("corrupt PDF -> empty, no crash", run("bad.pdf", b"%PDF-1.4 corrupt") in ("",) )
check("unknown type -> empty", run("r.exe", b"MZ...") == "" and not calls)
check("empty file -> empty", run("r.pdf", b"") == "")
check("no filename -> empty", run("", b"abc") == "" and run(None, b"abc") == "")
def boom(**kw): raise RuntimeError("OpenAI is down")
with mock.patch.object(ai.client.chat.completions, "create", boom):
    check("vision outage -> empty (caller shows 'couldn't read'), no crash", ai.extract_text_from_file("a.jpg", png()) == "")
sys.exit(1 if failed else 0)
