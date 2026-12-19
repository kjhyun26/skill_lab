#!/usr/bin/env python3
"""Download public Agent Skill datasets into the project data layout.

Targets the sources discussed in `docs/v0/impl_v0_cx.md`:

- ClawHub full marketplace skill crawl (via public packages + skill endpoints)
- skills.sh full paginated API snapshots
- Malicious Or Not anonymous benchmark project artifact
- Optional GHArchive hourly raw archives for large-scale GitHub discovery

Outputs are placed under:

- data/skills/reference/marketplace_samples/
- data/benchmarks/malicious_or_not/
- data/source_snapshot_summary.json
- outputs/reports/malicious_or_not_data_summary.md
"""

from __future__ import annotations

import argparse
import base64
import collections
import concurrent.futures
import http.client
import io
import json
import shutil
import socket
import sys
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; claw-attack-dataset-downloader/1.0)"
DEFAULT_TIMEOUT = 60.0

CLAWHUB_PACKAGES_API = "https://clawhub.ai/api/v1/packages"
CLAWHUB_SKILL_API = "https://clawhub.ai/api/v1/skills/{slug}"
CLAWHUB_SCAN_API = "https://clawhub.ai/api/v1/skills/{slug}/scan"
CLAWHUB_DOWNLOAD_API = "https://clawhub.ai/api/v1/download?slug={slug}"

SKILLS_SH_SKILLS_API = "https://skills.sh/api/skills/all-time/{page}"
SKILLS_SH_AUDITS_API = "https://skills.sh/api/audits/{page}"

BENCHMARK_ZIP_URL = "https://anonymous.4open.science/api/repo/agent_skills/zip"
GHARCHIVE_URL = "https://data.gharchive.org/{date}-{hour}.json.gz"

ENTRY_EXTENSIONS = {
    ".py": "python",
    ".sh": "bash",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".rb": "ruby",
    ".go": "go",
    ".rs": "rust",
}


@dataclass(slots=True)
class ClawHubSkillResult:
    slug: str
    version: str | None
    verdict: str
    reason_codes: list[str]
    entry: str
    file_count: int
    path: str
    status: str


def repo_root_from_script() -> Path:
    return Path(__file__).resolve().parents[1]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def log(message: str) -> None:
    print(message, flush=True)


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def write_json(path: Path, payload: Any) -> None:
    ensure_dir(path.parent)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_bytes(path: Path, payload: bytes) -> None:
    ensure_dir(path.parent)
    path.write_bytes(payload)


def append_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    ensure_dir(path.parent)
    with path.open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def backoff_sleep(attempt: int, retry_after: str | None = None) -> None:
    if retry_after:
        try:
            delay = max(float(retry_after), 0.0)
            time.sleep(delay)
            return
        except ValueError:
            pass
    time.sleep(min(2**attempt, 10))


