// Minimal typed client for the TubePull Developer API v1 (Node.js 20+, built-in fetch).
//
// queueDownload() -> waitForFile() -> saveToDisk(): POST /video/download,
// poll GET /video/status with exponential backoff and jitter, then stream the
// signed download_url to a file. Retries 429 (Retry-After) and enqueue_failed;
// everything else is thrown as a TubePullError with the HTTP status and code.

import { createWriteStream } from "node:fs";
import { mkdir, rename, stat, unlink } from "node:fs/promises";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import type { ReadableStream as WebReadableStream } from "node:stream/web";
import { setTimeout as sleep } from "node:timers/promises";

const API_BASE = process.env.TUBEPULL_API_BASE ?? "https://tubepull.com/api/v1";
// First poll delay in seconds; doubles up to 60. Every poll counts toward the hourly limit.
const POLL_INTERVAL_MS = Number(process.env.TUBEPULL_POLL_INTERVAL ?? "5") * 1000;

export type Format = "video" | "audio";
export type Quality = "best" | "2160" | "1440" | "1080" | "720" | "480" | "360";
export const QUALITIES: readonly Quality[] = ["best", "2160", "1440", "1080", "720", "480", "360"];

export interface QueuedJob {
  request_token: string;
  status: "queued";
  platform: string;
  video_id: string | null;
  format: Format;
  quality: Quality;
  overage: boolean;
}

export type DoneJob = {
  status: "done";
  request_token: string;
  video_id: string | null;
  download_url: string;
  expires_in: number;
  file_size_bytes: number;
  file_mime: string | null;
};

export type JobStatus =
  | { status: "queued" | "claimed" | "running"; request_token: string; video_id: string | null }
  | DoneJob
  | { status: "failed"; request_token: string; video_id: string | null; error: string; message: string };

type Envelope<T> =
  | { success: true; data: T }
  | { success: false; error: { code: string; message: string } };

export class TubePullError extends Error {
  constructor(public httpStatus: number, public code: string, message: string) {
    super(`${httpStatus} ${code}: ${message}`);
  }
}

function apiKey(): string {
  const key = process.env.TUBEPULL_API_KEY;
  if (!key) throw new Error("Set TUBEPULL_API_KEY (get a key at https://tubepull.com/developers)");
  return key;
}

export async function call<T>(path: string, init: RequestInit = {}, maxRetries = 4): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    const res = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: {
        Authorization: `Bearer ${apiKey()}`,
        "Content-Type": "application/json",
        ...init.headers,
      },
      signal: AbortSignal.timeout(30_000),
    });

    let body: Envelope<T>;
    try {
      body = (await res.json()) as Envelope<T>;
    } catch {
      body = { success: false, error: { code: "bad_gateway", message: res.statusText } };
    }
    if (body.success) return body.data;

    const { code, message } = body.error;
    const retryable = res.status === 429 || code === "enqueue_failed" || code === "bad_gateway";
    if (retryable && attempt < maxRetries) {
      const retryAfter = Number(res.headers.get("Retry-After"));
      const waitMs = (retryAfter > 0 ? retryAfter : 5 * 2 ** attempt) * 1000;
      console.warn(`  ${code}: retrying in ${waitMs / 1000}s`);
      await sleep(waitMs);
      continue;
    }
    throw new TubePullError(res.status, code, message);
  }
}

export async function queueDownload(url: string, format: Format = "video", quality: Quality = "best") {
  const job = await call<QueuedJob>("/video/download", {
    method: "POST",
    body: JSON.stringify({ url, format, quality }),
  });
  return job.request_token;
}

export async function waitForFile(token: string, timeoutMs = 15 * 60_000): Promise<DoneJob> {
  const deadline = Date.now() + timeoutMs;
  let delay = POLL_INTERVAL_MS;
  while (Date.now() < deadline) {
    const job = await call<JobStatus>(`/video/status?token=${encodeURIComponent(token)}`);
    if (job.status === "done") return job;
    if (job.status === "failed") throw new TubePullError(200, job.error, job.message);
    // Jitter so a batch of workers doesn't poll in lockstep.
    await sleep(delay + Math.random() * Math.min(1_000, delay));
    delay = Math.min(delay * 2, 60_000);
  }
  throw new Error(`Job ${token} still running after ${timeoutMs / 1000}s`);
}

const EXTENSIONS: Record<string, string> = {
  "video/mp4": ".mp4",
  "audio/mpeg": ".mp3",
  "audio/mp4": ".m4a",
};

export async function saveToDisk(job: DoneJob, dir = "downloads"): Promise<string> {
  await mkdir(dir, { recursive: true });
  const target = `${dir}/${job.request_token}${EXTENSIONS[job.file_mime ?? ""] ?? ".bin"}`;
  const partial = `${target}.part`;

  // The link is pre-signed: no Authorization header.
  const res = await fetch(job.download_url);
  if (!res.ok || !res.body) throw new Error(`File fetch failed: HTTP ${res.status}`);
  await pipeline(Readable.fromWeb(res.body as WebReadableStream), createWriteStream(partial));

  const { size } = await stat(partial);
  if (job.file_size_bytes && size !== job.file_size_bytes) {
    await unlink(partial);
    throw new Error(`Size mismatch: got ${size}, expected ${job.file_size_bytes}`);
  }
  await rename(partial, target);
  return target;
}

export async function download(url: string, format: Format = "video", quality: Quality = "best", dir = "downloads") {
  const token = await queueDownload(url, format, quality);
  console.log(`queued ${url} -> ${token}`);
  const job = await waitForFile(token);
  const path = await saveToDisk(job, dir);
  console.log(`saved ${path} (${job.file_size_bytes.toLocaleString("en-US")} bytes)`);
  return path;
}
