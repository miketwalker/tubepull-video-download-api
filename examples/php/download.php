<?php
/**
 * Download videos or MP3s with the TubePull Developer API (PHP 8.1+, ext-curl).
 *
 * Queues each URL with POST /video/download, polls GET /video/status with
 * backoff, then streams the signed download_url to disk.
 *
 *   export TUBEPULL_API_KEY="tp_live_..."
 *   php download.php [--format=audio] [--quality=720] [--out=downloads] URL [URL ...]
 *
 * Options go before the URLs (PHP getopt stops at the first positional).
 *
 * Stops the batch on 402, retries 429 after Retry-After, skips unsupported or
 * failed URLs, and exits 1 if anything did not download.
 */

declare(strict_types=1);

const QUALITIES = ['best', '2160', '1440', '1080', '720', '480', '360'];
const EXTENSIONS = ['video/mp4' => '.mp4', 'audio/mpeg' => '.mp3', 'audio/mp4' => '.m4a'];

final class TubePullError extends RuntimeException
{
    public function __construct(public readonly int $httpStatus, public readonly string $errorCode, string $message)
    {
        parent::__construct("{$httpStatus} {$errorCode}: {$message}");
    }
}

final class TubePull
{
    private string $base;
    private string $key;
    private float $pollInterval;

    public function __construct()
    {
        $key = getenv('TUBEPULL_API_KEY');
        if ($key === false || $key === '') {
            fwrite(STDERR, "Set TUBEPULL_API_KEY (get a key at https://tubepull.com/developers)\n");
            exit(2);
        }
        $this->key = $key;
        $this->base = rtrim(getenv('TUBEPULL_API_BASE') ?: 'https://tubepull.com/api/v1', '/');
        // First poll delay in seconds; doubles up to 60. Every poll counts toward the hourly limit.
        $this->pollInterval = (float)(getenv('TUBEPULL_POLL_INTERVAL') ?: 5);
    }

    /** Send one API request, unwrap the envelope, retry 429 and enqueue_failed. */
    public function call(string $method, string $path, ?array $json = null, array $query = [], int $maxRetries = 4): array
    {
        $url = $this->base . $path . ($query ? '?' . http_build_query($query) : '');
        for ($attempt = 0; ; $attempt++) {
            $headers = [];
            $ch = curl_init($url);
            curl_setopt_array($ch, [
                CURLOPT_CUSTOMREQUEST  => $method,
                CURLOPT_RETURNTRANSFER => true,
                CURLOPT_TIMEOUT        => 30,
                CURLOPT_HTTPHEADER     => ['Authorization: Bearer ' . $this->key, 'Content-Type: application/json'],
                CURLOPT_HEADERFUNCTION => static function ($ch, string $line) use (&$headers): int {
                    $parts = explode(':', $line, 2);
                    if (count($parts) === 2) {
                        $headers[strtolower(trim($parts[0]))] = trim($parts[1]);
                    }
                    return strlen($line);
                },
            ]);
            if ($json !== null) {
                curl_setopt($ch, CURLOPT_POSTFIELDS, json_encode($json, JSON_UNESCAPED_SLASHES));
            }
            $raw = curl_exec($ch);
            $status = (int)curl_getinfo($ch, CURLINFO_RESPONSE_CODE);
            $curlError = curl_error($ch);

            $body = is_string($raw) ? json_decode($raw, true) : null;
            if (!is_array($body)) {
                $body = ['success' => false, 'error' => ['code' => 'bad_gateway', 'message' => $curlError ?: substr((string)$raw, 0, 200)]];
            }
            if (!empty($body['success'])) {
                return $body['data'];
            }

            $code = (string)($body['error']['code'] ?? 'unknown');
            $retryable = $status === 429 || in_array($code, ['enqueue_failed', 'bad_gateway'], true);
            if ($retryable && $attempt < $maxRetries) {
                $wait = (int)($headers['retry-after'] ?? 5 * 2 ** $attempt);
                echo "  {$code}: waiting {$wait}s before retry\n";
                sleep($wait);
                continue;
            }
            throw new TubePullError($status, $code, (string)($body['error']['message'] ?? ''));
        }
    }

