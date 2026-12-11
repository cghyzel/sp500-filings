"""A polite SEC EDGAR client.

SEC fair-access rules: identify yourself with a User-Agent that includes contact details,
and stay under 10 requests per second. Set SEC_USER_AGENT, e.g. "sp500-filings Jane Doe jane@example.com".
Responses are cached on disk under .cache/ so reruns don't hit the SEC again.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

import requests

from .config import CACHE

MAX_RPS = 8.0


class EdgarError(RuntimeError):
    pass


def user_env(name: str) -> str:
    """An environment variable; on Windows also the saved user-level value, so one set with
    SetEnvironmentVariable(..., 'User') works without restarting the shell."""
    val = os.environ.get(name, "").strip()
    if not val and os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                val = str(winreg.QueryValueEx(k, name)[0]).strip()
        except OSError:
            pass
    return val


def sec_user_agent() -> str:
    return user_env("SEC_USER_AGENT")


class Edgar:
    def __init__(self, user_agent: str | None = None, cache_dir: Path = CACHE, offline: bool = False):
        ua = user_agent or sec_user_agent()
        if not ua and not offline:
            raise EdgarError(
                "SEC_USER_AGENT is not set. The SEC requires a contact, e.g. "
                '"sp500-filings Your Name you@example.com".'
            )
        self.offline = offline
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": ua, "Accept-Encoding": "gzip, deflate"})
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._last = 0.0
        self.requests_made = 0

    def _throttle(self) -> None:
        with self._lock:
            wait = self._last + 1.0 / MAX_RPS - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()

    def _cache_path(self, url: str) -> Path:
        h = hashlib.sha1(url.encode()).hexdigest()
        return self.cache_dir / h[:2] / h

    def get(self, url: str, *, cache: bool = True, allow_404: bool = False) -> bytes | None:
        path = self._cache_path(url)
        if cache and path.exists():
            data = path.read_bytes()
            return None if data == b"__404__" else data
        if self.offline:
            raise EdgarError(f"offline and not cached: {url}")
        last = ""
        for attempt in range(5):
            self._throttle()
            self.requests_made += 1
            try:
                r = self.session.get(url, timeout=60)
            except requests.RequestException as e:
                time.sleep(2 ** attempt)
                last = str(e)
                continue
            if r.status_code == 200:
                if cache:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(r.content)
                return r.content
            # A missing file is a 404, or on the Archives (S3-backed) a 403 AccessDenied. Not cached:
            # a daily index that isn't published yet appears later.
            if allow_404 and (r.status_code == 404 or (r.status_code == 403 and b"<Code>AccessDenied" in r.content)):
                return None
            if r.status_code in (403,) and attempt == 0 and b"Undeclared Automated Tool" in r.content:
                raise EdgarError("SEC refused the request: check SEC_USER_AGENT has a name and contact email.")
            if r.status_code in (403, 429, 500, 502, 503, 504):
                time.sleep(2 ** attempt + 1)
                last = f"HTTP {r.status_code}"
                continue
            raise EdgarError(f"HTTP {r.status_code} for {url}")
        raise EdgarError(f"giving up on {url}: {last}")

    def get_text(self, url: str, **kw) -> str | None:
        data = self.get(url, **kw)
        return None if data is None else data.decode("utf-8", errors="replace")

    def get_json(self, url: str, **kw):
        data = self.get(url, **kw)
        return None if data is None else json.loads(data)


def acc_nodash(acc: str) -> str:
    return acc.replace("-", "")


def filing_folder_url(cik: int, acc: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc_nodash(acc)}/"


def filing_index_url(cik: int, acc: str) -> str:
    return f"{filing_folder_url(cik, acc)}{acc}-index.htm"


def document_url(cik: int, acc: str, filename: str) -> str:
    return f"{filing_folder_url(cik, acc)}{filename}"
