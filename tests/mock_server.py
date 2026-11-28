"""A small stand-in for the TubePull Developer API v1, for testing the examples.

It mirrors the request and response shapes of https://tubepull.com/api/v1
(see openapi/openapi.json): the {"success", "data" | "error"} envelope, Bearer
auth, the queue -> poll -> signed-link flow, rate-limit headers, and the error
codes the examples are expected to handle. It does not download anything: a
"finished" job serves deterministic bytes from /files/<token>.

Test hooks (all via environment variables):
  MOCK_CREDITS        download credits before 402 download_quota_exceeded (default 3)
  MOCK_POLLS_TO_DONE  status polls before a job reports done (default 3)
  MOCK_429_ONCE       if "1", the first /video/status call returns 429 with Retry-After: 1
  MOCK_LOG            path of a JSON-lines request log for assertions

A URL containing "PRIVATE" queues normally but finishes as failed/private_video.

Run: python tests/mock_server.py --port 8787
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar
from urllib.parse import parse_qs, urlparse

API_KEY_RE = re.compile(r"^tp_live_[0-9a-f]{32}$")
TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")
SIGNING_SECRET = b"mock-only-signing-secret"
QUALITIES = {"best", "2160", "1440", "1080", "720", "480", "360"}
HOURLY_LIMIT = 30

PLATFORM_HOSTS = {
    "youtube": ("youtube.com", "youtu.be"),
    "tiktok": ("tiktok.com",),
    "instagram": ("instagram.com",),
    "twitter": ("x.com", "twitter.com", "t.co"),
    "reddit": ("reddit.com", "redd.it"),
    "twitch": ("twitch.tv",),
    "facebook": ("facebook.com", "fb.watch"),
    "vimeo": ("vimeo.com",),
    "soundcloud": ("soundcloud.com",),
}


def platform_for(url: str) -> str | None:
    host = (urlparse(url).hostname or "").lower()
    for slug, hosts in PLATFORM_HOSTS.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return slug
    return None


def youtube_id(url: str) -> str | None:
    parsed = urlparse(url)
    if (parsed.hostname or "").endswith("youtu.be"):
        return parsed.path.strip("/") or None
    if "youtube.com" in (parsed.hostname or ""):
        return (parse_qs(parsed.query).get("v") or [None])[0]
    return None


def sign(token: str) -> str:
    return hmac.new(SIGNING_SECRET, token.encode(), hashlib.sha256).hexdigest()


def file_bytes(token: str) -> bytes:
    # Deterministic content, ~200 KB, so size checks are meaningful.
    size = 200_000 + int(token[:4], 16) % 5000
    seed = hashlib.sha256(token.encode()).digest()
    return (seed * (size // len(seed) + 1))[:size]


class State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.credits = int(os.environ.get("MOCK_CREDITS", "3"))
        self.initial_credits = self.credits
        self.polls_to_done = int(os.environ.get("MOCK_POLLS_TO_DONE", "3"))
        self.pending_429 = os.environ.get("MOCK_429_ONCE", "1") == "1"
        self.jobs: dict[str, dict] = {}
        self.requests = 0
        self.log_path = os.environ.get("MOCK_LOG")

    def log(self, entry: dict) -> None:
        if not self.log_path:
            return
        with self.lock, open(self.log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")


STATE = State()


class Handler(BaseHTTPRequestHandler):
    server_version = "TubePullMock/1.0"
    # HTTP/1.1 keep-alive like the real API; Node 22 fetch (undici) asserts when
    # an HTTP/1.0 server closes the socket right after a pooled response.
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:  # quiet by default
        if os.environ.get("MOCK_VERBOSE"):
            super().log_message(fmt, *args)

    # ---- plumbing -------------------------------------------------------

    def _send(self, status: int, payload: dict, headers: dict | None = None) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def _rate_headers(self) -> dict:
        return {
            "X-RateLimit-Limit": HOURLY_LIMIT,
            "X-RateLimit-Remaining": max(0, HOURLY_LIMIT - STATE.requests),
            "X-RateLimit-Reset": int(time.time()) + 3600,
            "X-Credits-Remaining": max(0, STATE.credits),
        }

    def ok(self, data: dict, status: int = 200) -> None:
        self._send(status, {"success": True, "data": data}, self._rate_headers())

    def error(self, code: str, message: str, status: int, headers: dict | None = None) -> None:
        h = self._rate_headers()
        h.update(headers or {})
        self._send(status, {"success": False, "error": {"code": code, "message": message}}, h)

    def _authorized(self) -> bool:
        header = self.headers.get("Authorization", "")
        if not header.startswith("Bearer ") or not API_KEY_RE.match(header[7:].strip()):
            self._send(401, {"success": False, "error": {
                "code": "unauthorized",
                "message": "Missing or invalid API key. Pass it as: Authorization: Bearer tp_live_…",
            }})
            return False
        return True

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode() if length else ""
        if not raw.strip():
            return {}
        try:
            decoded = json.loads(raw)
            return decoded if isinstance(decoded, dict) else {}
        except ValueError:
            return {k: v[0] for k, v in parse_qs(raw).items()}

    # ---- routing --------------------------------------------------------

    ROUTES: ClassVar[dict[str, str]] = {
        "/api/v1/video/download": "POST",
        "/api/v1/video/status": "GET",
        "/api/v1/video/metadata": "GET",
        "/api/v1/credits": "GET",
        "/api/v1/auth/key": "POST",
    }

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        STATE.log({
            "method": method,
            "path": parsed.path,
            "query": parsed.query,
            "has_auth": "Authorization" in self.headers,
        })

        if parsed.path.startswith("/files/"):
            return self.serve_file(parsed, method)

        expected = self.ROUTES.get(parsed.path)
        if expected is None:
            return self._send(404, {"success": False, "error": {"code": "not_found", "message": "No such route."}})
        if not self._authorized():
            return
        with STATE.lock:
            STATE.requests += 1
        if method != expected:
            return self.error("method_not_allowed", f"This endpoint only accepts {expected}.", 405, {"Allow": expected})

        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        handler = {
            "/api/v1/video/download": self.download,
            "/api/v1/video/status": self.status,
            "/api/v1/video/metadata": self.metadata,
            "/api/v1/credits": self.credits,
            "/api/v1/auth/key": self.auth_key,
        }[parsed.path]
        handler(query)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    # ---- endpoints ------------------------------------------------------

    def download(self, _query: dict) -> None:
        body = self._body()
        url = str(body.get("url") or "").strip()
        if not url:
            return self.error("invalid_request", 'Provide a video URL in the "url" field.', 400)
        fmt = str(body.get("format") or "video").lower()
        fmt = fmt if fmt in ("video", "audio") else "video"
        quality = str(body.get("quality") or "best")
        quality = quality if quality in QUALITIES else "best"

        platform = platform_for(url)
        if platform is None:
            return self.error("unsupported_platform", "That URL is not from a supported platform.", 400)

        with STATE.lock:
            if STATE.credits <= 0:
                exhausted = True
            else:
                exhausted = False
                STATE.credits -= 1
                token = uuid.uuid4().hex
                STATE.jobs[token] = {"url": url, "format": fmt, "polls": 0, "platform": platform}
        if exhausted:
            return self.error(
                "download_quota_exceeded",
                "Monthly download allowance exhausted for this billing period. Upgrade your plan for more.",
                402,
            )

        self.ok({
            "request_token": token,
            "status": "queued",
            "platform": platform,
            "video_id": youtube_id(url) if platform == "youtube" else None,
            "format": fmt,
            "quality": quality,
            "overage": False,
        }, 202)

    def status(self, query: dict) -> None:
        with STATE.lock:
            fire_429 = STATE.pending_429
            STATE.pending_429 = False
        if fire_429:
            return self.error("rate_limited", "Hourly request limit reached for this API key. Retry after 1s.",
                              429, {"Retry-After": 1})

        token = query.get("token", "").strip()
        if not TOKEN_RE.match(token):
            return self.error("invalid_request", 'Provide a valid request token as the "token" query parameter.', 400)
        with STATE.lock:
            job = STATE.jobs.get(token)
            if job is not None:
                job["polls"] += 1
                polls = job["polls"]
        if job is None:
            return self.error("not_found", "No download job found for that token.", 404)

        video_id = youtube_id(job["url"]) or hashlib.md5(job["url"].encode()).hexdigest()[:16]
        if polls < STATE.polls_to_done:
            return self.ok({"status": "queued" if polls == 1 else "running",
                            "request_token": token, "video_id": video_id})
        if "PRIVATE" in job["url"]:
            return self.ok({"status": "failed", "request_token": token, "video_id": video_id,
                            "error": "private_video", "message": "This video is private."})

        host = self.headers.get("Host", "127.0.0.1")
        self.ok({
            "status": "done",
            "request_token": token,
            "video_id": video_id,
            "download_url": f"http://{host}/files/{token}?sig={sign(token)}",
            "expires_in": 3600,
            "file_size_bytes": len(file_bytes(token)),
            "file_mime": "audio/mpeg" if job["format"] == "audio" else "video/mp4",
        })

    def metadata(self, query: dict) -> None:
        url = query.get("url", "").strip()
        if not url:
            return self.error("invalid_request", 'Provide a video URL as the "url" query parameter.', 400)
        platform = platform_for(url)
        if platform is None:
            return self.error("unsupported_platform", "That URL is not from a supported platform.", 400)
        self.ok({
            "platform": platform,
            "video_id": youtube_id(url) if platform == "youtube" else None,
            "title": "Mock video",
            "duration": 42,
            "thumbnail": None,
            "url": url,
            "content_kind": "video",
            "quality_selector": {
                "kind": "video",
                "options": [{"value": "1080", "label": "1080p", "height": 1080},
                            {"value": "720", "label": "720p", "height": 720}],
                "audio_available": True, "shows_fps": False, "shows_bitrate": False,
                "auth_required": False, "supports_download_all": False, "items": [],
            },
        })

    def credits(self, _query: dict) -> None:
        limit = STATE.initial_credits
        remaining = max(0, STATE.credits)
        self.ok({
            "plan": "dev100",
            "downloads": {"limit": limit, "used": limit - remaining, "remaining": remaining},
            "metadata": {"limit": 500, "used": 0, "remaining": 500},
            "overage": {"downloads": 0, "cents": 0},
            "period_start": "2026-11-01 00:00:00.000",
            "period_end": "2026-12-01 00:00:00.000",
        })

    def auth_key(self, _query: dict) -> None:
        label = str(self._body().get("label") or "")[:100] or None
        key = "tp_live_" + uuid.uuid4().hex
        self.ok({"key": key, "key_prefix": key[:12], "label": label,
                 "created_at": time.strftime("%Y-%m-%d %H:%M:%S.000")}, 201)

    # ---- signed delivery link ------------------------------------------

    def serve_file(self, parsed, method: str) -> None:
        if method != "GET":
            return self._send(405, {"error": "method_not_allowed"})
        # The real link is pre-signed; clients must not send their API key to it.
        if "Authorization" in self.headers:
            return self._send(400, {"error": "do_not_send_api_key_to_signed_link"})
        token = parsed.path.rsplit("/", 1)[-1]
        sig = (parse_qs(parsed.query).get("sig") or [""])[0]
        if token not in STATE.jobs or not hmac.compare_digest(sig, sign(token)):
            return self._send(403, {"error": "bad_signature"})
        data = file_bytes(token)
        self.send_response(200)
        mime = "audio/mpeg" if STATE.jobs[token]["format"] == "audio" else "video/mp4"
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"mock TubePull API on http://{args.host}:{server.server_port}/api/v1", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
