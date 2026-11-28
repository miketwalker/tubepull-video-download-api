// Stream a finished download straight into S3 (or R2, B2, MinIO) without
// touching local disk. @aws-sdk/lib-storage turns a stream of unknown length
// into a multipart upload, so memory stays around partSize * queueSize.
//
//   export TUBEPULL_API_KEY="tp_live_..." AWS_REGION=us-east-1
//   npm run build
//   node dist/s3-upload.js URL BUCKET KEY
//
// For S3-compatible stores set AWS_ENDPOINT_URL (the SDK reads it).

import { S3Client } from "@aws-sdk/client-s3";
import { Upload } from "@aws-sdk/lib-storage";
import { Readable } from "node:stream";
import type { ReadableStream as WebReadableStream } from "node:stream/web";
import { queueDownload, waitForFile, type Format } from "./tubepull.js";

const s3 = new S3Client({
  region: process.env.AWS_REGION ?? "us-east-1",
  // Path-style addressing keeps MinIO and local test servers happy; harmless on AWS.
  forcePathStyle: Boolean(process.env.AWS_ENDPOINT_URL),
});

export async function downloadToS3(url: string, bucket: string, key: string, format: Format = "video") {
  const job = await waitForFile(await queueDownload(url, format));
  // The link is pre-signed: no Authorization header.
  const res = await fetch(job.download_url);
  if (!res.ok || !res.body) throw new Error(`File fetch failed: HTTP ${res.status}`);

  const upload = new Upload({
    client: s3,
    params: {
      Bucket: bucket,
      Key: key,
      Body: Readable.fromWeb(res.body as WebReadableStream),
      ContentType: job.file_mime ?? "application/octet-stream",
    },
    partSize: 8 * 1024 * 1024,
    queueSize: 4,
  });
  await upload.done();
  return { location: `s3://${bucket}/${key}`, bytes: job.file_size_bytes };
}

const [url, bucket, key] = process.argv.slice(2);
if (!url || !bucket || !key) {
  console.error("usage: node dist/s3-upload.js URL BUCKET KEY");
  process.exit(2);
}
const { location, bytes } = await downloadToS3(url, bucket, key);
console.log(`uploaded ${location} (${bytes.toLocaleString("en-US")} bytes)`);