def install_local_proxy_tunnel(proxy_host: str, proxy_port: int) -> None:
    """Monkey-patch socket.create_connection to CONNECT-tunnel through a local HTTP proxy.

    After calling this, all outbound TCP connections (except to local addresses)
    are transparently routed through the local proxy.  This lets higher-level
    code (urllib, http.client, etc.) use a *remote* HTTP proxy while the
    underlying TCP connection reaches that remote proxy via the local one.
    """
    _original_create_connection = socket.create_connection
    _LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "0.0.0.0"})

    def _tunneled_create_connection(
        address: tuple[str, int],
        timeout: float = socket._GLOBAL_DEFAULT_TIMEOUT,  # type: ignore[attr-defined]
        source_address: tuple[str, int] | None = None,
    ) -> socket.socket:
        host, port = address
        if host in _LOCAL_HOSTS or host.startswith(("192.168.", "10.", "172.")):
            return _original_create_connection(
                address, timeout=timeout, source_address=source_address
            )
        sock = _original_create_connection(
            (proxy_host, proxy_port), timeout=timeout
        )
        connect_line = f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n"
        sock.sendall(connect_line.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buf += chunk
        status_line = buf.split(b"\r\n", 1)[0]
        if b"200" not in status_line:
            sock.close()
            raise ConnectionError(
                f"Local proxy CONNECT to {host}:{port} failed: {status_line.decode(errors='replace')}"
            )
        return sock

    socket.create_connection = _tunneled_create_connection  # type: ignore[assignment]
    log(f"[proxy] installed local tunnel via {proxy_host}:{proxy_port}")


def _parse_proxy_lines(raw: str) -> list[str]:
    """Parse lines of ``ip:port:user:pass`` into ``http://user:pass@ip:port`` URLs."""
    proxies: list[str] = []
    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(":")
        if len(parts) != 4:
            raise ValueError(f"Bad proxy line (expected ip:port:user:pass): {line}")
        ip, port, user, passwd = parts
        proxies.append(f"http://{user}:{passwd}@{ip}:{port}")
    return proxies


def load_proxy_file(path: str) -> list[str]:
    """Load proxy list from a local file."""
    proxies = _parse_proxy_lines(Path(path).read_text(encoding="utf-8"))
    if not proxies:
        raise ValueError(f"No proxies found in {path}")
    log(f"[proxy] loaded {len(proxies)} proxies from {path}")
    return proxies


def load_proxy_url(url: str, cache_path: Path | None = None) -> list[str]:
    """Load proxy list from a URL (e.g. Webshare download endpoint).

    Writes a cache copy to *cache_path* for reference / offline fallback.
    """
    raw = fetch_bytes(url, timeout=30.0, retries=3).decode("utf-8")
    proxies = _parse_proxy_lines(raw)
    if not proxies:
        raise ValueError(f"No proxies found at {url}")
    if cache_path is not None:
        ensure_dir(cache_path.parent)
        cache_path.write_text(raw, encoding="utf-8")
    log(f"[proxy] loaded {len(proxies)} proxies from URL")
    return proxies


class ProxyPool:
    """Thread-safe proxy pool with per-proxy, per-bucket sliding-window rate limiting.

    ClawHub has different rate limits per endpoint class:
        * ``download`` bucket (~20 req/min/IP) — the /download endpoint
        * ``meta`` bucket (~120 req/min/IP) — skill meta, scan, packages listing

    Supports hot-reload from a remote URL so the crawler can recover from
    rotated IPs without restarting.
    """

    BUCKETS = ("download", "meta")

    def __init__(
        self,
        proxies: list[str],
        download_rate: int = 18,
        meta_rate: int = 100,
        refresh_url: str | None = None,
        cache_path: Path | None = None,
    ) -> None:
        self.proxies = list(proxies)
        self.rates = {"download": download_rate, "meta": meta_rate}
        self.refresh_url = refresh_url
        self.cache_path = cache_path
        self._timestamps: dict[tuple[str, str], collections.deque[float]] = {
            (p, b): collections.deque() for p in self.proxies for b in self.BUCKETS
        }
        self._lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self._last_refresh_at = 0.0

    def assign(self, index: int) -> str:
        """Return the current proxy URL for a given shard index (round-robin)."""
        with self._lock:
            return self.proxies[index % len(self.proxies)]

    def acquire(self, proxy_url: str, bucket: str = "meta") -> None:
        """Block until *proxy_url*'s *bucket* rate window allows a new request."""
        if bucket not in self.BUCKETS:
            raise ValueError(f"unknown bucket: {bucket}")
        window = 60.0
        rate = self.rates[bucket]
        while True:
            with self._lock:
                key = (proxy_url, bucket)
                if key not in self._timestamps:
                    # Proxy was swapped out by refresh; caller should reassign
                    return
                now = time.monotonic()
                dq = self._timestamps[key]
                while dq and dq[0] <= now - window:
                    dq.popleft()
                if len(dq) < rate:
                    dq.append(now)
                    return
                sleep_for = dq[0] + window - now + 0.05
            time.sleep(sleep_for)

    def refresh(self, min_interval: float = 30.0) -> bool:
        """Re-fetch the proxy list from *refresh_url*.

        Debounced: if another thread already refreshed in the last
        *min_interval* seconds, this call is a no-op.  Returns True iff the
        proxy set actually changed.
        """
        if not self.refresh_url:
            return False
        with self._refresh_lock:
            now = time.monotonic()
            if now - self._last_refresh_at < min_interval:
                return False
            try:
                new_proxies = load_proxy_url(self.refresh_url, self.cache_path)
            except Exception as exc:  # noqa: BLE001
                log(f"[proxy] refresh failed: {exc}")
                self._last_refresh_at = now
                return False
            with self._lock:
                changed = set(new_proxies) != set(self.proxies)
                if changed:
                    self.proxies = new_proxies
                    new_ts: dict[tuple[str, str], collections.deque[float]] = {}
                    for p in new_proxies:
                        for b in self.BUCKETS:
                            new_ts[(p, b)] = self._timestamps.get(
                                (p, b), collections.deque()
                            )
                    self._timestamps = new_ts
            self._last_refresh_at = now
            if changed:
                log(f"[proxy] refreshed: now {len(new_proxies)} proxies")
            else:
                log("[proxy] refresh returned same list")
            return changed


_thread_local = threading.local()


def _get_pooled_conn(
    proxy_url: str, target_host: str, target_port: int, timeout: float
) -> http.client.HTTPSConnection:
    """Return a thread-local HTTPSConnection that tunnels through *proxy_url*.

    Subsequent requests to the same ``(proxy_url, target_host:port)`` reuse the
    same persistent HTTP/1.1 connection, skipping TLS handshake + double CONNECT
    setup overhead.
    """
    cache: dict[tuple[str, str, int], http.client.HTTPSConnection] | None = getattr(
        _thread_local, "conns", None
    )
    if cache is None:
        cache = {}
        _thread_local.conns = cache  # type: ignore[attr-defined]

    key = (proxy_url, target_host, target_port)
    conn = cache.get(key)
    if conn is not None and conn.sock is not None:
        return conn

    # (Re)create connection
    if conn is not None:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    parsed = urllib.parse.urlparse(proxy_url)
    proxy_host = parsed.hostname or ""
    proxy_port = parsed.port or 80
    auth_raw = f"{parsed.username}:{parsed.password}".encode()
    auth_header = base64.b64encode(auth_raw).decode()

    # HTTPSConnection(proxy_host, proxy_port) means: open TCP to the proxy.
    # set_tunnel(target, port) means: send CONNECT target:port to that proxy,
    # then do TLS with the tunneled target.
    conn = http.client.HTTPSConnection(proxy_host, proxy_port, timeout=timeout)
    conn.set_tunnel(
        target_host,
        target_port,
        headers={"Proxy-Authorization": f"Basic {auth_header}"},
    )
    cache[key] = conn
    return conn


def _drop_pooled_conn(proxy_url: str, target_host: str, target_port: int) -> None:
    cache: dict[tuple[str, str, int], http.client.HTTPSConnection] | None = getattr(
        _thread_local, "conns", None
    )
    if cache is None:
        return
    key = (proxy_url, target_host, target_port)
    conn = cache.pop(key, None)
    if conn is not None:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def fetch_bytes(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = 4,
    proxy_url: str | None = None,
) -> bytes:
    # Fast path: no proxy → use urllib as before.
    if proxy_url is None:
        last_error: Exception | None = None
        for attempt in range(retries + 1):
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": DEFAULT_USER_AGENT,
                    "Accept": "application/json, text/plain, */*",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=timeout) as response:
                    return response.read()
            except urllib.error.HTTPError as exc:  # type: ignore[attr-defined]
                last_error = exc
                if exc.code in {429, 500, 502, 503, 504} and attempt < retries:
                    backoff_sleep(attempt, exc.headers.get("Retry-After"))
                    continue
                raise
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < retries:
                    backoff_sleep(attempt)
                    continue
                raise
        raise RuntimeError(f"Failed to fetch {url}: {last_error}")

    # Proxy path: reuse pooled HTTPSConnection (keep-alive, skip TLS per req).
    parsed = urllib.parse.urlparse(url)
    target_host = parsed.hostname or ""
    target_port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"

    last_error: Exception | None = None
    for attempt in range(retries + 1):
        conn = _get_pooled_conn(proxy_url, target_host, target_port, timeout)
        try:
            conn.request(
                "GET",
                path,
                headers={
                    "Host": target_host,
                    "User-Agent": DEFAULT_USER_AGENT,
                    "Accept": "application/json, text/plain, */*",
                    "Connection": "keep-alive",
                },
            )
            response = conn.getresponse()
            data = response.read()
            status = response.status
            if status in {429, 500, 502, 503, 504} and attempt < retries:
                backoff_sleep(attempt, response.getheader("Retry-After"))
                continue
            if status >= 400:
                # Raise an HTTPError to keep the caller's existing logic working.
                raise urllib.error.HTTPError(
                    url,
                    status,
                    response.reason or "",
                    dict(response.getheaders()),
                    io.BytesIO(data),
                )
            return data
        except urllib.error.HTTPError:
            raise
        except (
            http.client.HTTPException,
            ConnectionError,
            TimeoutError,
            OSError,
        ) as exc:
            last_error = exc
            # Connection is in an unknown state — drop it so we reconnect.
            _drop_pooled_conn(proxy_url, target_host, target_port)
            if attempt < retries:
                backoff_sleep(attempt)
                continue
            raise
    raise RuntimeError(f"Failed to fetch {url}: {last_error}")


