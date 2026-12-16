"""App downloads (docs/DESCARGAS.md): GitHub fetch, uploads, public listing and file, admin API.

GitHub is always an httpx.MockTransport: these tests never touch the network.
"""
import hashlib
import json
import shutil
import time
from collections import namedtuple

import anyio

import httpx
import pytest

from app.config import settings
from app.models.audit import AuditLog
from app.models.server_config import ServerConfig
from app.models.user import User
from app.routers import downloads as downloads_router
from app.services import downloads_service as svc
from app.services import invitation_service
from app.services.auth_service import create_access_token, hash_password
from tests.conftest import TestingSessionLocal

APK = b"PK\x03\x04" + b"apk-body" * 8
DEB = b"!<arch>\n" + b"deb-body" * 8
EXE = b"MZ" + b"exe-body" * 8
MSI = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"msi-body" * 8
REPO = "acme/netloom-client"
Usage = namedtuple("Usage", "total used free")


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@pytest.fixture(autouse=True)
def ddir(tmp_path, monkeypatch):
    d = tmp_path / "downloads"
    monkeypatch.setattr(settings, "downloads_dir", str(d))
    monkeypatch.setattr(settings, "downloads_max_bytes", 10_000)
    monkeypatch.setattr(settings, "downloads_min_free_bytes", 0)
    monkeypatch.setattr(settings, "client_releases_repo", REPO)
    monkeypatch.setattr(settings, "github_token", "")

    def no_network(*a, **k):
        raise AssertionError("real HTTP client requested")
    monkeypatch.setattr(svc, "_http_client", no_network)
    svc._state.update(running=False, started_at=None, finished_at=None, result=None, error=None)
    yield d
    if svc._fetch_lock.locked():
        svc._fetch_lock.release()


def _github(monkeypatch, releases, files, seen=None, status=200, headers=None):
    """GitHub API plus a redirect to another host for asset bytes (like objects.githubusercontent.com)."""
    real = _REAL_FACTORY

    def handler(req: httpx.Request):
        if seen is not None:
            seen.append(req)
        if req.url.host == "api.github.com" and req.url.path == f"/repos/{REPO}/releases":
            if status != 200:
                return httpx.Response(status, headers=headers or {}, text="API rate limit exceeded")
            return httpx.Response(200, json=releases)
        if req.url.host == "api.github.com" and "/releases/assets/" in req.url.path:
            n = req.url.path.rsplit("/", 1)[-1]
            return httpx.Response(302, headers={"location": f"https://objects.githubusercontent.com/{n}"})
        if req.url.host == "objects.githubusercontent.com":
            return httpx.Response(200, content=files[req.url.path.lstrip("/")])
        return httpx.Response(404)
    monkeypatch.setattr(svc, "_http_client", lambda: real(transport=httpx.MockTransport(handler)))


_REAL_FACTORY = svc._http_client


def _asset(n, name, body, digest=True, size=None):
    a = {"name": name, "size": len(body) if size is None else size,
         "url": f"https://api.github.com/repos/{REPO}/releases/assets/{n}",
         "browser_download_url": f"https://github.com/{REPO}/releases/download/v1/{name}"}
    if digest is True:
        a["digest"] = f"sha256:{sha(body)}"
    elif digest:
        a["digest"] = digest
    return a


def _release(tag="v2.1.3", assets=(), prerelease=False, draft=False, published="2026-12-01T00:00:00Z"):
    return {"tag_name": tag, "prerelease": prerelease, "draft": draft, "published_at": published, "assets": list(assets)}


def _low_disk(monkeypatch, free):
    monkeypatch.setattr(shutil, "disk_usage", lambda p: Usage(10**12, 0, free))


# ── Picking the release and its files ────────────────────────────────────────

def test_assets_map_to_platforms():
    assets = [{"name": n} for n in (
        "NetLoom-2.1.3-arm64.deb", "NetLoom-2.1.3-amd64.deb", "NetLoom-2.1.3.apk", "NetLoom_2.1.3_x64-setup.exe",
        "NetLoom.exe", "NetLoom-2.1.3.deb.sha256", "checksums.txt",
    )]
    out = svc.map_assets(assets)
    assert {p: a["name"] for p, a in out.items()} == {
        "linux": "NetLoom-2.1.3-amd64.deb", "android": "NetLoom-2.1.3.apk", "windows": "NetLoom_2.1.3_x64-setup.exe",
    }
    assert svc.map_assets([{"name": "NetLoom_2.1.3_x64_en-US.msi"}])["windows"]["name"].endswith(".msi")
    assert svc.map_assets([{"name": "NetLoom.exe"}]) == {}


