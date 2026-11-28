"""Download videos or MP3s with the TubePull Developer API.

Queues each URL with POST /video/download, polls GET /video/status with
backoff until the job is done, then streams the signed download_url to disk.

Handles the errors you hit in production:
  402 download_quota_exceeded / hard_cap_reached -> stop the batch
  429 rate_limited                               -> wait Retry-After, retry
  400 unsupported_platform / invalid_request     -> skip that URL
  status "failed" (e.g. private_video)           -> skip that URL

Usage:
  export TUBEPULL_API_KEY="tp_live_..."
  python tubepull_download.py URL [URL ...] [--format audio] [--quality 720] [--out downloads]
"""

import argparse
import os
import sys
import time
from pathlib import Path

import requests

API_BASE = os.environ.get("TUBEPULL_API_BASE", "https://tubepull.com/api/v1")
# First poll delay in seconds; doubles up to 60. Every poll counts toward the hourly limit.
POLL_INTERVAL = float(os.environ.get("TUBEPULL_POLL_INTERVAL", "5"))

EXTENSIONS = {"video/mp4": ".mp4", "audio/mpeg": ".mp3", "audio/mp4": ".m4a"}
QUALITIES = ["best", "2160", "1440", "1080", "720", "480", "360"]


class TubePullError(Exception):
    def __init__(self, http_status, code, message):
        super().__init__(f"{http_status} {code}: {message}")
        self.http_status = http_status
        self.code = code


def make_session():
    api_key = os.environ.get("TUBEPULL_API_KEY")
    if not api_key:
        sys.exit("Set TUBEPULL_API_KEY (get a key at https://tubepull.com/developers)")
    session = requests.Session()
    session.headers.update({"Authorization": f"Bearer {api_key}"})
    return session


def call(session, method, path, max_retries=4, **kwargs):
    """Send one API request, unwrap the envelope, retry 429 and transient 5xx."""
    for attempt in range(max_retries + 1):
        resp = session.request(method, f"{API_BASE}{path}", timeout=30, **kwargs)
        try:
            body = resp.json()
        except ValueError:
            body = {"success": False, "error": {"code": "bad_gateway", "message": resp.text[:200]}}

        if body.get("success"):
            return body["data"]

        error = body.get("error", {})
        code = error.get("code", "unknown")
        retryable = resp.status_code == 429 or code in ("enqueue_failed", "bad_gateway")
        if retryable and attempt < max_retries:
            wait = int(resp.headers.get("Retry-After", 5 * 2 ** attempt))
            print(f"  {code}: waiting {wait}s before retry")
            time.sleep(wait)
            continue
        raise TubePullError(resp.status_code, code, error.get("message", ""))


def queue_download(session, url, fmt="video", quality="best"):
    data = call(session, "POST", "/video/download", json={"url": url, "format": fmt, "quality": quality})
    return data["request_token"]


def wait_for_file(session, token, timeout=900):
    """Poll /video/status with backoff until the job is done or failed."""
    delay, deadline = POLL_INTERVAL, time.time() + timeout
    while time.time() < deadline:
        data = call(session, "GET", "/video/status", params={"token": token})
        if data["status"] == "done":
            return data
        if data["status"] == "failed":
            raise TubePullError(200, data.get("error", "failed"), data.get("message", ""))
        time.sleep(delay)
        delay = min(delay * 2, 60)
    raise TimeoutError(f"job {token} still running after {timeout}s")


def save_file(job, out_dir="downloads"):
    """Stream the signed link to disk. The link is pre-signed: send no auth header."""
    ext = EXTENSIONS.get(job.get("file_mime") or "", ".bin")
    target = Path(out_dir) / f"{job['request_token']}{ext}"
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".part")

    with requests.get(job["download_url"], stream=True, timeout=60) as resp:
        resp.raise_for_status()
        with open(partial, "wb") as fh:
            fh.writelines(resp.iter_content(chunk_size=1024 * 1024))

    expected = job.get("file_size_bytes") or 0
    if expected and partial.stat().st_size != expected:
        partial.unlink()
        raise OSError(f"size mismatch for {target.name}")
    partial.rename(target)
    return target


def download(session, url, fmt="video", quality="best", out_dir="downloads"):
    token = queue_download(session, url, fmt, quality)
    print(f"queued {url} -> {token}")
    job = wait_for_file(session, token)
    path = save_file(job, out_dir)
    print(f"saved {path} ({job['file_size_bytes']:,} bytes)")
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description="Download videos or MP3s with the TubePull Developer API.")
    parser.add_argument("urls", nargs="+", help="public video URLs you have the right to download")
    parser.add_argument("--format", choices=["video", "audio"], default="video", help="audio returns an MP3")
    parser.add_argument("--quality", choices=QUALITIES, default="best", help="maximum height, or best")
    parser.add_argument("--out", default="downloads", help="output directory")
    args = parser.parse_args(argv)

    session = make_session()
    failures = 0
    for link in args.urls:
        try:
            download(session, link, args.format, args.quality, args.out)
        except TubePullError as exc:
            failures += 1
            if exc.http_status == 402:
                print(f"out of credits or at your overage cap: {exc}")
                break
            print(f"skipped {link}: {exc}")
        except (requests.RequestException, OSError) as exc:
            failures += 1
            print(f"skipped {link}: {exc}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
