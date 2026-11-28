# Node.js and TypeScript example

A typed client using Node's built-in `fetch`, with no HTTP library. It's the code from the [Node.js video download API tutorial](https://tubepull.com/blog/download-social-videos-nodejs-typescript-api).

- [`src/tubepull.ts`](src/tubepull.ts): `queueDownload()`, `waitForFile()` (exponential backoff with jitter), `saveToDisk()` (streams to a `.part` file and checks the size), and `call()`, which retries `429` and `enqueue_failed` and throws `TubePullError` for everything else.
- [`src/download.ts`](src/download.ts): a command-line batch downloader.
- [`src/s3-upload.ts`](src/s3-upload.ts): streams the finished file into S3 with a multipart upload, without using local disk. It also works with Cloudflare R2, Backblaze B2 or MinIO through `AWS_ENDPOINT_URL`.

Requires Node.js 20 or newer. Use Node 22 for the S3 example, because upcoming AWS SDK releases will require it.

```bash
npm ci
npm run build
export TUBEPULL_API_KEY="tp_live_your_api_key_here"

node dist/download.js "https://www.tiktok.com/@scout2015/video/6718335390845095173" --quality 1080
node dist/download.js --format audio "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

export AWS_REGION=us-east-1   # plus your usual AWS credentials
node dist/s3-upload.js "https://clips.twitch.tv/AwesomeClipSlug" my-bucket clips/clip.mp4
```

The batch downloader stops on `402` (credits used up or overage cap reached), skips unsupported or failed URLs, and exits `1` if anything wasn't saved. `npm run typecheck` runs `tsc --noEmit`.

Optional environment variables: `TUBEPULL_API_BASE` and `TUBEPULL_POLL_INTERVAL` (first poll delay in seconds, default 5).