def test_newest_release_skips_drafts_and_prereleases_unless_asked():
    releases = [
        _release("v2.2.0-beta.1", prerelease=True, published="2026-12-10T00:00:00Z"),
        _release("v2.3.0", draft=True, published="2026-12-12T00:00:00Z"),
        _release("v2.1.3", published="2026-12-01T00:00:00Z"),
        _release("v2.1.2", published="2026-11-01T00:00:00Z"),
    ]
    assert svc.pick_release(releases, include_prereleases=False)["tag_name"] == "v2.1.3"
    assert svc.pick_release(releases, include_prereleases=True)["tag_name"] == "v2.2.0-beta.1"
    assert svc.pick_release([_release(draft=True)], True) is None


# ── Fetching from GitHub ─────────────────────────────────────────────────────

def test_fetch_installs_every_platform_with_server_names(monkeypatch, ddir):
    seen = []
    monkeypatch.setattr(settings, "github_token", "ghp_secret")
    _github(monkeypatch, [_release(assets=[
        _asset(1, "NetLoom-2.1.3.apk", APK), _asset(2, "NetLoom_2.1.3_x64-setup.exe", EXE),
        _asset(3, "../../NetLoom-2.1.3-amd64.deb", DEB),
    ])], {"1": APK, "2": EXE, "3": DEB}, seen)
    out = svc.fetch_latest(include_prereleases=False)
    assert out["version"] == "2.1.3"
    assert [p["status"] for p in out["platforms"]] == ["updated", "updated", "updated"]
    assert sorted(p.name for p in ddir.iterdir()) == [
        "android.apk", "android.json", "linux.deb", "linux.json", "windows.exe", "windows.json"]
    assert (ddir / "android.apk").read_bytes() == APK
    meta = json.loads((ddir / "linux.json").read_text())
    assert meta["sha256"] == sha(DEB) and meta["source"] == "github" and meta["size"] == len(DEB)
    assert meta["original_name"] == "../../NetLoom-2.1.3-amd64.deb"  # display only
    assert svc.item("linux")["filename"] == "NETLoom-2.1.3-linux.deb"
    # The token goes to the API only, never to the host the asset redirects to; a generic User-Agent.
    api = [r for r in seen if r.url.host == "api.github.com"]
    objects = [r for r in seen if r.url.host == "objects.githubusercontent.com"]
    assert api and all(r.headers["authorization"] == "Bearer ghp_secret" for r in api)
    assert objects and all("authorization" not in r.headers for r in objects)
    assert all(r.headers["user-agent"] == "NetLoom-server" for r in seen)


def test_same_digest_is_not_downloaded_again(monkeypatch, ddir):
    rel = [_release(assets=[_asset(1, "a.apk", APK)])]
    _github(monkeypatch, rel, {"1": APK})
    svc.fetch_latest()
    seen = []
    _github(monkeypatch, rel, {"1": APK}, seen)
    out = svc.fetch_latest()
    assert out["platforms"][0]["status"] == "unchanged"
    assert not [r for r in seen if r.url.host == "objects.githubusercontent.com"]


def test_digest_mismatch_is_rejected_and_the_old_file_kept(monkeypatch, ddir):
    _github(monkeypatch, [_release("v1.0.0", assets=[_asset(1, "a.apk", APK)])], {"1": APK})
    svc.fetch_latest()
    new = APK + b"tampered"
    _github(monkeypatch, [_release("v2.0.0", assets=[_asset(1, "a.apk", new, digest=f"sha256:{sha(b'other')}")])],
            {"1": new})
    out = svc.fetch_latest()
    assert out["platforms"][0] == {"platform": "android", "status": "failed", "error": "digest_mismatch",
                                   "asset": "a.apk", "version": "2.0.0"}
    assert (ddir / "android.apk").read_bytes() == APK
    assert svc.item("android")["version"] == "1.0.0"
    assert not list(ddir.glob(".tmp-*"))


