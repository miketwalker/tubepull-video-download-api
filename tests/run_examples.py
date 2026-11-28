"""End-to-end check: run every example against tests/mock_server.py.

For each client it starts a fresh mock, runs a six-URL batch, and asserts the
full queue -> poll -> download flow plus the error handling:

  1. TikTok      -> first status poll gets 429 + Retry-After, retried, saved
  2. example.com -> 400 unsupported_platform, skipped
  3. Instagram   -> job finishes as failed/private_video, skipped
  4. YouTube     -> saved
  5. X           -> 402 download_quota_exceeded (mock has 3 credits), batch stops
  6. Reddit      -> never queued

Then an audio run (format=audio -> .mp3), and for Node the S3 upload example
when a local S3 stand-in (moto_server) is available.

Prerequisites: python3 + requests, node 20+ with examples/node built
(npm ci && npm run build), php with ext-curl, go 1.22+, curl and jq.

Usage: python tests/run_examples.py [python node php go curl s3]
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
MOCK = ROOT / "tests" / "mock_server.py"
# Obviously fake key in the right shape; the mock only checks the format.
FAKE_KEY = "tp_live_" + "0" * 32

BATCH = [
    "https://www.tiktok.com/@scout2015/video/6718335390845095173",
    "https://example.com/not-a-video-platform.mp4",
    "https://www.instagram.com/reel/PRIVATE_POST/",
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://x.com/USER/status/1234567890123456789",
    "https://www.reddit.com/r/SUBREDDIT/comments/POST_ID/title/",
]
AUDIO_URL = "https://soundcloud.com/artist/track"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Mock:
    def __init__(self, workdir: Path, **env: str) -> None:
        self.port = free_port()
        self.log = workdir / f"mock-{self.port}.jsonl"
        self.proc = subprocess.Popen(
            [sys.executable, str(MOCK), "--port", str(self.port)],
            env={**os.environ, "MOCK_LOG": str(self.log), **env},
            stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
        )
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=1)
            except urllib.error.HTTPError:
                return  # 404 from the mock: it's up
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("mock server did not start")

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}/api/v1"

    def entries(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines() if line]

    def stop(self) -> None:
        self.proc.terminate()
        self.proc.wait(timeout=5)


def run(cmd: list[str], cwd: Path, base: str, extra_env: dict | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "TUBEPULL_API_KEY": FAKE_KEY, "TUBEPULL_API_BASE": base,
           "TUBEPULL_POLL_INTERVAL": "0.1", **(extra_env or {})}
    return subprocess.run(cmd, check=False, cwd=cwd, env=env, capture_output=True, text=True, timeout=120)


def check(cond: bool, msg: str, out: str = "") -> None:
    if not cond:
        raise AssertionError(msg + ("\n--- output ---\n" + out if out else ""))


def go_binary(workdir: Path) -> str:
    target = workdir / "tubepull-go"
    subprocess.run(["go", "build", "-o", str(target), "."], cwd=EXAMPLES / "go", check=True)
    return str(target)


def commands(lang: str, workdir: Path) -> tuple[list[str], list[str]]:
    """Return (batch command prefix, audio command prefix) for a client."""
    if lang == "python":
        exe = [sys.executable, str(EXAMPLES / "python" / "tubepull_download.py")]
        return exe, exe + ["--format", "audio"]
    if lang == "node":
        exe = ["node", str(EXAMPLES / "node" / "dist" / "download.js")]
        return exe, exe + ["--format", "audio"]
    if lang == "php":
        exe = ["php", str(EXAMPLES / "php" / "download.php")]
        return exe, exe + ["--format=audio"]
    if lang == "go":
        exe = [go_binary(workdir)]
        return exe, exe + ["-format", "audio"]
    raise ValueError(lang)


def assert_batch(lang: str, workdir: Path) -> str:
    batch_cmd, audio_cmd = commands(lang, workdir)
    run_dir = workdir / lang
    run_dir.mkdir()

    mock = Mock(workdir, MOCK_CREDITS="3", MOCK_429_ONCE="1", MOCK_POLLS_TO_DONE="3")
    try:
        result = run(batch_cmd + BATCH, run_dir, mock.base)
        out = result.stdout + result.stderr
        entries = mock.entries()
    finally:
        mock.stop()

    check(result.returncode == 1, f"{lang}: expected exit 1, got {result.returncode}", out)
    for needle in ("rate_limited", "unsupported_platform", "private_video", "402 download_quota_exceeded"):
        check(needle in out, f"{lang}: output lacks {needle!r}", out)
    files = sorted((run_dir / "downloads").glob("*"))
    check(len(files) == 2 and all(f.suffix == ".mp4" for f in files), f"{lang}: expected 2 MP4s, got {files}", out)
    check(not list((run_dir / "downloads").glob("*.part")), f"{lang}: left a .part file", out)

    queued = [e for e in entries if e["path"] == "/api/v1/video/download"]
    check(len(queued) == 5, f"{lang}: expected 5 queue calls (Reddit skipped after 402), got {len(queued)}", out)
    fetches = [e for e in entries if e["path"].startswith("/files/")]
    check(len(fetches) == 2, f"{lang}: expected 2 file fetches, got {len(fetches)}", out)
    check(not any(e["has_auth"] for e in fetches), f"{lang}: sent the API key to the signed link", out)
    polls = [e for e in entries if e["path"] == "/api/v1/video/status"]

    # Audio: one URL, format=audio -> MP3, exit 0.
    audio_dir = workdir / f"{lang}-audio"
    audio_dir.mkdir()
    mock = Mock(workdir, MOCK_CREDITS="1", MOCK_429_ONCE="0")
    try:
        result = run(audio_cmd + [AUDIO_URL], audio_dir, mock.base)
    finally:
        mock.stop()
    out = result.stdout + result.stderr
    check(result.returncode == 0, f"{lang} audio: exit {result.returncode}", out)
    mp3s = list((audio_dir / "downloads").glob("*.mp3"))
    check(len(mp3s) == 1, f"{lang} audio: expected 1 MP3, got {mp3s}", out)

    return (f"batch: 2 MP4s saved, 429 retried, unsupported + private skipped, stopped on 402 "
            f"({len(queued)} queue calls, {len(polls)} status polls, {len(fetches)} unauthenticated file fetches); "
            f"audio: 1 MP3 saved")


def assert_curl(workdir: Path) -> str:
    script = str(EXAMPLES / "curl" / "download.sh")
    run_dir = workdir / "curl"
    run_dir.mkdir()
    mock = Mock(workdir, MOCK_CREDITS="2", MOCK_429_ONCE="1")
    try:
        ok = run([script, BATCH[3], "video", "720", "video.mp4"], run_dir, mock.base)
        audio = run([script, AUDIO_URL, "audio"], run_dir, mock.base)
        bad = run([script, BATCH[1]], run_dir, mock.base)
        quota = run([script, BATCH[0]], run_dir, mock.base)
        entries = mock.entries()
    finally:
        mock.stop()
    out = "\n".join(r.stdout + r.stderr for r in (ok, audio, bad, quota))
    check(ok.returncode == 0 and (run_dir / "video.mp4").stat().st_size > 0, "curl: video run failed", out)
    check("rate_limited" in ok.stderr, "curl: 429 was not retried", out)
    check(audio.returncode == 0 and len(list(run_dir.glob("*.mp3"))) == 1, "curl: audio run failed", out)
    check(bad.returncode == 1 and "unsupported_platform" in bad.stderr, "curl: unsupported URL not reported", out)
    check(quota.returncode == 1 and "download_quota_exceeded" in quota.stderr, "curl: 402 not reported", out)
    check(not any(e["has_auth"] for e in entries if e["path"].startswith("/files/")),
          "curl: sent the API key to the signed link", out)
    return "video (429 retried) and audio saved; unsupported_platform and 402 exit 1"


def assert_s3(workdir: Path) -> str:
    moto = shutil.which("moto_server")
    if not moto:
        return "SKIPPED (moto_server not installed)"
    import boto3  # installed alongside moto

    s3_port = free_port()
    moto_proc = subprocess.Popen([moto, "-p", str(s3_port)], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    mock = Mock(workdir, MOCK_CREDITS="1", MOCK_429_ONCE="0")
    aws_env = {"AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test", "AWS_REGION": "us-east-1",
               "AWS_ENDPOINT_URL": f"http://127.0.0.1:{s3_port}"}
    try:
        s3 = boto3.client("s3", endpoint_url=aws_env["AWS_ENDPOINT_URL"], region_name="us-east-1",
                          aws_access_key_id="test", aws_secret_access_key="test")
        for _ in range(50):
            try:
                s3.create_bucket(Bucket="media")
                break
            except Exception:  # noqa: BLE001 - moto still starting
                time.sleep(0.2)
        result = run(["node", str(EXAMPLES / "node" / "dist" / "s3-upload.js"), BATCH[0], "media", "videos/tiktok.mp4"],
                     workdir, mock.base, aws_env)
        out = result.stdout + result.stderr
        check(result.returncode == 0, f"s3: exit {result.returncode}", out)
        head = s3.head_object(Bucket="media", Key="videos/tiktok.mp4")
        check(head["ContentLength"] > 0 and head["ContentType"] == "video/mp4", f"s3: bad object {head}", out)
        return f"uploaded s3://media/videos/tiktok.mp4 ({head['ContentLength']:,} bytes, {head['ContentType']})"
    finally:
        mock.stop()
        moto_proc.terminate()
        moto_proc.wait(timeout=5)


def main(argv: list[str]) -> int:
    targets = argv or ["python", "node", "php", "go", "curl", "s3"]
    failed = False
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        for target in targets:
            try:
                if target == "curl":
                    summary = assert_curl(workdir)
                elif target == "s3":
                    summary = assert_s3(workdir)
                else:
                    summary = assert_batch(target, workdir)
                print(f"PASS {target}: {summary}")
            except Exception as exc:  # noqa: BLE001 - report and keep going
                failed = True
                print(f"FAIL {target}: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