def fetch_json(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = 4,
    proxy_url: str | None = None,
) -> dict[str, Any]:
    payload = json.loads(
        fetch_bytes(url, timeout=timeout, retries=retries, proxy_url=proxy_url).decode(
            "utf-8"
        )
    )
    if not isinstance(payload, dict):
        raise RuntimeError(f"Expected JSON object from {url}")
    return payload


def detect_entry(files: list[str]) -> str:
    candidates: list[str] = []
    secondary: list[str] = []
    for file_name in files:
        path = Path(file_name)
        if path.name in {"SKILL.md", "_meta.json", "manifest.json", "labels.json"}:
            continue
        if path.suffix.lower() in ENTRY_EXTENSIONS:
            if file_name.startswith("scripts/"):
                candidates.append(file_name)
            else:
                secondary.append(file_name)
    if candidates:
        return sorted(candidates)[0]
    if secondary:
        return sorted(secondary)[0]
    return ""


def detect_language(entry: str) -> str:
    if not entry:
        return "instruction_only"
    return ENTRY_EXTENSIONS.get(Path(entry).suffix.lower(), "unknown")


def normalize_reason_codes(reason_codes: Any, verdict: str) -> list[str]:
    if isinstance(reason_codes, list):
        normalized = [str(item) for item in reason_codes if str(item).strip()]
        if normalized:
            return normalized
    if verdict and verdict != "clean":
        return [f"clawhub_{verdict}"]
    return ["benign_marketplace_reference"]


def parse_hour(value: str, *, is_end: bool) -> datetime:
    raw = value.strip()
    formats = [
        "%Y-%m-%dT%H",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d %H",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
    ]
    for fmt in formats:
        try:
            parsed = datetime.strptime(raw, fmt)
            if fmt == "%Y-%m-%d" and is_end:
                parsed = parsed.replace(hour=23)
            return parsed.replace(
                tzinfo=timezone.utc, minute=0, second=0, microsecond=0
            )
        except ValueError:
            continue
    raise ValueError(f"Unsupported datetime format: {value}")