def test_size_cap_by_declared_and_by_real_size(monkeypatch, ddir):
    big = APK + b"x" * 20_000
    _github(monkeypatch, [_release(assets=[_asset(1, "a.apk", big)])], {"1": big})
    assert svc.fetch_latest()["platforms"][0]["error"] == "too_large"
    # GitHub says it is small but sends more: cut off while streaming.
    _github(monkeypatch, [_release(assets=[_asset(1, "a.apk", big, digest=None, size=100)])], {"1": big})
    assert svc.fetch_latest()["platforms"][0]["error"] == "too_large"
    assert not svc.item("android")["available"]
    assert not list(ddir.glob(".tmp-*"))


def test_low_disk_downloads_nothing(monkeypatch, ddir):
    seen = []
    monkeypatch.setattr(settings, "downloads_min_free_bytes", 500)
    _github(monkeypatch, [_release(assets=[_asset(1, "a.apk", APK)])], {"1": APK}, seen)
    _low_disk(monkeypatch, len(APK) + 499)
    assert svc.fetch_latest()["platforms"][0]["error"] == "insufficient_storage"
    assert not [r for r in seen if r.url.host == "objects.githubusercontent.com"]
    assert not (ddir / "android.apk").exists()


@pytest.mark.parametrize("releases,code", [
    ([], "no_release"),
    ([_release(prerelease=True, assets=[_asset(1, "a.apk", APK)])], "no_release"),
    ([_release(assets=[_asset(1, "notes.txt", b"x")])], "no_assets"),
])
def test_nothing_to_fetch(monkeypatch, releases, code):
    _github(monkeypatch, releases, {})
    with pytest.raises(svc.DownloadError) as e:
        svc.fetch_latest(include_prereleases=False)
    assert e.value.code == code


def test_rate_limit_is_reported(monkeypatch):
    _github(monkeypatch, [], {}, status=403, headers={"x-ratelimit-remaining": "0"})
    with pytest.raises(svc.DownloadError) as e:
        svc.fetch_latest()
    assert e.value.code == "github_rate_limited"


def test_a_trickling_download_stops_at_the_deadline(monkeypatch):
    """Tiny chunks forever: the deadline is checked on every read, so the fetch (and its lock) ends."""
    monkeypatch.setattr(svc, "DOWNLOAD_DEADLINE", 0.2)

    class Trickle(httpx.SyncByteStream):
        def __iter__(self):
            yield b"PK\x03\x04"
            for _ in range(3000):
                time.sleep(0.001)
                yield b"x"

    def handler(req: httpx.Request):
        if req.url.path.endswith("/releases"):
            return httpx.Response(200, json=[_release(assets=[_asset(1, "a.apk", b"", digest=None, size=10)])])
        return httpx.Response(200, stream=Trickle())
    monkeypatch.setattr(svc, "_http_client", lambda: _REAL_FACTORY(transport=httpx.MockTransport(handler)))
    started = time.monotonic()
    out = svc.fetch_latest()
    assert out["platforms"][0]["error"] == "timeout"
    assert time.monotonic() - started < 2.0


@pytest.mark.parametrize("asset_url,redirect", [
    ("https://evil.example/assets/1", None),
    (f"https://api.github.com/repos/{REPO}/releases/assets/1", "https://evil.example/1"),
])
def test_assets_only_come_from_github_hosts(monkeypatch, asset_url, redirect):
    seen = []

    def handler(req: httpx.Request):
        seen.append(req.url.host)
        if req.url.path.endswith("/releases"):
            a = _asset(1, "a.apk", APK)
            a["url"] = asset_url
            return httpx.Response(200, json=[_release(assets=[a])])
        if req.url.host == "api.github.com":
            return httpx.Response(302, headers={"location": redirect})
        return httpx.Response(200, content=APK)
    monkeypatch.setattr(svc, "_http_client", lambda: _REAL_FACTORY(transport=httpx.MockTransport(handler)))
    assert svc.fetch_latest()["platforms"][0]["error"] == "download_failed"
    assert "evil.example" not in seen
    assert not svc.item("android")["available"]


# ── Admin API ────────────────────────────────────────────────────────────────

@pytest.fixture
def cfg(db):
    row = ServerConfig(private_key="k", public_key="p", listen_port=51820, address="100.169.0.1/16", endpoint="vpn",
                       public_url="https://vpn.acme.test")
    db.add(row)
    db.commit()
    return row


@pytest.fixture
def admin(db, cfg):
    user = User(username="root", email="root@acme.test", password_hash=hash_password("secret123"),
                is_admin=True, must_change_password=False)
    db.add(user)
    db.commit()
    return user


