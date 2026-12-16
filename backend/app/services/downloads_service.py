"""App downloads (docs/DESCARGAS.md): the latest installer of each platform, served at /descargas.

* One file per platform in ``downloads_dir``, always named by the server (``android.apk``,
  ``windows.exe`` or ``windows.msi``, ``linux.deb``); next to it ``<platform>.json`` with the
  version, the original name (display only), size, sha256, source and when it arrived.
  Names from GitHub or from the uploader are never used as paths.
* Files come from the client repo's latest GitHub release ("Traer la última versión") or from an
  admin upload. Both write to a temporary file in the same directory, check size, free space and
  (GitHub) the asset's sha256 digest, then replace the old file atomically.
* Files and metadata are local to this node (HA: each node keeps its own).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Callable, Iterable, Iterator

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

# Platform → accepted extensions (the first one is the usual one).
PLATFORMS: dict[str, tuple[str, ...]] = {
    "android": (".apk",),
    "windows": (".exe", ".msi"),
    "linux": (".deb",),
}
MEDIA_TYPES = {
    ".apk": "application/vnd.android.package-archive",
    ".exe": "application/vnd.microsoft.portable-executable",
    ".msi": "application/x-msi",
    ".deb": "application/vnd.debian.binary-package",
}
# First bytes of each kind of file: an upload named .apk must at least look like one.
MAGIC = {
    ".apk": (b"PK\x03\x04",),
    ".exe": (b"MZ",),
    ".msi": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
    ".deb": (b"!<arch>\n",),
}

GITHUB_API = "https://api.github.com"
USER_AGENT = "NetLoom-server"
CHUNK = 1024 * 1024
TIMEOUT = httpx.Timeout(30.0, read=60.0)
DOWNLOAD_DEADLINE = 30 * 60  # seconds for one asset, whatever the server's speed
_VERSION_RE = re.compile(r"^[A-Za-z0-9._+-]{1,64}$")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class DownloadError(Exception):
    """``code`` is what the API returns as ``detail`` and the panel translates."""

    STATUS = {
        "unknown_platform": 404, "not_found": 404, "bad_extension": 422, "bad_file": 422, "bad_version": 422,
        "too_large": 413, "insufficient_storage": 507, "digest_mismatch": 502, "download_failed": 502,
        "timeout": 504, "fetch_running": 409, "length_required": 411, "multipart_required": 422,
        "file_required": 422, "bad_upload": 400,
    }

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code

    @property
    def status(self) -> int:
        return self.STATUS.get(self.code, 400)


# ── Files and metadata ───────────────────────────────────────────────────────

def downloads_dir() -> Path:
    if settings.downloads_dir:
        return Path(settings.downloads_dir)
    return Path(settings.db_path).parent / "downloads"


def _ensure_dir() -> Path:
    d = downloads_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def check_platform(platform: str) -> str:
    if platform not in PLATFORMS:
        raise DownloadError("unknown_platform")
    return platform


def _meta_path(platform: str) -> Path:
    return downloads_dir() / f"{check_platform(platform)}.json"


def file_path(platform: str, ext: str) -> Path:
    if ext not in PLATFORMS[check_platform(platform)]:
        raise DownloadError("bad_extension")
    return downloads_dir() / f"{platform}{ext}"


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _clean_text(value: str | None, limit: int = 200) -> str | None:
    if not value:
        return None
    value = "".join(c for c in value if c.isprintable()).strip()
    return value[:limit] or None


def clean_version(value: str | None) -> str | None:
    """A version for display and for the download's name: ``v2.1.3`` → ``2.1.3``; odd characters dropped."""
    if not value:
        return None
    value = value.strip()
    if value[:1] in ("v", "V") and value[1:2].isdigit():
        value = value[1:]
    value = re.sub(r"[^A-Za-z0-9._+-]", "", value)[:64].strip(".")
    return value or None


def read_meta(platform: str) -> dict | None:
    """The stored metadata, or None when there is no (valid) file for the platform."""
    try:
        meta = json.loads(_meta_path(platform).read_text())
    except (OSError, ValueError):
        return None
    ext = meta.get("ext") if isinstance(meta, dict) else None
    if ext not in PLATFORMS[platform]:
        return None
    if not file_path(platform, ext).is_file():
        return None
    return meta


