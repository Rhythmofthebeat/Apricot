"""Run:  .venv/bin/python tests/test_image_utils.py
Exercises image_utils.normalize_image on generated images - no network, no DB."""
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PIL import Image

import image_utils as iu

failed = 0


def check(name, cond):
    global failed
    print("PASS" if cond else "FAIL", name)
    failed += 0 if cond else 1


def save(img, fmt, **kw):
    b = io.BytesIO(); img.save(b, fmt, **kw); return b.getvalue()


def opens(data):
    return Image.open(io.BytesIO(data))


def rejected(data):
    try:
        iu.normalize_image(data); return None
    except iu.ImageError as e:
        return str(e)


# ---- formats people really upload ----
base = Image.new("RGB", (300, 200), (200, 30, 30))
for name, data in [
    ("PNG", save(base, "PNG")), ("JPEG", save(base, "JPEG")), ("WebP", save(base, "WEBP")),
    ("GIF", save(base.convert("P"), "GIF")), ("BMP", save(base, "BMP")), ("TIFF", save(base, "TIFF")),
]:
    out, w, h = iu.normalize_image(data)
    check(f"{name} is accepted and returned as a valid PNG", opens(out).format == "PNG" and (w, h) == (300, 200))

if iu.HEIF_SUPPORTED:
    import pillow_heif
    hb = io.BytesIO(); pillow_heif.from_pillow(base).save(hb, format="HEIF"); heic = hb.getvalue()
    check("iPhone HEIC is recognised by its bytes", iu.sniff_format(heic) == "HEIF")
    out, w, h = iu.normalize_image(heic)
    check("iPhone HEIC photo is converted", opens(out).format == "PNG" and (w, h) == (300, 200))
else:
    print("SKIP HEIC (pillow_heif not installed)")

# ---- transparency becomes white, not black ----
rgba = Image.new("RGBA", (50, 50), (0, 0, 0, 0))
out, _, _ = iu.normalize_image(save(rgba, "PNG"))
check("fully transparent logo background becomes white", opens(out).convert("RGB").getpixel((5, 5)) == (255, 255, 255))
pal = Image.new("P", (20, 20)); pal.info["transparency"] = 0
out, _, _ = iu.normalize_image(save(pal, "PNG", transparency=0))
check("palette PNG with transparency is handled", opens(out).mode == "RGB")

# ---- phone photos: EXIF rotation applied, metadata stripped ----
photo = Image.new("RGB", (200, 100), (0, 0, 255))
exif = Image.Exif(); exif[274] = 6; exif[0x010F] = "Apple"           # orientation = rotate 90, make = Apple
jpg = save(photo, "JPEG", exif=exif)
out, w, h = iu.normalize_image(jpg)
check("sideways phone photo is rotated upright (200x100 -> 100x200)", (w, h) == (100, 200))
check("EXIF/GPS metadata is stripped from the stored image", not opens(out).getexif())

# ---- resizing ----
out, w, h = iu.normalize_image(save(Image.new("RGB", (2000, 1000)), "PNG"), max_size=(800, 800))
check("large logo shrinks into the box, keeping its shape", (w, h) == (800, 400))
out, w, h = iu.normalize_image(save(Image.new("RGB", (100, 50)), "PNG"), max_size=(800, 800))
check("small logo is never enlarged", (w, h) == (100, 50))
out, _, _ = iu.normalize_image(save(base, "PNG"), out_format="JPEG")
check("JPEG output option works (for OCR)", opens(out).format == "JPEG")

# ---- animated GIF: first frame ----
frames = [Image.new("P", (40, 40), 1), Image.new("P", (40, 40), 2)]
gif = io.BytesIO(); frames[0].save(gif, "GIF", save_all=True, append_images=frames[1:])
check("animated GIF becomes a still", opens(iu.normalize_image(gif.getvalue())[0]).format == "PNG")

# ---- things that must be refused, with a human message ----
check("empty file refused", "empty" in (rejected(b"") or ""))
check("text file renamed .png refused", "doesn't look like an image" in (rejected(b"hello, I am a resume") or ""))
check("SVG (can carry scripts) refused", rejected(b'<svg xmlns="http://www.w3.org/2000/svg"><script>x</script></svg>') is not None)
check("PDF refused as an image", rejected(b"%PDF-1.4 ...") is not None)
check("damaged PNG refused", "damaged" in (rejected(b"\x89PNG\r\n\x1a\n" + b"garbage" * 50) or ""))
check("truncated JPEG refused", rejected(jpg[: len(jpg) // 3]) is not None)
check("oversized upload refused before decoding", "too large" in (rejected(b"\x89PNG\r\n\x1a\n" + b"0" * (iu.MAX_UPLOAD_BYTES + 1)) or ""))
bomb = save(Image.new("1", (20000, 20000)), "PNG")          # tiny file, 400 megapixels
check("decompression bomb refused (small file, huge pixels)", len(bomb) < iu.MAX_UPLOAD_BYTES and "too many pixels" in (rejected(bomb) or ""))
sys.exit(1 if failed else 0)