def _as(client, user, csrf=True):
    client.cookies.clear()
    client.cookies.set("netloom_token", create_access_token(user.id))
    client.cookies.set("csrf_token", "t")
    if csrf:
        client.headers["x-csrf-token"] = "t"
    else:
        client.headers.pop("x-csrf-token", None)


def _anon(client):
    client.cookies.clear()
    client.headers.pop("x-csrf-token", None)


def _upload(client, platform="android", name="NetLoom.apk", body=APK, version="1.2.3"):
    data = {"version": version} if version is not None else {}
    return client.post(f"/api/system/downloads/{platform}", files={"file": (name, body)}, data=data)


@pytest.fixture
def inline_fetch(monkeypatch):
    """Run the fetch thread inline and audit its result in the test database."""
    monkeypatch.setattr(svc, "_spawn", lambda fn: fn())
    monkeypatch.setattr(downloads_router, "SessionLocal", TestingSessionLocal)


def test_fetch_from_the_panel_runs_and_is_audited(client, db, admin, monkeypatch, inline_fetch):
    _as(client, admin)
    _github(monkeypatch, [_release("v2.2.0-rc.1", prerelease=True, assets=[_asset(1, "a.apk", APK)])], {"1": APK})
    r = client.post("/api/system/downloads/fetch", json={"include_prereleases": True})
    assert r.status_code == 202, r.text
    status = client.get("/api/system/downloads/fetch").json()
    assert status["running"] is False and status["error"] is None
    assert status["result"]["version"] == "2.2.0-rc.1"
    db.expire_all()
    actions = [a.action for a in db.query(AuditLog).order_by(AuditLog.id)]
    assert sorted(actions) == ["downloads.fetch", "downloads.fetched"]  # the thread may finish first
    listing = client.get("/api/system/downloads").json()
    assert listing["repo"] == REPO and listing["has_token"] is False
    assert listing["page_url"] == "https://vpn.acme.test/descargas"


def test_fetch_errors_reach_the_status(client, admin, monkeypatch, inline_fetch):
    _as(client, admin)
    _github(monkeypatch, [_release(prerelease=True, assets=[_asset(1, "a.apk", APK)])], {"1": APK})
    assert client.post("/api/system/downloads/fetch", json={"include_prereleases": False}).status_code == 202
    assert client.get("/api/system/downloads/fetch").json()["error"] == "no_release"


def test_a_second_fetch_while_one_runs_is_409(client, admin):
    _as(client, admin)
    assert svc._fetch_lock.acquire(blocking=False)
    try:
        r = client.post("/api/system/downloads/fetch", json={})
        assert r.status_code == 409 and r.json()["detail"] == "fetch_running"
    finally:
        svc._fetch_lock.release()


def test_upload_stores_it_under_the_server_name(client, admin, ddir):
    _as(client, admin)
    r = _upload(client, name="../../../etc/evil.apk")
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["sha256"] == sha(APK) and out["version"] == "1.2.3" and out["source"] == "upload"
    assert out["filename"] == "NETLoom-1.2.3-android.apk"
    assert (ddir / "android.apk").read_bytes() == APK
    assert sorted(p.name for p in ddir.iterdir()) == ["android.apk", "android.json"]
    assert not (ddir.parent / "etc").exists()


def test_windows_msi_replaces_the_exe(client, admin, ddir):
    _as(client, admin)
    assert _upload(client, "windows", "setup.exe", EXE).status_code == 201
    assert _upload(client, "windows", "NetLoom.MSI", MSI, version=None).status_code == 201
    assert not (ddir / "windows.exe").exists() and (ddir / "windows.msi").read_bytes() == MSI
    item = svc.item("windows")
    assert item["filename"] == "NETLoom-windows.msi" and item["version"] is None


@pytest.mark.parametrize("platform,name,body,version,status,detail", [
    ("android", "NetLoom.exe", EXE, None, 422, "bad_extension"),
    ("linux", "NetLoom.apk", APK, None, 422, "bad_extension"),
    ("windows", "NetLoom.deb", DEB, None, 422, "bad_extension"),
    ("android", "NetLoom.apk", b"not a zip", None, 422, "bad_file"),
    ("android", "NetLoom.apk", APK, "1.0/../../x", 422, "bad_version"),
    ("android", "NetLoom.apk", APK + b"x" * 20_000, None, 413, "too_large"),
    ("ios", "NetLoom.ipa", APK, None, 404, "unknown_platform"),
])
def test_upload_validation(client, admin, ddir, platform, name, body, version, status, detail):
    _as(client, admin)
    r = _upload(client, platform, name, body, version)
    assert (r.status_code, r.json()["detail"]) == (status, detail)
    assert not ddir.exists() or not [p for p in ddir.iterdir()]


