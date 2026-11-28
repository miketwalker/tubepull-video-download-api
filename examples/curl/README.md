# curl example

[`download.sh`](download.sh) queues a download, polls `/video/status` with backoff (retrying `429` after `Retry-After`), and saves the file from the signed link. It needs `bash`, `curl` and `jq`.

```bash
export TUBEPULL_API_KEY="tp_live_your_api_key_here"
./download.sh "https://www.youtube.com/watch?v=dQw4w9WgXcQ" video 1080 video.mp4
./download.sh "https://soundcloud.com/artist/track" audio          # saves <token>.mp3
```

Arguments: `URL [video|audio] [best|2160|1440|1080|720|480|360] [OUTPUT_FILE]`. Exit codes: `0` saved, `1` API or job error (for example `unsupported_platform` or `402`), `2` usage.

The same three calls by hand:

```bash
# Check a URL first (uses the metadata allowance, which the free Sandbox includes)
curl "https://tubepull.com/api/v1/video/metadata?url=https://www.tiktok.com/@scout2015/video/6718335390845095173" \
  -H "Authorization: Bearer $TUBEPULL_API_KEY"

# Queue, poll, fetch
curl -X POST "https://tubepull.com/api/v1/video/download" \
  -H "Authorization: Bearer $TUBEPULL_API_KEY" -H "Content-Type: application/json" \
  -d '{"url": "https://www.tiktok.com/@scout2015/video/6718335390845095173", "format": "video"}'
curl "https://tubepull.com/api/v1/video/status?token=REQUEST_TOKEN" -H "Authorization: Bearer $TUBEPULL_API_KEY"
curl -L -o tiktok.mp4 "DOWNLOAD_URL"

# Remaining credits
curl "https://tubepull.com/api/v1/credits" -H "Authorization: Bearer $TUBEPULL_API_KEY"
```

The `download_url` is pre-signed and valid for one hour, so don't send your API key to it.
