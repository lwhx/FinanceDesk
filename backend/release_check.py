"""User-initiated, anonymous comparison against this project's public stable release."""
import re
import threading
import time

import httpx

from . import __version__

_RELEASE_API = "https://api.github.com/repos/lwhx/FinanceDesk/releases/latest"
_TAG = re.compile(r"v(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})\.(0|[1-9]\d{0,8})", re.ASCII)
_lock = threading.Lock()
_cache = None


def _fetch():
    # Do not forward session headers, site origin, tokens, credentials or deployment info.
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=5.0) as client:
        response = client.get(_RELEASE_API, headers={"Accept": "application/vnd.github+json"})
        response.raise_for_status()
        data = response.json()
    if not (isinstance(data, dict) and data.get("draft") is False and data.get("prerelease") is False
            and isinstance(data.get("tag_name"), str) and _TAG.fullmatch(data["tag_name"])):
        raise ValueError("invalid_release")
    return data["tag_name"]


def latest():
    global _cache
    with _lock:
        if not _cache or time.monotonic() >= _cache[0]:
            try:
                tag = _fetch()
            except (httpx.HTTPError, ValueError, RecursionError):
                tag = None
            _cache = (time.monotonic() + (900 if tag else 30), tag, int(time.time()))
        _, tag, checked = _cache
    result = {"checked_at": checked, "latest": tag, "current": __version__, "status": "unavailable"}
    if tag:
        current = tuple(map(int, __version__.split(".")))
        target = tuple(map(int, tag[1:].split(".")))
        result["status"] = "update" if current < target else "current" if current == target else "ahead"
    return result