def _raw_upload(user, headers: dict, platform="android"):
    """Call the app directly with a body that never ends: returns (status, chunks the app read).
    TestClient always sends the whole body first, so it cannot show what is left unread."""
    from app.main import app

    reads = []

    async def receive():
        reads.append(1)
        if len(reads) > 200:
            return {"type": "http.disconnect"}
        return {"type": "http.request", "body": b"x" * 65536, "more_body": True}

    sent = []

    async def send(message):
        sent.append(message)

    hdrs = {"content-type": "multipart/form-data; boundary=b", "x-csrf-token": "t",
            "cookie": f"netloom_token={create_access_token(user.id)}; csrf_token=t", **headers}
    path = f"/api/system/downloads/{platform}"
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "headers": [(k.encode(), v.encode()) for k, v in hdrs.items()],
             "client": ("10.0.0.1", 1234), "server": ("test", 80)}
    anyio.run(app, scope, receive, send)
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    return status, len(reads)


def test_upload_without_content_length_is_411_unread(client, admin, ddir):
    status, reads = _raw_upload(admin, {"transfer-encoding": "chunked"})
    assert status == 411 and reads <= 1
    assert not ddir.exists() or not list(ddir.iterdir())
    _as(client, admin)

    def body():
        yield b"--b\r\n"
    r = client.post("/api/system/downloads/android", content=body(),
                    headers={"content-type": "multipart/form-data; boundary=b"})
    assert (r.status_code, r.json()["detail"]) == (411, "length_required")


def test_declared_size_over_the_cap_is_413_unread(client, admin, ddir):
    big = settings.downloads_max_bytes + downloads_router._MULTIPART_SLACK + 1
    status, reads = _raw_upload(admin, {"content-length": str(big)})
    assert status == 413 and reads <= 1


def test_a_non_admin_body_is_never_read(client, db, admin):
    user = User(username="ana", password_hash=hash_password("secret123"), is_admin=False, must_change_password=False)
    db.add(user)
    db.commit()
    status, reads = _raw_upload(user, {"content-length": "5000"})
    assert status == 403 and reads <= 1


def test_upload_streams_to_the_downloads_dir_without_spooling(client, admin, ddir, monkeypatch):
    """The body is parsed as it arrives into the downloads dir: never Starlette's form spool in /tmp."""
    from starlette.requests import Request

    def no_form(*a, **k):
        raise AssertionError("request.form() spools to /tmp")
    monkeypatch.setattr(Request, "form", no_form)
    _as(client, admin)
    r = _upload(client, version=None)
    assert r.status_code == 201, r.text
    assert (ddir / "android.apk").read_bytes() == APK
    # The version may come after the file.
    r = client.post("/api/system/downloads/linux", files={"file": ("x.deb", DEB)}, data={"version": "3.0.1"})
    assert r.status_code == 201 and r.json()["version"] == "3.0.1"


def test_upload_needs_a_multipart_file(client, admin, ddir):
    _as(client, admin)
    r = client.post("/api/system/downloads/android", data={"version": "1.0"},
                    headers={"content-type": "multipart/form-data; boundary=zz"}, content=b"--zz--\r\n")
    assert (r.status_code, r.json()["detail"]) == (422, "file_required")
    r = client.post("/api/system/downloads/android", json={"file": "x"})
    assert (r.status_code, r.json()["detail"]) == (422, "multipart_required")
    r = client.post("/api/system/downloads/android",
                    files=[("file", ("a.apk", APK)), ("file", ("b.apk", APK))])
    assert (r.status_code, r.json()["detail"]) == (400, "bad_upload")
    assert not list(ddir.glob(".tmp-*")) and not (ddir / "android.apk").exists()


def test_upload_with_low_disk_is_507(client, admin, monkeypatch, ddir):
    _as(client, admin)
    monkeypatch.setattr(settings, "downloads_min_free_bytes", 10**6)
    _low_disk(monkeypatch, 10**6)
    r = _upload(client)
    assert (r.status_code, r.json()["detail"]) == (507, "insufficient_storage")
    assert not (ddir / "android.apk").exists()


