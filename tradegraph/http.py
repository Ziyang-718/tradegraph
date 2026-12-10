"""Small HTTP helpers (standard library only) with retries and streaming downloads."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable

USER_AGENT = "tradegraph/0.1 (+https://github.com/topics/relate)"


def build_url(base: str, params: dict[str, Any] | Iterable[tuple[str, Any]]) -> str:
    """Build a URL; list values expand into repeated parameters and None is skipped."""
    items = params.items() if isinstance(params, dict) else params
    pairs: list[tuple[str, str]] = []
    for key, value in items:
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            pairs.extend((key, str(v)) for v in value)
        else:
            pairs.append((key, str(value)))
    return f"{base}?{urllib.parse.urlencode(pairs)}" if pairs else base


def http_request(url: str, *, data: bytes | None = None, headers: dict[str, str] | None = None,
                 retries: int = 4, timeout: int = 90, backoff: float = 2.0) -> bytes:
    """GET (or POST when data is given) with exponential backoff on 429/5xx/network errors."""
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json, */*"}
    hdrs.update(headers or {})
    last: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            body = exc.read()[:400].decode("utf-8", "replace")
            last = RuntimeError(f"HTTP {exc.code} for {url}: {body}")
            if exc.code not in (429, 500, 502, 503, 504):
                raise last from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last = RuntimeError(f"Network error for {url}: {exc}")
        time.sleep(backoff ** attempt)
    assert last is not None
    raise last


def get_json(url: str, headers: dict[str, str] | None = None, **kw) -> Any:
    return json.loads(http_request(url, headers=headers, **kw).decode("utf-8"))


def post_json(url: str, payload: dict, headers: dict[str, str] | None = None, **kw) -> Any:
    hdrs = {"Content-Type": "application/json"}
    hdrs.update(headers or {})
    body = json.dumps(payload).encode("utf-8")
    return json.loads(http_request(url, data=body, headers=hdrs, **kw).decode("utf-8"))


def download(url: str, dest: Path, max_age_hours: float = 24, chunk: int = 1 << 20) -> Path:
    """Stream a large file to disk; reuse a cached copy younger than max_age_hours."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and time.time() - dest.stat().st_mtime < max_age_hours * 3600:
        print(f"[cache] using {dest}")
        return dest
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    print(f"[download] {url}")
    with urllib.request.urlopen(req, timeout=300) as resp, open(tmp, "wb") as fh:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while True:
            buf = resp.read(chunk)
            if not buf:
                break
            fh.write(buf)
            done += len(buf)
            if total:
                print(f"\r  {done / 1e6:.0f} / {total / 1e6:.0f} MB", end="", flush=True)
    print()
    tmp.replace(dest)
    return dest