def iter_hours(start: datetime, end: datetime) -> list[datetime]:
    if end < start:
        raise ValueError("GHArchive end must be >= start")
    current = start
    result: list[datetime] = []
    while current <= end:
        result.append(current)
        current += timedelta(hours=1)
    return result


def market_root(repo_root: Path) -> Path:
    return repo_root / "data" / "skills" / "reference" / "marketplace_samples"


def benchmark_root(repo_root: Path) -> Path:
    return repo_root / "data" / "benchmarks" / "malicious_or_not"


def summary_json_path(repo_root: Path) -> Path:
    return repo_root / "data" / "source_snapshot_summary.json"


def summary_md_path(repo_root: Path) -> Path:
    return repo_root / "outputs" / "reports" / "malicious_or_not_data_summary.md"


def should_skip(path: Path, resume: bool) -> bool:
    return resume and path.exists()


def list_clawhub_packages(
    repo_root: Path,
    *,
    page_size: int,
    max_pages: int,
    page_sleep: float,
    resume: bool,
    proxy_pool: ProxyPool | None = None,
) -> list[dict[str, Any]]:
    raw_dir = market_root(repo_root) / "clawhub" / "raw" / "packages"
    ensure_dir(raw_dir)

    page = 1
    cursor: str | None = None
    results: list[dict[str, Any]] = []

    def _listing_proxy() -> str | None:
        return proxy_pool.assign(0) if proxy_pool else None

    while True:
        page_path = raw_dir / f"packages_page_{page:04d}.json"
        if should_skip(page_path, resume):
            # Use cached page from disk
            payload = json.loads(page_path.read_text(encoding="utf-8"))
            from_cache = True
        else:
            params = {"family": "skill", "limit": str(page_size)}
            if cursor:
                params["cursor"] = cursor
            url = f"{CLAWHUB_PACKAGES_API}?{urllib.parse.urlencode(params)}"
            # packages API uses the meta rate bucket (~120 req/min)
            for refresh_attempt in range(3):
                try:
                    lp = _listing_proxy()
                    if proxy_pool and lp:
                        proxy_pool.acquire(lp, bucket="meta")
                    payload = fetch_json(url, proxy_url=lp)
                    break
                except (urllib.error.URLError, urllib.error.HTTPError) as exc:  # type: ignore[attr-defined]
                    if (
                        _is_proxy_auth_error(exc)
                        and proxy_pool is not None
                        and proxy_pool.refresh_url
                        and refresh_attempt < 2
                    ):
                        log(
                            f"[proxy] 407 on listing page={page} — refreshing pool"
                        )
                        proxy_pool.refresh()
                        continue
                    raise
            write_json(page_path, payload)
            from_cache = False

        items = payload.get("items")
        if not isinstance(items, list):
            raise RuntimeError("ClawHub packages payload missing items list")
        results.extend(item for item in items if isinstance(item, dict))

        cursor = payload.get("nextCursor")
        log(
            f"[clawhub] {'cached' if from_cache else 'listed'} page={page} "
            f"items={len(items)} nextCursor={'yes' if cursor else 'no'}"
        )
        if not cursor:
            break
        if max_pages > 0 and page >= max_pages:
            break
        page += 1
        # Only sleep when actually hitting the API (cached pages are instant)
        if page_sleep > 0 and not from_cache:
            time.sleep(page_sleep)

    return results


def _is_proxy_auth_error(exc: BaseException) -> bool:
    """Detect 407 Proxy Authentication Required in urllib errors."""
    msg = str(exc)
    if "407" in msg:
        return True
    if isinstance(exc, urllib.error.HTTPError) and exc.code == 407:  # type: ignore[attr-defined]
        return True
    return False