def test_delete(client, db, admin, ddir):
    _as(client, admin)
    _upload(client)
    assert client.delete("/api/system/downloads/android").status_code == 204
    assert not (ddir / "android.apk").exists() and not (ddir / "android.json").exists()
    assert client.delete("/api/system/downloads/android").status_code == 404
    assert client.delete("/api/system/downloads/nope").status_code == 404
    actions = [a.action for a in db.query(AuditLog).order_by(AuditLog.id)]
    assert actions == ["downloads.upload", "downloads.delete"]


# ── Public endpoints and who may do what ─────────────────────────────────────

def test_public_listing_and_file_need_no_session(client, admin):
    _as(client, admin)
    _upload(client)
    _anon(client)
    listing = client.get("/api/downloads").json()
    assert listing["page_url"] == "https://vpn.acme.test/descargas"
    by = {i["platform"]: i for i in listing["items"]}
    assert by["android"]["available"] and by["android"]["url"] == "/api/downloads/android"
    assert by["linux"] == {"platform": "linux", "available": False}
    r = client.get("/api/downloads/android")
    assert r.status_code == 200 and r.content == APK
    assert r.headers["content-type"] == "application/vnd.android.package-archive"
    assert 'filename="NETLoom-1.2.3-android.apk"' in r.headers["content-disposition"]
    part = client.get("/api/downloads/android", headers={"Range": "bytes=0-3"})
    assert part.status_code == 206 and part.content == b"PK\x03\x04"
    assert client.get("/api/downloads/linux").status_code == 404


@pytest.mark.parametrize("path", [
    "/api/downloads/android.json", "/api/downloads/..%2Fnetloom.db", "/api/downloads/%2E%2E", "/api/downloads/ios",
])
def test_no_path_traversal_through_the_platform(client, path):
    _anon(client)
    assert client.get(path).status_code == 404


def test_tampered_metadata_never_points_outside(ddir):
    ddir.mkdir(parents=True)
    (ddir / "android.json").write_text(json.dumps({"ext": "/../../netloom.db", "version": "1"}))
    assert svc.read_meta("android") is None
    with pytest.raises(svc.DownloadError):
        svc.served_file("android")


def test_admin_endpoints_need_an_admin_and_csrf(client, db, admin):
    _anon(client)
    assert client.get("/api/system/downloads").status_code == 401
    assert client.delete("/api/system/downloads/android").status_code == 403  # CSRF first
    _as(client, admin, csrf=False)
    for r in (client.post("/api/system/downloads/fetch", json={}), _upload(client),
              client.delete("/api/system/downloads/android")):
        assert (r.status_code, r.json()["detail"]) == (403, "CSRF token missing")
    user = User(username="ana", password_hash=hash_password("secret123"), is_admin=False, must_change_password=False)
    db.add(user)
    db.commit()
    _as(client, user)
    assert client.get("/api/system/downloads").status_code == 403
    assert _upload(client).status_code == 403
    org_admin = User(username="orgadm", password_hash=hash_password("secret123"), is_admin=True,
                     is_superadmin=False, must_change_password=False)
    db.add(org_admin)
    db.commit()
    _as(client, org_admin)
    assert client.get("/api/system/downloads").status_code == 403
    assert client.post("/api/system/downloads/fetch", json={}).status_code == 403


# ── Invitation email ─────────────────────────────────────────────────────────

def test_invitation_email_links_the_downloads_page_when_there_is_an_app(client, admin):
    link = "https://vpn.acme.test/invite/nli_x"
    assert invitation_service.downloads_link(link) is None
    _as(client, admin)
    _upload(client)
    assert invitation_service.downloads_link(link) == "https://vpn.acme.test/descargas"

    class Inv:
        language, role = "es", "user"
        from datetime import datetime
        expires_at = datetime(2027, 1, 1)
    mail = invitation_service.compose(Inv(), "Acme", None, link, "https://vpn.acme.test/descargas")
    assert "Bajá la app desde https://vpn.acme.test/descargas" in mail.text
    assert 'href="https://vpn.acme.test/descargas"' in mail.html
    assert "Bajá la app" not in invitation_service.compose(Inv(), "Acme", None, link).text
