#!/usr/bin/env bash
# Queue a TubePull download, poll until it's done, and save the file.
# Needs curl and jq.
#
#   export TUBEPULL_API_KEY="tp_live_..."
#   ./download.sh URL [video|audio] [best|2160|1440|1080|720|480|360] [OUTPUT_FILE]
#
# Exit codes: 0 saved, 1 API or job error, 2 usage.
set -euo pipefail

API="${TUBEPULL_API_BASE:-https://tubepull.com/api/v1}"
POLL="${TUBEPULL_POLL_INTERVAL:-5}"   # first poll delay in seconds; doubles up to 60

URL="${1:-}"
FORMAT="${2:-video}"
QUALITY="${3:-best}"
OUT="${4:-}"

if [[ -z "$URL" ]]; then
  echo "usage: $0 URL [video|audio] [best|2160|1440|1080|720|480|360] [OUTPUT_FILE]" >&2
  exit 2
fi
if [[ -z "${TUBEPULL_API_KEY:-}" ]]; then
  echo "Set TUBEPULL_API_KEY (get a key at https://tubepull.com/developers)" >&2
  exit 2
fi

AUTH="Authorization: Bearer ${TUBEPULL_API_KEY}"
HEADERS="$(mktemp)"
trap 'rm -f "$HEADERS"' EXIT

# api METHOD PATH [JSON_BODY] -> prints the response body; retries 429 using Retry-After.
api() {
  local method="$1" path="$2" body="${3:-}" status resp wait
  for attempt in 0 1 2 3 4; do
    if [[ -n "$body" ]]; then
      resp="$(curl -sS -X "$method" "$API$path" -H "$AUTH" -H "Content-Type: application/json" \
        -d "$body" -D "$HEADERS" -w '\n%{http_code}')"
    else
      resp="$(curl -sS -X "$method" "$API$path" -H "$AUTH" -D "$HEADERS" -w '\n%{http_code}')"
    fi
    status="${resp##*$'\n'}"
    resp="${resp%$'\n'*}"
    if [[ "$status" == 429 && "$attempt" -lt 4 ]]; then
      wait="$(awk 'tolower($1)=="retry-after:" {print $2+0}' "$HEADERS")"
      wait="${wait:-$((5 * 2 ** attempt))}"
      echo "  rate_limited: waiting ${wait}s" >&2
      sleep "$wait"
      continue
    fi
    if [[ "$(jq -r '.success' <<<"$resp")" != "true" ]]; then
      echo "error $status $(jq -r '.error.code + ": " + .error.message' <<<"$resp")" >&2
      return 1
    fi
    jq -c '.data' <<<"$resp"
    return 0
  done
}

# 1. Queue the download (202 Accepted, returns a request_token).
BODY="$(jq -nc --arg url "$URL" --arg format "$FORMAT" --arg quality "$QUALITY" \
  '{url: $url, format: $format, quality: $quality}')"
TOKEN="$(api POST /video/download "$BODY" | jq -r '.request_token')"
echo "queued $URL -> $TOKEN"

# 2. Poll /video/status with backoff until done or failed.
DELAY="$POLL"
while :; do
  JOB="$(api GET "/video/status?token=$TOKEN")"
  STATUS="$(jq -r '.status' <<<"$JOB")"
  case "$STATUS" in
    done) break ;;
    failed) echo "failed: $(jq -r '.error + ": " + .message' <<<"$JOB")" >&2; exit 1 ;;
  esac
  sleep "$DELAY"
  DELAY="$(awk -v d="$DELAY" 'BEGIN { d *= 2; print (d > 60 ? 60 : d) }')"
done

# 3. Fetch the file from the signed link (valid for expires_in seconds, 1 hour).
#    The link is pre-signed: do not send the API key to it.
if [[ -z "$OUT" ]]; then
  case "$(jq -r '.file_mime // ""' <<<"$JOB")" in
    audio/mpeg) OUT="$TOKEN.mp3" ;;
    video/mp4) OUT="$TOKEN.mp4" ;;
    *) OUT="$TOKEN.bin" ;;
  esac
fi
curl -sSfL -o "$OUT" "$(jq -r '.download_url' <<<"$JOB")"
echo "saved $OUT ($(jq -r '.file_size_bytes' <<<"$JOB") bytes)"