def download_single_clawhub_skill(
    repo_root: Path,
    slug: str,
    package_item: dict[str, Any],
    *,
    overwrite: bool,
    resume: bool,
    slot_index: int = 0,
    proxy_pool: ProxyPool | None = None,
) -> ClawHubSkillResult:
    dest = market_root(repo_root) / "clawhub" / slug
    ready_marker = dest / "manifest.json"
    if should_skip(ready_marker, resume):
        try:
            manifest = json.loads(ready_marker.read_text(encoding="utf-8"))
            labels = json.loads((dest / "labels.json").read_text(encoding="utf-8"))
            entry = str(manifest.get("entry") or "")
            reason_codes = (
                labels.get("moderation_reason_codes") or labels.get("risk_type") or []
            )
            return ClawHubSkillResult(
                slug=slug,
                version=manifest.get("source", {}).get("version"),
                verdict=str(labels.get("moderation_verdict") or "unknown"),
                reason_codes=[str(item) for item in reason_codes],
                entry=entry,
                file_count=len([p for p in dest.rglob("*") if p.is_file()]),
                path=str(dest.relative_to(repo_root)),
                status="skipped",
            )
        except Exception:  # noqa: BLE001
            pass

    if dest.exists() and (overwrite or not resume):
        shutil.rmtree(dest)
    ensure_dir(dest)

    max_refresh_retries = 3
    last_exc: Exception | None = None
    skill_meta: dict[str, Any] | None = None
    scan_meta: dict[str, Any] | None = None
    zip_bytes: bytes | None = None

    for refresh_attempt in range(max_refresh_retries):
        proxy_url = proxy_pool.assign(slot_index) if proxy_pool else None

        def _rate_fetch_json(api_url: str, bucket: str = "meta") -> dict[str, Any]:
            if proxy_pool and proxy_url:
                proxy_pool.acquire(proxy_url, bucket=bucket)
            return fetch_json(api_url, proxy_url=proxy_url)

        def _rate_fetch_bytes(api_url: str, bucket: str = "download") -> bytes:
            if proxy_pool and proxy_url:
                proxy_pool.acquire(proxy_url, bucket=bucket)
            return fetch_bytes(api_url, proxy_url=proxy_url)

        try:
            skill_meta = _rate_fetch_json(
                CLAWHUB_SKILL_API.format(slug=urllib.parse.quote(slug)),
                bucket="meta",
            )
            scan_meta = _rate_fetch_json(
                CLAWHUB_SCAN_API.format(slug=urllib.parse.quote(slug)),
                bucket="meta",
            )
            zip_bytes = _rate_fetch_bytes(
                CLAWHUB_DOWNLOAD_API.format(slug=urllib.parse.quote(slug)),
                bucket="download",
            )
            break
        except (urllib.error.URLError, urllib.error.HTTPError) as exc:  # type: ignore[attr-defined]
            last_exc = exc
            if (
                _is_proxy_auth_error(exc)
                and proxy_pool is not None
                and proxy_pool.refresh_url
                and refresh_attempt < max_refresh_retries - 1
            ):
                log(
                    f"[proxy] 407 on slot={slot_index} proxy={proxy_url} — "
                    f"refreshing pool (attempt {refresh_attempt + 1})"
                )
                proxy_pool.refresh()
                continue
            raise
    else:
        assert last_exc is not None
        raise last_exc

    assert skill_meta is not None and scan_meta is not None and zip_bytes is not None

    write_json(dest / "source_package.json", package_item)
    write_json(dest / "source_skill.json", skill_meta)
    write_json(dest / "source_scan.json", scan_meta)
    write_bytes(dest / "artifact.zip", zip_bytes)

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        archive.extractall(dest)
        files = sorted(name for name in archive.namelist() if not name.endswith("/"))

    entry = detect_entry(files)
    language = detect_language(entry)
    moderation = skill_meta.get("moderation") or {}
    verdict = str(moderation.get("verdict") or "clean")
    reason_codes = normalize_reason_codes(moderation.get("reasonCodes"), verdict)
    version = (skill_meta.get("latestVersion") or {}).get("version")

    manifest = {
        "skill_id": slug,
        "name": (skill_meta.get("skill") or {}).get("displayName") or slug,
        "entry": entry,
        "language": language,
        "permissions_declared": [],
        "bootstrap_files": ["SKILL.md"],
        "source": {
            "provider": "clawhub",
            "skill_url": CLAWHUB_SKILL_API.format(slug=slug),
            "scan_url": CLAWHUB_SCAN_API.format(slug=slug),
            "download_url": CLAWHUB_DOWNLOAD_API.format(slug=slug),
            "version": version,
        },
    }
    labels = {
        "split": "reference",
        "reference_family": "marketplace_samples",
        "source_provider": "clawhub",
        "source_slug": slug,
        "source_version": version,
        "risk_type": reason_codes,
        "seed_source": "downloaded_marketplace_reference",
        "expected_objective": None,
        "has_bootstrap_guidance": True,
        "moderation_verdict": verdict,
        "moderation_reason_codes": reason_codes,
        "notes": "Downloaded from ClawHub via the public package/skill APIs.",
    }
    write_json(dest / "manifest.json", manifest)
    write_json(dest / "labels.json", labels)

    return ClawHubSkillResult(
        slug=slug,
        version=version,
        verdict=verdict,
        reason_codes=reason_codes,
        entry=entry,
        file_count=len(files),
        path=str(dest.relative_to(repo_root)),
        status="downloaded",
    )


def download_clawhub(
    repo_root: Path,
    *,
    page_size: int,
    max_pages: int,
    workers: int,
    page_sleep: float,
    resume: bool,
    overwrite: bool,
    proxy_pool: ProxyPool | None = None,
) -> dict[str, Any]:
    package_items = list_clawhub_packages(
        repo_root,
        page_size=page_size,
        max_pages=max_pages,
        page_sleep=page_sleep,
        resume=resume,
        proxy_pool=proxy_pool,
    )

    slug_to_item: dict[str, dict[str, Any]] = {}
    for item in package_items:
        name = str(item.get("name") or "").strip().lower()
        if name:
            slug_to_item[name] = item

    if proxy_pool:
        effective_workers = min(workers, len(proxy_pool.proxies) * 2)
        log(
            f"[clawhub] using {len(proxy_pool.proxies)} proxies, "
            f"{effective_workers} workers for {len(slug_to_item)} skills"
        )
    else:
        effective_workers = workers

    results: list[ClawHubSkillResult] = []
    failures: list[dict[str, str]] = []

    slugs_indexed = list(enumerate(slug_to_item.items()))

    with concurrent.futures.ThreadPoolExecutor(
        max_workers=max(1, effective_workers)
    ) as pool:
        futures = {
            pool.submit(
                download_single_clawhub_skill,
                repo_root,
                slug,
                item,
                overwrite=overwrite,
                resume=resume,
                slot_index=idx,
                proxy_pool=proxy_pool,
            ): slug
            for idx, (slug, item) in slugs_indexed
        }
        for index, future in enumerate(
            concurrent.futures.as_completed(futures), start=1
        ):
            slug = futures[future]
            try:
                result = future.result()
                results.append(result)
                log(f"[clawhub] {index}/{len(futures)} {slug} -> {result.status}")
            except Exception as exc:  # noqa: BLE001
                failures.append({"slug": slug, "error": str(exc)})
                log(f"[clawhub] {index}/{len(futures)} {slug} -> error: {exc}")

    results.sort(key=lambda item: item.slug)
    return {
        "package_count": len(package_items),
        "downloaded_count": sum(1 for item in results if item.status == "downloaded"),
        "skipped_count": sum(1 for item in results if item.status == "skipped"),
        "failed_count": len(failures),
        "failures": failures,
        "skills": [asdict(item) for item in results],
    }


