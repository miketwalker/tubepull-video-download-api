// CLI: download one or more URLs to ./downloads.
//
//   export TUBEPULL_API_KEY="tp_live_..."
//   npm run build
//   node dist/download.js URL [URL ...] [--format audio] [--quality 720] [--out downloads]
//
// Stops the batch on 402 (credits used up or overage cap reached), skips
// unsupported or failed URLs, and exits 1 if anything did not download.

import { parseArgs } from "node:util";
import { download, QUALITIES, TubePullError, type Format, type Quality } from "./tubepull.js";

const { values, positionals: urls } = parseArgs({
  allowPositionals: true,
  options: {
    format: { type: "string", default: "video" },
    quality: { type: "string", default: "best" },
    out: { type: "string", default: "downloads" },
  },
});

if (urls.length === 0 || !["video", "audio"].includes(values.format!) || !QUALITIES.includes(values.quality as Quality)) {
  console.error("usage: node dist/download.js URL [URL ...] [--format video|audio] [--quality best|2160|1440|1080|720|480|360] [--out DIR]");
  process.exit(2);
}

let failures = 0;
for (const url of urls) {
  try {
    await download(url, values.format as Format, values.quality as Quality, values.out);
  } catch (err) {
    failures++;
    if (err instanceof TubePullError && err.httpStatus === 402) {
      console.error(`out of credits or at your overage cap: ${err.message}`);
      break;
    }
    console.error(`skipped ${url}: ${(err as Error).message}`);
  }
}
process.exitCode = failures ? 1 : 0;