def _write_meta(platform: str, meta: dict) -> None:
    path = _meta_path(platform)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=".tmp-", suffix=".json", delete=False) as tmp:
        json.dump(meta, tmp)
    os.replace(tmp.name, path)


def download_name(platform: str, meta: dict) -> str:
    """What the browser saves it as: ``NETLoom-2.1.3-android.apk``. Only safe characters."""
    version = clean_version(meta.get("version"))
    stem = f"NETLoom-{version}-{platform}" if version else f"NETLoom-{platform}"
    return f"{stem}{meta['ext']}"


def item(platform: str) -> dict:
    meta = read_meta(platform)
    if not meta:
        return {"platform": platform, "available": False}
    return {
        "platform": platform,
        "available": True,
        "version": meta.get("version"),
        "filename": download_name(platform, meta),
        "original_name": meta.get("original_name"),
        "size": meta.get("size"),
        "sha256": meta.get("sha256"),
        "source": meta.get("source"),
        "fetched_at": meta.get("fetched_at"),
        "url": f"/api/downloads/{platform}",
    }


def list_items() -> list[dict]:
    return [item(p) for p in PLATFORMS]


def any_available() -> bool:
    return any(read_meta(p) for p in PLATFORMS)


def served_file(platform: str) -> tuple[Path, str, str]:
    """(path, media type, download name) of a platform's file; DownloadError not_found if none."""
    meta = read_meta(check_platform(platform))
    if not meta:
        raise DownloadError("not_found")
    return file_path(platform, meta["ext"]), MEDIA_TYPES[meta["ext"]], download_name(platform, meta)


def delete(platform: str) -> bool:
    """Remove a platform's file and metadata. False when there was nothing."""
    check_platform(platform)
    with _install_lock:
        existed = read_meta(platform) is not None
        for ext in PLATFORMS[platform]:
            file_path(platform, ext).unlink(missing_ok=True)
        _meta_path(platform).unlink(missing_ok=True)
    return existed


def disk_free() -> int | None:
    try:
        return shutil.disk_usage(_ensure_dir()).free
    except OSError:
        return None


def check_space(size: int) -> None:
    """Too large for the cap, or not enough room for it plus the configured margin."""
    if size > settings.downloads_max_bytes:
        raise DownloadError("too_large")
    free = shutil.disk_usage(_ensure_dir()).free
    if free < size + settings.downloads_min_free_bytes:
        raise DownloadError("insufficient_storage", f"{free} bytes free, {size} needed plus the margin")


# ── Writing a file ───────────────────────────────────────────────────────────

_install_lock = threading.Lock()


@dataclass
class _Written:
    path: str
    size: int
    sha256: str