    public function queueDownload(string $url, string $format = 'video', string $quality = 'best'): string
    {
        $data = $this->call('POST', '/video/download', ['url' => $url, 'format' => $format, 'quality' => $quality]);
        return $data['request_token'];
    }

    public function waitForFile(string $token, int $timeout = 900): array
    {
        $delay = $this->pollInterval;
        $deadline = time() + $timeout;
        while (time() < $deadline) {
            $data = $this->call('GET', '/video/status', null, ['token' => $token]);
            if ($data['status'] === 'done') {
                return $data;
            }
            if ($data['status'] === 'failed') {
                throw new TubePullError(200, (string)($data['error'] ?? 'failed'), (string)($data['message'] ?? ''));
            }
            usleep((int)($delay * 1_000_000));
            $delay = min($delay * 2, 60);
        }
        throw new RuntimeException("job {$token} still running after {$timeout}s");
    }

    /** Stream the signed link to disk. The link is pre-signed: send no auth header. */
    public function saveFile(array $job, string $dir = 'downloads'): string
    {
        if (!is_dir($dir) && !mkdir($dir, 0777, true) && !is_dir($dir)) {
            throw new RuntimeException("cannot create {$dir}");
        }
        $target = $dir . '/' . $job['request_token'] . (EXTENSIONS[$job['file_mime'] ?? ''] ?? '.bin');
        $partial = $target . '.part';

        $fh = fopen($partial, 'wb');
        $ch = curl_init($job['download_url']);
        curl_setopt_array($ch, [CURLOPT_FILE => $fh, CURLOPT_FOLLOWLOCATION => true, CURLOPT_FAILONERROR => true, CURLOPT_TIMEOUT => 600]);
        $ok = curl_exec($ch);
        $error = curl_error($ch);
        fclose($fh);
        if ($ok === false) {
            @unlink($partial);
            throw new RuntimeException("file fetch failed: {$error}");
        }

        $expected = (int)($job['file_size_bytes'] ?? 0);
        clearstatcache(true, $partial);
        if ($expected > 0 && filesize($partial) !== $expected) {
            unlink($partial);
            throw new RuntimeException('size mismatch for ' . basename($target));
        }
        rename($partial, $target);
        return $target;
    }

    public function download(string $url, string $format, string $quality, string $dir): string
    {
        $token = $this->queueDownload($url, $format, $quality);
        echo "queued {$url} -> {$token}\n";
        $job = $this->waitForFile($token);
        $path = $this->saveFile($job, $dir);
        echo "saved {$path} (" . number_format((int)$job['file_size_bytes']) . " bytes)\n";
        return $path;
    }
}

$opts = getopt('', ['format:', 'quality:', 'out:'], $restIndex);
$urls = array_slice($argv, $restIndex);
$format = (string)($opts['format'] ?? 'video');
$quality = (string)($opts['quality'] ?? 'best');
$out = (string)($opts['out'] ?? 'downloads');

if ($urls === [] || !in_array($format, ['video', 'audio'], true) || !in_array($quality, QUALITIES, true)) {
    fwrite(STDERR, "usage: php download.php [--format=video|audio] [--quality=best|2160|1440|1080|720|480|360] [--out=DIR] URL [URL ...]\n");
    exit(2);
}

$client = new TubePull();
$failures = 0;
foreach ($urls as $url) {
    try {
        $client->download($url, $format, $quality, $out);
    } catch (TubePullError $e) {
        $failures++;
        if ($e->httpStatus === 402) {
            echo "out of credits or at your overage cap: {$e->getMessage()}\n";
            break;
        }
        echo "skipped {$url}: {$e->getMessage()}\n";
    } catch (RuntimeException $e) {
        $failures++;
        echo "skipped {$url}: {$e->getMessage()}\n";
    }
}
exit($failures > 0 ? 1 : 0);