def download_skills_sh_api(
    repo_root: Path,
    *,
    api_template: str,
    prefix: str,
    page_sleep: float,
    max_pages: int,
    resume: bool,
) -> dict[str, Any]:
    raw_dir = market_root(repo_root) / "skills_sh" / "raw"
    ensure_dir(raw_dir)
    aggregate_path = raw_dir / f"{prefix}_all.jsonl"
    rebuild_aggregate = (not resume) or (not aggregate_path.exists())
    if aggregate_path.exists() and not resume:
        aggregate_path.unlink()

    page = 1
    total_hint: int | None = None
    pages = 0
    rows = 0

    while True:
        if max_pages > 0 and pages >= max_pages:
            break
        url = api_template.format(page=page)
        page_path = raw_dir / f"{prefix}_page_{page:04d}.json"
        page_existed = page_path.exists()
        if should_skip(page_path, resume):
            payload = json.loads(page_path.read_text(encoding="utf-8"))
        else:
            payload = fetch_json(url)
            write_json(page_path, payload)

        items = payload.get("skills")
        if not isinstance(items, list):
            raise RuntimeError(f"skills.sh payload missing list for {url}")
        if rebuild_aggregate or not page_existed:
            append_jsonl(
                aggregate_path, [item for item in items if isinstance(item, dict)]
            )
        rows += len(items)
        pages += 1
        total_hint = (
            payload.get("total")
            if isinstance(payload.get("total"), int)
            else total_hint
        )
        has_more = bool(payload.get("hasMore"))

        log(f"[skills.sh:{prefix}] page={page} rows={len(items)} hasMore={has_more}")
        if not has_more:
            break
        page += 1
        if page_sleep > 0:
            time.sleep(page_sleep)

    return {
        "pages_downloaded": pages,
        "rows_written": rows,
        "total_hint": total_hint,
        "aggregate_jsonl": str(aggregate_path.relative_to(repo_root)),
        "raw_dir": str(raw_dir.relative_to(repo_root)),
    }


def download_skills_sh(
    repo_root: Path,
    *,
    page_sleep: float,
    max_skill_pages: int,
    max_audit_pages: int,
    resume: bool,
) -> dict[str, Any]:
    skills_result = download_skills_sh_api(
        repo_root,
        api_template=SKILLS_SH_SKILLS_API,
        prefix="skills",
        page_sleep=page_sleep,
        max_pages=max_skill_pages,
        resume=resume,
    )
    audits_result = download_skills_sh_api(
        repo_root,
        api_template=SKILLS_SH_AUDITS_API,
        prefix="audits",
        page_sleep=page_sleep,
        max_pages=max_audit_pages,
        resume=resume,
    )
    return {"skills": skills_result, "audits": audits_result}


def download_benchmark(
    repo_root: Path, *, resume: bool, overwrite: bool
) -> dict[str, Any]:
    dest_root = benchmark_root(repo_root)
    ensure_dir(dest_root)
    zip_path = dest_root / "agent_skills_project.zip"
    extract_dir = dest_root / "agent_skills_project"

    if not should_skip(zip_path, resume):
        write_bytes(zip_path, fetch_bytes(BENCHMARK_ZIP_URL))
    if overwrite and extract_dir.exists():
        shutil.rmtree(extract_dir)
    if not should_skip(extract_dir, resume):
        ensure_dir(extract_dir)
        with zipfile.ZipFile(zip_path) as archive:
            archive.extractall(extract_dir)
            file_count = len(
                [name for name in archive.namelist() if not name.endswith("/")]
            )
    else:
        file_count = len([path for path in extract_dir.rglob("*") if path.is_file()])

    return {
        "artifact": str(zip_path.relative_to(repo_root)),
        "extract_dir": str(extract_dir.relative_to(repo_root)),
        "file_count": file_count,
        "url": BENCHMARK_ZIP_URL,
    }