class _TempWriter:
    """A temporary file in the downloads dir, written chunk by chunk: size cap and deadline on every write."""

    def __init__(self, deadline: float | None = None):
        self.tmp = tempfile.NamedTemporaryFile(dir=_ensure_dir(), prefix=".tmp-", delete=False)
        self.size = 0
        self.digest = hashlib.sha256()
        self.deadline = deadline

    def write(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if self.size > settings.downloads_max_bytes:
            raise DownloadError("too_large")
        if self.deadline is not None and time.monotonic() > self.deadline:
            raise DownloadError("timeout")
        self.digest.update(chunk)
        try:
            self.tmp.write(chunk)
        except OSError as e:
            if getattr(e, "errno", None) == 28:  # ENOSPC
                raise DownloadError("insufficient_storage") from e
            raise

    def finish(self) -> _Written:
        self.tmp.close()
        return _Written(self.tmp.name, self.size, self.digest.hexdigest())

    def abort(self) -> None:
        try:
            self.tmp.close()
        finally:
            Path(self.tmp.name).unlink(missing_ok=True)


def _write_temp(chunks: Iterable[bytes], deadline: float | None = None) -> _Written:
    """Stream chunks to a temporary file in the downloads dir, enforcing the size cap and deadline."""
    writer = _TempWriter(deadline)
    try:
        for chunk in chunks:
            writer.write(chunk)
        return writer.finish()
    except BaseException:
        writer.abort()
        close = getattr(chunks, "close", None)
        if close:
            close()  # a download generator: closes the HTTP response now
        raise


def _install(platform: str, ext: str, written: _Written, *, version: str | None, original_name: str | None,
             source: str) -> dict:
    """Check the file looks like its kind and move it into place (atomic); then the metadata."""
    try:
        with open(written.path, "rb") as f:
            head = f.read(16)
        if written.size == 0 or not any(head.startswith(m) for m in MAGIC[ext]):
            raise DownloadError("bad_file")
        with _install_lock:
            os.replace(written.path, file_path(platform, ext))
            for other in PLATFORMS[platform]:
                if other != ext:
                    file_path(platform, other).unlink(missing_ok=True)
            _write_meta(platform, {
                "platform": platform, "ext": ext, "version": clean_version(version),
                "original_name": _clean_text(original_name), "size": written.size, "sha256": written.sha256,
                "source": source, "fetched_at": _now(),
            })
    finally:
        if os.path.exists(written.path):
            os.unlink(written.path)
    return item(platform)


def upload_ext(platform: str, filename: str | None) -> str:
    """The extension of an uploaded file, if the platform takes it (only the name's suffix is used)."""
    check_platform(platform)
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    for ext in PLATFORMS[platform]:
        if name.endswith(ext):
            return ext
    raise DownloadError("bad_extension")


def _clean_upload_version(version: str | None) -> str | None:
    if version is None or not version.strip():
        return None
    if not _VERSION_RE.match(version.strip()):
        raise DownloadError("bad_version")
    return version.strip()


def save_upload(platform: str, filename: str | None, stream: IO[bytes], version: str | None,
                size_hint: int | None = None) -> dict:
    """An upload from a file object (scripts, tests). The API streams with UploadReceiver instead."""
    ext = upload_ext(platform, filename)
    version = _clean_upload_version(version)
    check_space(size_hint or 0)
    written = _write_temp(iter(lambda: stream.read(CHUNK), b""))
    return _install(platform, ext, written, version=version, original_name=filename, source="upload")


class UploadReceiver:
    """Callbacks for python-multipart's streaming parser: the ``file`` part goes straight to a
    temporary file in the downloads dir (cap checked on every chunk), ``version`` is kept in memory
    (64 bytes at most), anything else is ignored. Nothing is spooled elsewhere."""

    MAX_VERSION = 64

    def __init__(self, platform: str):
        self.platform = check_platform(platform)
        self.ext: str | None = None
        self.filename: str | None = None
        self.version: bytearray | None = None
        self.writer: _TempWriter | None = None
        self._kind: str | None = None
        self._headers: dict[bytes, bytes] = {}
        self._field = bytearray()
        self._value = bytearray()

    def callbacks(self) -> dict:
        return {
            "on_part_begin": self._part_begin, "on_header_field": self._header_field,
            "on_header_value": self._header_value, "on_header_end": self._header_end,
            "on_headers_finished": self._headers_finished, "on_part_data": self._part_data,
            "on_part_end": self._part_end,
        }

    def _part_begin(self) -> None:
        self._headers, self._kind = {}, None
        self._field, self._value = bytearray(), bytearray()

    def _header_field(self, data: bytes, start: int, end: int) -> None:
        self._field += data[start:end]

    def _header_value(self, data: bytes, start: int, end: int) -> None:
        self._value += data[start:end]

    def _header_end(self) -> None:
        self._headers[bytes(self._field).lower()] = bytes(self._value)
        self._field, self._value = bytearray(), bytearray()

    def _headers_finished(self) -> None:
        from python_multipart.multipart import parse_options_header

        _, params = parse_options_header(self._headers.get(b"content-disposition", b""))
        name = params.get(b"name")
        if name == b"file" and b"filename" in params:
            if self.writer is not None:
                raise DownloadError("bad_upload")  # one file per request
            self.filename = params[b"filename"].decode("utf-8", "replace")
            self.ext = upload_ext(self.platform, self.filename)
            self.writer = _TempWriter()
            self._kind = "file"
        elif name == b"version":
            self.version = bytearray()
            self._kind = "version"

    def _part_data(self, data: bytes, start: int, end: int) -> None:
        if self._kind == "file":
            self.writer.write(data[start:end])
        elif self._kind == "version":
            self.version += data[start:end]
            if len(self.version) > self.MAX_VERSION:
                raise DownloadError("bad_version")

    def _part_end(self) -> None:
        self._kind = None

    def finish(self) -> dict:
        if self.writer is None:
            raise DownloadError("file_required")
        version = _clean_upload_version(self.version.decode("utf-8", "replace") if self.version is not None else None)
        written = self.writer.finish()
        self.writer = None
        return _install(self.platform, self.ext, written, version=version, original_name=self.filename,
                        source="upload")

    def abort(self) -> None:
        if self.writer is not None:
            self.writer.abort()
            self.writer = None


# ── GitHub ───────────────────────────────────────────────────────────────────

def _github_host(host: str) -> bool:
    return host in ("api.github.com", "github.com") or host.endswith(".githubusercontent.com")


def _only_github(request: httpx.Request) -> None:
    """Every request, redirects included, goes to GitHub (API, github.com or its asset hosts)."""
    if request.url.scheme != "https" or not _github_host(request.url.host):
        raise DownloadError("download_failed", f"refused host {request.url.host}")


def _http_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    """Redirects are followed (assets live on another host); httpx drops the token when the host changes."""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    return httpx.Client(timeout=TIMEOUT, follow_redirects=True, headers=headers, transport=transport,
                        event_hooks={"request": [_only_github]})


def pick_release(releases: list[dict], include_prereleases: bool) -> dict | None:
    """The newest published release (never a draft; a pre-release only if asked)."""
    ok = [r for r in releases if isinstance(r, dict) and not r.get("draft")
          and (include_prereleases or not r.get("prerelease"))]
    if not ok:
        return None
    return max(ok, key=lambda r: r.get("published_at") or r.get("created_at") or "")


def platform_of_asset(name: str) -> str | None:
    n = name.lower()
    if n.endswith(".apk"):
        return "android"
    if n.endswith("-setup.exe") or n.endswith(".msi"):
        return "windows"
    if n.endswith(".deb"):
        return "linux"
    return None


def _preference(platform: str, name: str) -> int:
    """Lower is better when a release has several files for one platform."""
    n = name.lower()
    if platform == "linux":
        return 0 if ("amd64" in n or "x86_64" in n) else 1
    if platform == "windows":
        return 0 if n.endswith("-setup.exe") else 1
    if platform == "android":
        return 0 if "universal" in n else 1
    return 1


def map_assets(assets: list[dict]) -> dict[str, dict]:
    """Platform → the release asset to install."""
    out: dict[str, dict] = {}
    for a in assets or []:
        name = a.get("name") if isinstance(a, dict) else None
        if not isinstance(name, str):
            continue
        p = platform_of_asset(name)
        if p is None:
            continue
        if p not in out or _preference(p, name) < _preference(p, out[p]["name"]):
            out[p] = a
    return out


def _sha256_of_digest(asset: dict) -> str | None:
    d = asset.get("digest")
    if isinstance(d, str) and d.lower().startswith("sha256:"):
        return d.split(":", 1)[1].strip().lower()
    return None


def _github_error(resp: httpx.Response) -> DownloadError:
    if resp.status_code in (403, 429) and (resp.headers.get("x-ratelimit-remaining") == "0"
                                           or "rate limit" in resp.text.lower()):
        return DownloadError("github_rate_limited")
    if resp.status_code == 401:
        return DownloadError("github_auth")
    if resp.status_code == 404:
        return DownloadError("github_repo_not_found")
    return DownloadError("github_error", f"GitHub HTTP {resp.status_code}")


def _releases(client: httpx.Client, repo: str) -> list[dict]:
    try:
        resp = client.get(f"{GITHUB_API}/repos/{repo}/releases", params={"per_page": 30})
    except httpx.HTTPError as e:
        raise DownloadError("github_unreachable", str(e)) from e
    if resp.status_code != 200:
        raise _github_error(resp)
    try:
        data = resp.json()
    except ValueError as e:
        raise DownloadError("github_error", "invalid JSON") from e
    if not isinstance(data, list):
        raise DownloadError("github_error", "unexpected answer")
    return data


def _stream_asset(client: httpx.Client, asset: dict) -> Iterator[bytes]:
    url = asset.get("url") or asset.get("browser_download_url")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise DownloadError("download_failed", "asset without URL")
    try:
        with client.stream("GET", url, headers={"Accept": "application/octet-stream"}) as resp:
            if resp.status_code != 200:
                raise _github_error(resp) if resp.status_code in (401, 403, 429) else \
                    DownloadError("download_failed", f"HTTP {resp.status_code}")
            yield from resp.iter_bytes()  # whatever arrived: the deadline is checked on every read
    except httpx.TimeoutException as e:
        raise DownloadError("timeout") from e
    except httpx.HTTPError as e:
        raise DownloadError("download_failed", str(e)) from e


def _fetch_asset(client: httpx.Client, platform: str, asset: dict, version: str | None) -> dict:
    name = asset["name"]
    ext = ".msi" if name.lower().endswith(".msi") else PLATFORMS[platform][0]
    expected = _sha256_of_digest(asset)
    current = read_meta(platform)
    if expected and current and current.get("sha256") == expected and current.get("ext") == ext:
        return {"platform": platform, "status": "unchanged", "version": current.get("version"), "asset": name}
    size = asset.get("size") if isinstance(asset.get("size"), int) else 0
    check_space(size)
    written = _write_temp(_stream_asset(client, asset), deadline=time.monotonic() + DOWNLOAD_DEADLINE)
    if expected and written.sha256 != expected:
        os.unlink(written.path)
        raise DownloadError("digest_mismatch")
    out = _install(platform, ext, written, version=version, original_name=name, source="github")
    return {"platform": platform, "status": "updated", "version": out.get("version"), "asset": name}


def fetch_latest(include_prereleases: bool = True) -> dict:
    """Download the newest release's installers. Whole-fetch problems raise DownloadError
    (rate limit, no release, nothing for any platform); per-platform ones go in the result."""
    repo = settings.client_releases_repo.strip()
    if not _REPO_RE.match(repo):
        raise DownloadError("bad_repo")
    _clean_stale_temps()
    with _http_client() as client:
        release = pick_release(_releases(client, repo), include_prereleases)
        if release is None:
            raise DownloadError("no_release")
        assets = map_assets(release.get("assets") or [])
        if not assets:
            raise DownloadError("no_assets")
        version = clean_version(release.get("tag_name") or release.get("name"))
        platforms = []
        for platform in PLATFORMS:
            asset = assets.get(platform)
            if asset is None:
                platforms.append({"platform": platform, "status": "missing", "version": None})
                continue
            try:
                platforms.append(_fetch_asset(client, platform, asset, version))
            except DownloadError as e:
                logger.warning("App download %s (%s) failed: %s", platform, asset.get("name"), e)
                platforms.append({"platform": platform, "status": "failed", "error": e.code,
                                  "asset": asset.get("name"), "version": version})
                if e.code == "github_rate_limited":
                    raise
    return {"repo": repo, "release": _clean_text(release.get("tag_name"), 100), "version": version,
            "prerelease": bool(release.get("prerelease")), "platforms": platforms}


def _clean_stale_temps(max_age: float = 6 * 3600) -> None:
    """Temporary files left by a crash or restart mid-download."""
    try:
        for p in _ensure_dir().glob(".tmp-*"):
            if time.time() - p.stat().st_mtime > max_age:
                p.unlink(missing_ok=True)
    except OSError:
        pass


# ── One fetch at a time, in the background ───────────────────────────────────

_fetch_lock = threading.Lock()
_state: dict = {"running": False, "started_at": None, "finished_at": None, "include_prereleases": None,
                "result": None, "error": None}


def fetch_status() -> dict:
    return dict(_state)


def _spawn(target: Callable[[], None]) -> None:
    threading.Thread(target=target, name="downloads-fetch", daemon=True).start()


def start_fetch(include_prereleases: bool, on_done: Callable[[dict], None] | None = None) -> dict:
    """Start a fetch in a thread. DownloadError fetch_running if one is already going."""
    if not _fetch_lock.acquire(blocking=False):
        raise DownloadError("fetch_running")
    _state.update(running=True, started_at=_now(), finished_at=None, include_prereleases=include_prereleases,
                  result=None, error=None)

    def run() -> None:
        try:
            try:
                _state["result"] = fetch_latest(include_prereleases)
            except DownloadError as e:
                _state["error"] = e.code
            except Exception:  # noqa: BLE001 — the status must say it ended
                logger.exception("App download fetch failed")
                _state["error"] = "unexpected"
            _state.update(running=False, finished_at=_now())
            if on_done:
                try:
                    on_done(fetch_status())
                except Exception:  # noqa: BLE001
                    logger.exception("App download fetch: could not record the result")
        finally:
            _fetch_lock.release()

    try:
        _spawn(run)
    except BaseException:
        _state.update(running=False, error="unexpected", finished_at=_now())
        _fetch_lock.release()
        raise
    return fetch_status()
