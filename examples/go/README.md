# Go example

[`main.go`](main.go) is a standard-library-only CLI (Go 1.22+). It queues each URL, polls `/video/status` with backoff, and streams the file from the signed link to disk, checking the size against `file_size_bytes`.

```bash
export TUBEPULL_API_KEY="tp_live_your_api_key_here"
go run . "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
go run . -format audio -out audio "https://soundcloud.com/artist/track"
```

Flags: `-format video|audio`, `-quality best|2160|1440|1080|720|480|360`, `-out DIR`. It retries `429` after `Retry-After`, skips `unsupported_platform` and failed jobs, stops the batch on `402`, and exits `1` if anything wasn't saved. API errors come back as `*APIError` with `HTTPStatus` and `Code`.
