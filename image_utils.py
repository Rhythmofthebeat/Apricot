"""Safe, consistent handling of user-uploaded images (logos, resume photos).

Pure: no Flask, no database, no network. Everything that accepts an image goes
through `normalize_image`, which:
  - trusts the file's CONTENT, not its name (a .txt renamed .png is rejected);
  - opens iPhone HEIC/HEIF as well as PNG/JPEG/GIF/WebP/BMP/TIFF;
  - applies the camera's EXIF rotation (phone photos otherwise upload sideways);
  - flattens transparency onto white (logos with see-through backgrounds);
  - refuses decompression bombs (a tiny file that expands to gigapixels);
  - returns clean, metadata-free bytes (strips EXIF/GPS from user photos).
"""
import io

from PIL import Image, ImageOps

try:  # iPhone photos are HEIC by default
    import pillow_heif
    pillow_heif.register_heif_opener()
    HEIF_SUPPORTED = True
except Exception:  # pragma: no cover - optional dependency
    HEIF_SUPPORTED = False

MAX_UPLOAD_BYTES = 8 * 1024 * 1024        # per image
MAX_PIXELS = 40_000_000                   # ~ a 40 MP phone photo; beyond this is refused
SUPPORTED_FORMATS = {"PNG", "JPEG", "GIF", "WEBP", "BMP", "TIFF", "MPO", "HEIF", "HEIC"}
IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp", "bmp", "tif", "tiff", "heic", "heif"}


class ImageError(ValueError):
    """Raised with a message that is safe to show to the user."""


def sniff_format(data):
    """Best-effort file type from the leading bytes, or None."""
    h = data[:16]
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if h.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if h[:6] in (b"GIF87a", b"GIF89a"):
        return "GIF"
    if h[:4] == b"RIFF" and h[8:12] == b"WEBP":
        return "WEBP"
    if h[:2] == b"BM":
        return "BMP"
    if h[:4] in (b"II*\x00", b"MM\x00*"):
        return "TIFF"
    if h[4:8] == b"ftyp" and h[8:12] in (b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1", b"heim", b"heis"):
        return "HEIF"
    return None


def normalize_image(data, max_size=None, quality=88, out_format="PNG"):
    """Validate and clean an uploaded image. Returns (bytes, width, height).

    max_size: (w, h) bounding box to shrink into (never enlarges).
    out_format: "PNG" (logos) or "JPEG" (photos headed to OCR, much smaller)."""
    if not data:
        raise ImageError("The uploaded file was empty. Please try again.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ImageError(f"That image is too large. Please use one under {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
    kind = sniff_format(data)
    if kind is None:
        raise ImageError("That doesn't look like an image file. Please use a PNG, JPG, WebP, GIF or HEIC photo.")
    if kind == "HEIF" and not HEIF_SUPPORTED:
        raise ImageError("HEIC photos aren't supported here yet. Please export it as a JPG or PNG.")

    try:
        img = Image.open(io.BytesIO(data))
        w, h = img.size
        if w * h > MAX_PIXELS:
            raise ImageError("That image has too many pixels. Please use a smaller one.")
        img.load()   # decode fully now so a corrupt file fails here, not later
    except ImageError:
        raise
    except Image.DecompressionBombError:
        raise ImageError("That image has too many pixels. Please use a smaller one.")
    except Exception:
        raise ImageError("We couldn't read that image - it may be damaged. Please try another file.")

    try:
        img.seek(0)                              # animated GIF/WebP: first frame
    except Exception:
        pass
    img = ImageOps.exif_transpose(img)           # upright, as the camera saw it

    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        img = bg
    else:
        img = img.convert("RGB")

    if max_size:
        img.thumbnail(max_size, Image.LANCZOS)

    out = io.BytesIO()
    if out_format == "JPEG":
        img.save(out, "JPEG", quality=quality, optimize=True)
    else:
        img.save(out, "PNG", optimize=True)
    return out.getvalue(), img.width, img.height
