# PHP example

[`download.php`](download.php) is a single-file PHP 8.1+ script using ext-curl. It queues each URL, polls `/video/status` with backoff, and streams the file from the signed link to disk.

```bash
export TUBEPULL_API_KEY="tp_live_your_api_key_here"
php download.php "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
php download.php --format=audio --quality=best --out=audio "https://soundcloud.com/artist/track"
```

Put options before the URLs, because PHP's `getopt` stops at the first positional argument. It retries `429` after `Retry-After`, skips `unsupported_platform` and failed jobs, stops the batch on `402`, and exits `1` if anything wasn't saved.

The `TubePull` class (`call()`, `queueDownload()`, `waitForFile()`, `saveFile()`) is easy to lift into a Laravel or Symfony service.
