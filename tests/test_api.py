"""Run from the repository root:  python -m pytest -q"""

import glob
import http.server
import os
import subprocess
import tempfile
import threading

import pytest
from fastapi.testclient import TestClient

from app import main, netguard

# Two loopback addresses stand in for the internet (allowed by a fixture)
# and for a private machine (never allowed).
WEB, PRIVATE = "127.0.0.1", "127.0.0.2"


class Site(http.server.ThreadingHTTPServer):
    """A tiny web server that remembers what it was asked for."""

    daemon_threads = True

    def __init__(self, host, pages):
        self.hits, self.pages = [], pages

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                site = self.server
                site.hits.append(self.path)
                kind, body = site.pages.get(self.path.split("?")[0], (None, b""))
                if kind == "redirect":
                    self.send_response(302)
                    self.send_header("Location", body)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(200 if kind else 404)
                self.send_header("Content-Type", kind or "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(body)

            do_HEAD = do_GET

            def log_message(self, *_):
                pass

        super().__init__((host, 0), Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def url(self, path):
        return f"http://{self.server_address[0]}:{self.server_address[1]}{path}"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(main, "_requests", main.RateLimiter(main.RATE_LIMIT_PER_MIN, 60))
    monkeypatch.setattr(main, "_downloads", main.RateLimiter(main.DOWNLOADS_PER_HOUR, 3600))
    monkeypatch.setattr(main, "_cache", {})
    monkeypatch.setattr(main, "CLIENT_IP_HEADER", "")
    monkeypatch.setattr(main, "API_KEYS", [])
    monkeypatch.setenv("no_proxy", "*")


@pytest.fixture
def client():
    with TestClient(main.app) as c:
        yield c


@pytest.fixture(scope="session")
def clip(tmp_path_factory):
    path = tmp_path_factory.mktemp("media") / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=160x120:d=1", "-f", "lavfi", "-i", "sine=d=1",
         "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(path)],
        check=True,
    )
    return path.read_bytes()


@pytest.fixture
def web(monkeypatch, clip):
    site = Site(WEB, {"/clip.mp4": ("video/mp4", clip)})
    real = netguard.is_public
    monkeypatch.setattr(netguard, "is_public", lambda ip: ip == WEB or real(ip))
    yield site
    site.shutdown()


@pytest.fixture
def private():
    site = Site(PRIVATE, {"/secret.mp4": ("video/mp4", b"secret"), "/seg.ts": ("video/mp2t", b"secret")})
    yield site
    site.shutdown()


def leftovers():
    return set(glob.glob(os.path.join(tempfile.gettempdir(), main.TMP_PREFIX + "*")))


# ------------------------------------------------------------------ addresses
@pytest.mark.parametrize(
    "ip,public",
    [
        ("8.8.8.8", True), ("2606:4700::1111", True), ("127.0.0.1", False), ("10.1.2.3", False),
        ("172.16.0.1", False), ("192.168.1.1", False), ("169.254.169.254", False), ("100.64.0.1", False),
        ("0.0.0.0", False), ("224.0.0.1", False), ("::1", False), ("fe80::1", False), ("fd00::1", False),
        ("::ffff:127.0.0.1", False), ("::ffff:8.8.8.8", True), ("64:ff9b::7f00:1", False), ("2002:7f00:1::", False),
        ("nonsense", False),
    ],
)
def test_is_public(ip, public):
    assert netguard.is_public(ip) is public


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/x.mp4", "http://localhost:8000/x.mp4", "http://[::1]/x.mp4", "http://10.0.0.1/x.mp4",
        "http://169.254.169.254/latest/meta-data", "http://[::ffff:127.0.0.1]/x.mp4", "http://2130706433/x.mp4",
        "not a link at all",
    ],
)
def test_private_links_are_refused(client, url):
    r = client.post("/api/extract", json={"url": url})
    assert (r.status_code, r.json()["detail"]) == (400, "invalid_url")
    r = client.get("/api/download", params={"url": url})
    assert (r.status_code, r.json()["detail"]) == (400, "invalid_url")


def test_redirect_to_private_address_is_blocked(client, web, private):
    web.pages["/go.mp4"] = ("redirect", private.url("/secret.mp4"))
    r = client.post("/api/extract", json={"url": web.url("/go.mp4")})
    assert r.status_code >= 400
    assert web.hits and not private.hits


