# Python example

A `requests` client for the TubePull Developer API that queues a batch of URLs, polls with exponential backoff, streams each file to disk, and handles the errors you hit in production. It's the code from the [Python video download API tutorial](https://tubepull.com/blog/download-social-videos-python-rest-api), turned into a command-line tool.

```bash
pip install -r requirements.txt
export TUBEPULL_API_KEY="tp_live_your_api_key_here"

python tubepull_download.py \
  "https://www.tiktok.com/@scout2015/video/6718335390845095173" \
  "https://x.com/USER/status/TWEET_ID"

python tubepull_download.py --format audio --out audio "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
```

Options: `--format video|audio` (audio returns an MP3), `--quality best|2160|1440|1080|720|480|360`, `--out DIR` (default `downloads`). Files are saved as `<request_token>.mp4` or `.mp3`.

| Situation | Behaviour |
|---|---|
| `429 rate_limited` | Waits `Retry-After` seconds and retries |
| `502 enqueue_failed` | Retries with backoff |
| `400 unsupported_platform` / `invalid_request` | Skips that URL |
| Job `failed` (for example `private_video`) | Skips that URL |
| `402 download_quota_exceeded` / `hard_cap_reached` | Stops the batch |

The script exits `1` if any URL wasn't saved.

[`check_metadata.py`](check_metadata.py) checks a URL with `GET /video/metadata` (the free Sandbox includes 50 of these a month) and prints your remaining credits:

```bash
python check_metadata.py "https://www.instagram.com/reel/REEL_ID/"
```

Optional environment variables: `TUBEPULL_API_BASE` (defaults to `https://tubepull.com/api/v1`) and `TUBEPULL_POLL_INTERVAL` (first poll delay in seconds, default 5, doubling up to 60).
