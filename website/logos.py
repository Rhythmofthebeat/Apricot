"""Company logos that survive deploys.

Logos used to exist only as files in static/logos, and the host wipes the disk on
every deploy - so logos vanished. The cleaned PNG is now also stored in the
database (company.logo_data); the files are just a cache the templates already
point at, and `restore_missing_logos` rewrites any that are gone at startup."""
import logging
import os

from flask import current_app

logger = logging.getLogger(__name__)


def logos_dir():
    path = current_app.config.get("LOGOS_DIR") or os.path.join(os.path.dirname(__file__), "static", "logos")
    os.makedirs(path, exist_ok=True)
    return path


def save_logo(company, png_bytes):
    """Write the cache file and remember the bytes. Caller commits."""
    name = f"company_{company.id}.png"
    with open(os.path.join(logos_dir(), name), "wb") as f:
        f.write(png_bytes)
    company.logo_filename = name
    company.logo_data = png_bytes
    company.logo_version = (company.logo_version or 0) + 1


def remove_logo(company):
    if company.logo_filename:
        try:
            os.remove(os.path.join(logos_dir(), company.logo_filename))
        except FileNotFoundError:
            pass
    company.logo_filename = None
    company.logo_data = None
    company.logo_version = (company.logo_version or 0) + 1


def restore_missing_logos(app):
    """Rewrite cache files that a redeploy deleted. Safe to run on every start."""
    from .models import Company
    restored = 0
    with app.app_context():
        for c in Company.query.filter(Company.logo_data.isnot(None)).all():
            if not c.logo_filename:
                continue
            path = os.path.join(logos_dir(), c.logo_filename)
            if not os.path.exists(path):
                try:
                    with open(path, "wb") as f:
                        f.write(c.logo_data)
                    restored += 1
                except OSError:
                    logger.exception("Could not restore logo for company %s", c.id)
    if restored:
        logger.info("Restored %s company logo(s) after a redeploy", restored)
    return restored
