"""Polite, cached HTTP for scan sources (identifying user agent, timeouts, on-disk cache)."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from offline_model_archive import __version__

USER_AGENT = (
    f"offline-model-archive/{__version__} (+https://github.com/joshuaburkhart/OfflineModelArchive)"
)


@dataclass
class SourceStatus:
    name: str
    url: str
    ok: bool = False
    items: int = 0
    fetched: float | None = None
    from_cache: bool = False
    error: str | None = None
    note: str = ""


@dataclass
class Fetcher:
    """GET with a per-URL cache. A fresh cache entry is reused; a stale one is used on failure."""

    cache_dir: Path | None = None
    ttl_seconds: float = 6 * 3600
    timeout: float = 60.0
    client: httpx.Client | None = None
    retries: int = 4
    sleep: Callable[[float], None] = time.sleep
    statuses: dict[str, SourceStatus] = field(default_factory=dict)

    def _cache_path(self, url: str, headers: dict[str, str]) -> Path | None:
        if self.cache_dir is None:
            return None
        key = hashlib.sha256((url + json.dumps(sorted(headers.items()))).encode()).hexdigest()[:24]
        return self.cache_dir / f"{key}.bin"

    def get(self, url: str, headers: dict[str, str] | None = None) -> tuple[bytes, bool, float]:
        """Return (body, from_cache, fetched_epoch). Raises httpx.HTTPError if nothing usable."""
        headers = headers or {}
        cache = self._cache_path(
            url, {k: v for k, v in headers.items() if k.lower() != "x-api-key"}
        )
        if cache and cache.exists() and time.time() - cache.stat().st_mtime < self.ttl_seconds:
            return cache.read_bytes(), True, cache.stat().st_mtime
        try:
            client = self.client or httpx.Client(follow_redirects=True, timeout=self.timeout)
            try:
                for attempt in range(self.retries + 1):
                    r = client.get(url, headers={"User-Agent": USER_AGENT, **headers})
                    if r.status_code in (429, 503) and attempt < self.retries:
                        # Respect rate limits: honor Retry-After, else back off exponentially.
                        wait = _retry_after(r.headers.get("Retry-After"), 2.0 * 2**attempt)
                        self.sleep(min(wait, 60.0))
                        continue
                    break
                r.raise_for_status()
                body = r.content
            finally:
                if self.client is None:
                    client.close()
        except httpx.HTTPError:
            if cache and cache.exists():  # stale but better than nothing; reported as cached
                return cache.read_bytes(), True, cache.stat().st_mtime
            raise
        if cache:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_bytes(body)
        return body, False, time.time()

    def get_json(self, url: str, headers: dict[str, str] | None = None) -> tuple[Any, bool, float]:
        body, cached, when = self.get(url, headers)
        return json.loads(body), cached, when


def _retry_after(value: str | None, default: float) -> float:
    try:
        return max(0.0, float(value)) if value else default
    except ValueError:
        return default