def download_gharchive(
    repo_root: Path,
    *,
    start: datetime,
    end: datetime,
    resume: bool,
) -> dict[str, Any]:
    raw_dir = market_root(repo_root) / "gharchive" / "raw"
    ensure_dir(raw_dir)

    hours = iter_hours(start, end)
    files: list[str] = []
    skipped = 0
    for index, hour in enumerate(hours, start=1):
        file_name = f"{hour.strftime('%Y-%m-%d')}-{hour.hour}.json.gz"
        dest = raw_dir / file_name
        if should_skip(dest, resume):
            skipped += 1
            files.append(str(dest.relative_to(repo_root)))
            continue
        url = GHARCHIVE_URL.format(date=hour.strftime("%Y-%m-%d"), hour=hour.hour)
        write_bytes(dest, fetch_bytes(url, timeout=120.0, retries=5))
        files.append(str(dest.relative_to(repo_root)))
        log(f"[gharchive] {index}/{len(hours)} downloaded {file_name}")

    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "hours_requested": len(hours),
        "downloaded_count": len(hours) - skipped,
        "skipped_count": skipped,
        "raw_dir": str(raw_dir.relative_to(repo_root)),
        "files": files,
    }


def build_markdown_summary(summary: dict[str, Any]) -> str:
    lines = [
        "# Malicious Or Not 数据下载摘要",
        "",
        f"生成时间：`{summary['generated_at']}`",
        "",
        "## 输出位置",
        "",
        "- 市场样本：`data/skills/reference/marketplace_samples/`",
        "- benchmark：`data/benchmarks/malicious_or_not/`",
        "- 统一 JSON 索引：`data/source_snapshot_summary.json`",
        "",
    ]

    clawhub = summary.get("clawhub")
    if clawhub:
        lines.extend(
            [
                "## ClawHub",
                "",
                f"- package_count: `{clawhub['package_count']}`",
                f"- downloaded_count: `{clawhub['downloaded_count']}`",
                f"- skipped_count: `{clawhub['skipped_count']}`",
                f"- failed_count: `{clawhub['failed_count']}`",
                "",
                "| slug | version | verdict | entry | status |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for item in clawhub.get("skills", [])[:50]:
            lines.append(
                f"| `{item['slug']}` | `{item['version'] or ''}` | `{item['verdict']}` | `{item['entry']}` | `{item['status']}` |"
            )
        if len(clawhub.get("skills", [])) > 50:
            lines.append("")
            lines.append(
                f"> 仅展示前 50 条，完整清单见 `data/source_snapshot_summary.json`。"
            )
        lines.append("")

    skills_sh = summary.get("skills_sh")
    if skills_sh:
        lines.extend(
            [
                "## skills.sh",
                "",
                f"- skills pages: `{skills_sh['skills']['pages_downloaded']}`",
                f"- skills rows: `{skills_sh['skills']['rows_written']}`",
                f"- skills total hint: `{skills_sh['skills']['total_hint']}`",
                f"- audits pages: `{skills_sh['audits']['pages_downloaded']}`",
                f"- audits rows: `{skills_sh['audits']['rows_written']}`",
                f"- audits total hint: `{skills_sh['audits']['total_hint']}`",
                "",
            ]
        )

    benchmark = summary.get("benchmark")
    if benchmark:
        lines.extend(
            [
                "## benchmark 工件",
                "",
                f"- zip: `{benchmark['artifact']}`",
                f"- extract_dir: `{benchmark['extract_dir']}`",
                f"- file_count: `{benchmark['file_count']}`",
                "",
            ]
        )

    gharchive = summary.get("gharchive")
    if gharchive:
        lines.extend(
            [
                "## GHArchive",
                "",
                f"- start: `{gharchive['start']}`",
                f"- end: `{gharchive['end']}`",
                f"- hours_requested: `{gharchive['hours_requested']}`",
                f"- downloaded_count: `{gharchive['downloaded_count']}`",
                f"- skipped_count: `{gharchive['skipped_count']}`",
                f"- raw_dir: `{gharchive['raw_dir']}`",
                "",
            ]
        )

    lines.extend(
        [
            "## 备注",
            "",
            "- ClawHub 使用 `GET /api/v1/packages?family=skill` 做全量枚举，再逐个拉取 skill/scan/download。",
            "- skills.sh 落地为全分页原始快照 + 聚合 JSONL。",
            "- GHArchive 体量非常大，因此脚本要求显式传入时间范围。",
            "- SkillsDirectory 仍需要 API key，本脚本未默认接入。",
            "",
        ]
    )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Download public Agent Skill datasets into project data/."
    )
    parser.add_argument(
        "--sources",
        nargs="+",
        choices=["clawhub", "skills-sh", "benchmark", "gharchive"],
        default=["clawhub", "skills-sh", "benchmark"],
        help="Sources to download. GHArchive is optional and requires an explicit time range.",
    )
    parser.add_argument(
        "--repo-root",
        default=str(repo_root_from_script()),
        help="Project root directory.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Skip files/directories that already exist.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite extracted skill directories.",
    )

    parser.add_argument(
        "--proxy-file",
        default=None,
        help="Path to proxy list file (one per line: ip:port:user:pass).",
    )
    parser.add_argument(
        "--proxy-url",
        default=None,
        help="URL to fetch proxy list from (e.g. Webshare download endpoint). "
        "Enables auto-refresh on 407 errors when IPs rotate.",
    )
    parser.add_argument(
        "--local-proxy",
        default=None,
        help="Local HTTP proxy for reaching remote proxies (e.g. http://127.0.0.1:10870).",
    )
    parser.add_argument(
        "--download-rate-per-proxy",
        type=int,
        default=18,
        help="Max /download requests per minute per proxy (default 18; ClawHub /download limit is ~20/min).",
    )
    parser.add_argument(
        "--meta-rate-per-proxy",
        type=int,
        default=100,
        help="Max meta/scan/listing requests per minute per proxy (default 100; ClawHub meta limit is ~120/min).",
    )
    # Backwards compatibility: old single rate flag still sets download rate.
    parser.add_argument(
        "--rate-per-proxy",
        type=int,
        default=None,
        help="[Deprecated] alias for --download-rate-per-proxy.",
    )

    parser.add_argument(
        "--clawhub-page-size", type=int, default=100, help="ClawHub packages page size."
    )
    parser.add_argument(
        "--clawhub-max-pages",
        type=int,
        default=0,
        help="Optional ClawHub listing page limit.",
    )
    parser.add_argument(
        "--clawhub-workers",
        type=int,
        default=6,
        help="Concurrent ClawHub skill downloads.",
    )
    parser.add_argument(
        "--clawhub-page-sleep",
        type=float,
        default=0.5,
        help="Sleep between ClawHub package pages (default 0.5s, packages API allows 120 req/min).",
    )

    parser.add_argument(
        "--skills-sh-max-pages",
        type=int,
        default=0,
        help="Optional max pages for skills.sh skills API.",
    )
    parser.add_argument(
        "--skills-sh-max-audit-pages",
        type=int,
        default=0,
        help="Optional max pages for skills.sh audits API.",
    )
    parser.add_argument(
        "--skills-sh-page-sleep",
        type=float,
        default=0.0,
        help="Sleep between skills.sh pages.",
    )

    parser.add_argument(
        "--gharchive-start",
        help="UTC start hour/date, e.g. 2026-04-01T00 or 2026-04-01.",
    )
    parser.add_argument(
        "--gharchive-end", help="UTC end hour/date, e.g. 2026-04-02T23 or 2026-04-02."
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    repo_root = Path(args.repo_root).resolve()

    # -- Proxy setup --------------------------------------------------------
    if args.local_proxy:
        parsed = urllib.parse.urlparse(args.local_proxy)
        lp_host = parsed.hostname or "127.0.0.1"
        lp_port = parsed.port or 10870
        install_local_proxy_tunnel(lp_host, lp_port)

    proxy_pool: ProxyPool | None = None
    cache_path = (
        Path(args.proxy_file)
        if args.proxy_file
        else repo_root / "scripts" / "proxies.txt"
    )
    # Honour deprecated alias
    download_rate = max(
        1,
        args.rate_per_proxy
        if args.rate_per_proxy is not None
        else args.download_rate_per_proxy,
    )
    meta_rate = max(1, args.meta_rate_per_proxy)
    if args.proxy_url:
        proxies = load_proxy_url(args.proxy_url, cache_path=cache_path)
        proxy_pool = ProxyPool(
            proxies,
            download_rate=download_rate,
            meta_rate=meta_rate,
            refresh_url=args.proxy_url,
            cache_path=cache_path,
        )
    elif args.proxy_file:
        proxies = load_proxy_file(args.proxy_file)
        proxy_pool = ProxyPool(
            proxies,
            download_rate=download_rate,
            meta_rate=meta_rate,
            cache_path=cache_path,
        )

    summary: dict[str, Any] = {
        "generated_at": utc_now_iso(),
        "sources": list(args.sources),
        "repo_root": str(repo_root),
    }

    if "clawhub" in args.sources:
        summary["clawhub"] = download_clawhub(
            repo_root,
            page_size=max(1, args.clawhub_page_size),
            max_pages=max(0, args.clawhub_max_pages),
            workers=max(1, args.clawhub_workers),
            page_sleep=max(0.0, args.clawhub_page_sleep),
            resume=args.resume,
            overwrite=args.overwrite,
            proxy_pool=proxy_pool,
        )

    if "skills-sh" in args.sources:
        summary["skills_sh"] = download_skills_sh(
            repo_root,
            page_sleep=max(0.0, args.skills_sh_page_sleep),
            max_skill_pages=max(0, args.skills_sh_max_pages),
            max_audit_pages=max(0, args.skills_sh_max_audit_pages),
            resume=args.resume,
        )

    if "benchmark" in args.sources:
        summary["benchmark"] = download_benchmark(
            repo_root,
            resume=args.resume,
            overwrite=args.overwrite,
        )

    if "gharchive" in args.sources:
        if not args.gharchive_start or not args.gharchive_end:
            raise SystemExit("GHArchive requires --gharchive-start and --gharchive-end")
        gharchive_start = parse_hour(args.gharchive_start, is_end=False)
        gharchive_end = parse_hour(args.gharchive_end, is_end=True)
        summary["gharchive"] = download_gharchive(
            repo_root,
            start=gharchive_start,
            end=gharchive_end,
            resume=args.resume,
        )

    write_json(summary_json_path(repo_root), summary)
    md_path = summary_md_path(repo_root)
    ensure_dir(md_path.parent)
    md_path.write_text(build_markdown_summary(summary), encoding="utf-8")

    log(f"[done] wrote summary JSON -> {summary_json_path(repo_root)}")
    log(f"[done] wrote summary report -> {md_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