def test_playlist_parts_on_private_address_are_blocked(client, web, private):
    # An encryption method yt-dlp can't read makes it hand the stream to
    # ffmpeg, which opens its own connections.
    for name, key in (("/a.m3u8", ""), ("/b.m3u8", '#EXT-X-KEY:METHOD=SAMPLE-AES,URI="k"\n')):
        web.pages[name] = (
            "application/x-mpegurl",
            f"#EXTM3U\n#EXT-X-TARGETDURATION:4\n#EXT-X-MEDIA-SEQUENCE:0\n{key}"
            f"#EXTINF:4,\n{private.url('/seg.ts')}\n#EXT-X-ENDLIST\n".encode(),
        )
        assert client.get("/api/download", params={"url": web.url(name)}).status_code >= 400
    assert not private.hits


def test_plain_file_links(client, web, clip):
    web.pages["/clip.mp4"] = ("video/mp4", clip)
    web.pages["/song.mp3"] = ("audio/mpeg", b"ID3" + bytes(5000))

    def formats(path):
        items = client.post("/api/extract", json={"url": web.url(path)}).json()["items"]
        return [(f["kind"], f["ext"], f["direct"]) for f in items[0]["formats"]]

    assert formats("/clip.mp4") == [("video", "mp4", True)]
    assert formats("/song.mp3") == [("audio", "mp3", True)]


# --------------------------------------------------------------------- limits
def test_forged_forwarded_for_does_not_reset_the_limit(client):
    codes = [
        client.post("/api/extract", json={"url": "no link here"}, headers={"x-forwarded-for": f"1.1.1.{i}"}).status_code
        for i in range(main.RATE_LIMIT_PER_MIN + 5)
    ]
    assert codes.count(429) == 5


def test_platform_header_separates_callers(client, monkeypatch):
    monkeypatch.setattr(main, "CLIENT_IP_HEADER", "cf-connecting-ip")

    def ask(ip):
        return client.post("/api/extract", json={"url": "no link here"}, headers={"cf-connecting-ip": ip})

    codes = [ask("5.5.5.5").status_code for _ in range(main.RATE_LIMIT_PER_MIN + 1)]
    assert codes[-1] == 429
    assert int(ask("5.5.5.5").headers["retry-after"]) > 0
    assert ask("6.6.6.6").status_code == 400


def test_limiter_forgets_idle_callers(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(main.time, "time", lambda: now[0])
    limiter = main.RateLimiter(5, 60)
    for i in range(50):
        limiter.hit(f"caller{i}")
    now[0] += 200
    limiter.hit("late")
    assert set(limiter._hits) == {"late"}


def test_key(client, monkeypatch):
    monkeypatch.setattr(main, "API_KEYS", ["old", "new"])
    body = {"url": "no link here"}
    assert client.post("/api/extract", json=body).status_code == 401
    assert client.post("/api/extract", json=body, headers={"x-api-key": "bad"}).status_code == 401
    for key in ("old", "new"):
        assert client.post("/api/extract", json=body, headers={"x-api-key": key}).status_code == 400
    assert client.get("/health").json()["auth"] is True


# ------------------------------------------------------------------ downloads
def test_failed_download_leaves_nothing_behind(client, web):
    before = leftovers()
    for _ in range(3):
        assert client.get("/api/download", params={"url": web.url("/gone.mp4")}).status_code >= 400
    assert leftovers() == before


def test_download_works_and_cleans_up(client, web, clip):
    before = leftovers()
    r = client.post("/api/extract", json={"url": web.url("/clip.mp4")})
    assert r.status_code == 200, r.text
    assert r.json()["items"][0]["formats"]
    r = client.get("/api/download", params={"url": web.url("/clip.mp4")})
    assert r.status_code == 200, r.text
    assert r.content == clip
    assert leftovers() == before


def test_too_large_file(client, web, monkeypatch):
    before = leftovers()
    monkeypatch.setattr(main, "MAX_FILESIZE_MB", 0)
    r = client.get("/api/download", params={"url": web.url("/clip.mp4")})
    assert (r.status_code, r.json()["detail"]) == (413, "too_large")
    assert leftovers() == before


def test_download_slots_are_released(client, web):
    for _ in range(main.MAX_PARALLEL_DOWNLOADS + 2):
        assert client.get("/api/download", params={"url": web.url("/gone.mp4")}).status_code != 503


def test_geo_message_beats_not_available():
    err = main.yt_dlp.utils.DownloadError("This video is not available in your country")
    assert main.friendly_error(err) == (451, "geo_blocked")
