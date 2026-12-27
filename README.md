# TubePull Video Download API: examples

The [TubePull Developer API](https://tubepull.com/developers) turns a YouTube, TikTok, Instagram, X, Twitch, Facebook, Vimeo or SoundCloud URL into a finished MP4 or MP3 on a signed download link. You send a URL, poll the job, and get the file. You don't run yt-dlp, FFmpeg or proxies yourself.

This repo has runnable examples in **curl, Python, Node.js/TypeScript, PHP and Go**, a copy of the **OpenAPI 3.1 spec**, a **Postman collection**, and a mock server that CI uses to test every example end to end.

```text
POST /video/download  ->  202 { request_token }
GET  /video/status    ->  queued | claimed | running | done | failed
done                  ->  download_url (signed, expires in 1 hour)  ->  GET the file
```

## Quickstart

1. Create an account and an API key at [tubepull.com/developers](https://tubepull.com/developers). Keys look like `tp_live_` followed by 32 hex characters.
2. Export the key. Keep it out of source code and out of public repos.

   ```bash
   export TUBEPULL_API_KEY="tp_live_your_api_key_here"
   ```

3. Queue a download, poll it, and fetch the file:

   ```bash
   # 1. Queue (202 Accepted, returns data.request_token)
   curl -X POST "https://tubepull.com/api/v1/video/download" \
     -H "Authorization: Bearer $TUBEPULL_API_KEY" \
     -H "Content-Type: application/json" \
     -d '{"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "format": "video", "quality": "1080"}'

   # 2. Poll until data.status is "done", then read data.download_url
   curl "https://tubepull.com/api/v1/video/status?token=REQUEST_TOKEN" \
     -H "Authorization: Bearer $TUBEPULL_API_KEY"

   # 3. Fetch the finished file from the signed link (no API key needed)
   curl -L -o video.mp4 "DOWNLOAD_URL"
   ```

The free **Sandbox** plan includes 3 one-time trial downloads (once your email is verified) and 50 metadata calls a month, no card required. Monthly downloads start on the Dev 100 plan. See [Pricing](#pricing).

## Examples

| Folder | What it shows |
|---|---|
| [`examples/curl`](examples/curl) | Shell script: queue, poll with backoff, retry `429`, save the file (curl + jq) |
| [`examples/python`](examples/python) | `requests`: batch downloads, backoff, streaming to disk, `402`/`429`/`unsupported_platform` handling, metadata check |
| [`examples/node`](examples/node) | TypeScript with built-in `fetch`: typed client, polling with jitter, streaming to disk, streaming into S3 |
| [`examples/php`](examples/php) | PHP 8.1+ with ext-curl: the same flow as a command-line script |
| [`examples/go`](examples/go) | Go standard library only: the same flow as a small CLI |

If you'd rather use a client library, see the official [Python SDK on PyPI](https://pypi.org/project/tubepull/) ([source](https://github.com/miketwalker/tubepull-python)) and [Node.js/TypeScript SDK on npm](https://www.npmjs.com/package/tubepull-api) ([source](https://github.com/miketwalker/tubepull-node)).

```bash
pip install tubepull        # Python 3.10+ (PyPI)
npm install tubepull-api    # Node.js 18+ (npm)
```

Every example reads `TUBEPULL_API_KEY` from the environment. `TUBEPULL_API_BASE` and `TUBEPULL_POLL_INTERVAL` are optional and are mainly used to point the examples at the mock server in [`tests/`](tests).

## Supported platforms

The API accepts public URLs from YouTube, TikTok, Facebook, Instagram, SoundCloud, Vimeo, Twitter / X, Dailymotion, Bandcamp, Mixcloud, Twitch, Pinterest and Streamable. The platform guides list accepted URL formats, quirks and sample responses:

- [YouTube download API](https://tubepull.com/developers/youtube-download-api): watch, Shorts, live and youtu.be links; MP4 up to 4K or MP3.
- [TikTok download API](https://tubepull.com/developers/tiktok-download-api): MP4 without the overlay, MP3 sounds, short links.
- [Instagram download API](https://tubepull.com/developers/instagram-download-api): Reels, posts and carousels. Stories and highlights need a one-time account link.
- [Twitter / X video download API](https://tubepull.com/developers/twitter-video-download-api): x.com, twitter.com and t.co links, with audio.
- [Twitch download API](https://tubepull.com/developers/twitch-download-api): past broadcasts and clips to MP4 or MP3.
- [Facebook video download API](https://tubepull.com/developers/facebook-video-download-api): Reels, Watch, fb.watch and share links to MP4.
- [Audio extraction API](https://tubepull.com/developers/audio-extraction-api): any supported link to MP3, for Whisper and speech-to-text.

## Endpoints

Base URL: `https://tubepull.com/api/v1`. Every request needs `Authorization: Bearer tp_live_...`.

| Method | Path | What it does | Cost |
|---|---|---|---|
| `GET` | `/video/metadata?url=` | Title, duration, thumbnail, `content_kind` and the quality ladder for a URL | 1 metadata credit |
| `POST` | `/video/download` | Queue a job. Body: `url` (required), `format` (`video` or `audio`, default `video`), `quality` (`best`, `2160`, `1440`, `1080`, `720`, `480`, `360`, default `best`) | 1 download credit |
| `GET` | `/video/status?token=` | Poll a job; returns `download_url` when `status` is `done` | Free (counts toward the hourly limit) |
| `GET` | `/credits` | Plan, allowances, usage, overage and billing period | Free |
| `POST` | `/auth/key` | Create another API key (returned once) | Free |

`format: "audio"` returns an MP3. Unknown `format` or `quality` values fall back to `video` and `best`. Full request and response schemas are in the [API reference](https://tubepull.com/developers/docs) and the [OpenAPI spec](https://tubepull.com/developers/openapi.json).

## How a download works

1. **Queue.** `POST /video/download` returns `202 Accepted`:

   ```json
   {
     "success": true,
     "data": {
       "request_token": "9f8c1a2b3d4e5f60718293a4b5c6d7e8",
       "status": "queued",
       "platform": "youtube",
       "video_id": "dQw4w9WgXcQ",
       "format": "video",
       "quality": "1080",
       "overage": false
     }
   }
   ```

2. **Poll.** `GET /video/status?token=...` returns `queued`, `claimed` or `running` while the job runs. Back off between polls: every poll counts toward your hourly limit. The examples start at 5 seconds and double up to 60.
3. **Fetch.** When `status` is `done`, the response includes the signed link:

   ```json
   {
     "success": true,
     "data": {
       "status": "done",
       "request_token": "9f8c1a2b3d4e5f60718293a4b5c6d7e8",
       "video_id": "dQw4w9WgXcQ",
       "download_url": "https://dl.tubepull.com/d/...",
       "expires_in": 3600,
       "file_size_bytes": 41884320,
       "file_mime": "video/mp4"
     }
   }
   ```

   The `download_url` is pre-signed and expires after `expires_in` seconds (1 hour). Fetch it without your API key. If it expires, poll `/video/status` again with the same token to get a fresh link.

A job that can't finish still returns `200`, with `status: "failed"`, an `error` bucket (for example `private_video`) and a `message`. Treat it as final for that URL.

## Errors and rate limits

Errors use one envelope: `{"success": false, "error": {"code": "...", "message": "..."}}`.

| HTTP | Code | What to do |
|---|---|---|
| 400 | `invalid_request`, `unsupported_platform` | Fix or skip the URL. No credit is spent. |
| 401 | `unauthorized` | Check the `Authorization: Bearer` header. |
| 402 | `download_quota_exceeded`, `hard_cap_reached`, `metadata_quota_exceeded` | Allowance used up or overage cap reached. Stop the batch; don't retry. |
| 404 | `not_found` | Unknown token, or a token from another account. |
| 405 | `method_not_allowed` | Wrong HTTP method; the `Allow` header names the right one. |
| 429 | `rate_limited` | Wait `Retry-After` seconds, then retry. |
| 451 | `content_blocked_dmca` | The URL is blocked after a copyright takedown. Don't retry. |
| 502 | `enqueue_failed`, `metadata_unavailable`, `key_create_failed` | Transient. Retry with backoff. |
| 502 | `delivery_failed` | The file is gone. Queue a new download. |

Rate limits are per key, over a rolling hour, and every request counts, including status polls. Each response carries `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset` and `X-Credits-Remaining`.

## Pricing

| Plan | Price | Downloads / month | Metadata calls / month | Requests / hour | Overage |
|---|---|---|---|---|---|
| Sandbox | Free | 3, one time | 50 | 10 | None (hard stop) |
| Dev 100 | $19/mo | 100 | 500 | 30 | $0.25 / download |
| Studio 500 | $59/mo | 500 | 2,500 | 60 | $0.18 / download |
| Scale 2000 | $149/mo | 2,000 | 10,000 | 120 | $0.12 / download |
| Enterprise | Contact sales | Custom | Custom | Custom | Custom |

Credits reset each billing period and don't roll over. On paid plans, downloads past the allowance are billed as overage unless you set a monthly overage cap, after which the API returns `402 hard_cap_reached`. Current prices are on the [Developer API pricing page](https://tubepull.com/developers#pricing).

## FAQ

**Does the API return the actual file or just a stream URL?**
The actual file. TubePull fetches the media, merges video and audio where the platform stores them separately, and stores the finished MP4 or MP3. You get a signed link to that file.

**Can I get MP3 audio only?**
Yes. Send `"format": "audio"` to get an MP3. That's useful for transcription pipelines; see the [audio extraction API](https://tubepull.com/developers/audio-extraction-api).

**How long do download links last?**
One hour (`expires_in: 3600`). Poll `/video/status` with the same token for a fresh link. If the file has been cleaned up, you get `502 delivery_failed` and need to queue a new download.

**How do I check a URL without spending a download credit?**
Call `GET /video/metadata?url=...`. It uses the separate metadata allowance and tells you the platform, `content_kind` (video, reel, image, carousel, story, highlight, audio) and available qualities. See [`examples/python/check_metadata.py`](examples/python/check_metadata.py).

**Is this yt-dlp as a service?**
It solves the same problem without the upkeep: TubePull runs the workers, the proxy layer and FFmpeg merging. The guide to [using yt-dlp as an API](https://tubepull.com/blog/yt-dlp-as-an-api-self-hosted-vs-managed) compares self-hosting with a managed API.

**Is there an SDK?**
Yes. There are official SDKs for [Python](https://github.com/miketwalker/tubepull-python) and [Node.js/TypeScript](https://github.com/miketwalker/tubepull-node), each with typed responses, polling with backoff and `Retry-After` handling. The examples here use plain HTTP, so you can copy them into any project or port them to another language. For generated clients, use the [OpenAPI spec](openapi/openapi.json).

## Acceptable use

Only download content you own, have permission or a licence to use, or that is in the public domain, and follow each platform's terms. The API doesn't bypass private access, DRM or other access controls. Use of the API is governed by [Section 8 of the TubePull Terms](https://tubepull.com/legal/terms#developer-api), and the acceptable-use and copyright rules in those Terms apply to every request. Keep your API key confidential: don't put it in client-side code or public repositories.

## More resources

- [Developer portal](https://tubepull.com/developers): plans, keys and the platform guides
- [API reference](https://tubepull.com/developers/docs)
- [OpenAPI 3.1 spec](https://tubepull.com/developers/openapi.json) (copy in [`openapi/`](openapi))
- [Postman collection](postman), also in the public [TubePull Developer API Postman workspace](https://www.postman.com/tubepull/tubepull-developer-api/overview)
- [TubePull on RapidAPI Hub](https://rapidapi.com/tubepull-tubepull-default/api/tubepull-video-download), if you'd rather subscribe and pay through RapidAPI
- [TubePull Actor on Apify Store](https://apify.com/tubepull/video-downloader), if you'd rather run pay-per-event on Apify
- SDKs: [`tubepull` on PyPI](https://pypi.org/project/tubepull/) ([source](https://github.com/miketwalker/tubepull-python)) and [`tubepull-api` on npm](https://www.npmjs.com/package/tubepull-api) ([source](https://github.com/miketwalker/tubepull-node))
- Tutorial: [Python video download API over REST](https://tubepull.com/blog/download-social-videos-python-rest-api)
- Tutorial: [Node.js video download API in TypeScript](https://tubepull.com/blog/download-social-videos-nodejs-typescript-api)
- [What to build with a video download API: 6 production use cases](https://tubepull.com/blog/video-download-api-use-cases-for-developers)
- [Best video download APIs in 2026, compared](https://tubepull.com/blog/best-video-download-apis-compared-2026)

## Testing the examples

[`tests/mock_server.py`](tests/mock_server.py) is a stand-in for the v1 API, with the same response format, auth, status flow, signed links and error codes. [`tests/run_examples.py`](tests/run_examples.py) runs every example against it: a batch that retries a `429`, skips an unsupported URL and a private video, stops on `402`, and saves the files, plus an audio run and an S3 upload. CI runs it on every push.

```bash
pip install requests "moto[server]"
(cd examples/node && npm ci && npm run build)
python tests/run_examples.py
```

## License

[MIT](LICENSE). The examples are free to copy into your own projects.
