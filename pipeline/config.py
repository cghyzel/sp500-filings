from __future__ import annotations

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
FILINGS = DATA / "filings"
DIGESTS = DATA / "digests"   # one per week, e.g. 2026-W50.json
COUNTS = DATA / "counts"     # filing counts per day, e.g. 2026-12-07.json
CACHE = ROOT / ".cache"
SITE = ROOT / "site"
TEMPLATES = ROOT / "templates"
ASSETS = ROOT / "assets"

SITE_URL = os.environ.get("SITE_URL", "https://cghyzel.github.io/sp500-filings/")
REPO_URL = os.environ.get("REPO_URL", "https://github.com/cghyzel/sp500-filings")
HOMEPAGE_URL = "https://cghyzel.github.io/"


def load() -> dict:
    with open(ROOT / "config" / "universe.yml", encoding="utf-8") as f:
        return yaml.safe_load(f)
