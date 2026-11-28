# Tests

- [`mock_server.py`](mock_server.py): a standard-library stand-in for `https://tubepull.com/api/v1`. It has the same response format, Bearer auth, queue/poll flow, signed file links, rate-limit headers and error codes, plus test hooks (`MOCK_CREDITS`, `MOCK_POLLS_TO_DONE`, `MOCK_429_ONCE`, `MOCK_LOG`). URLs containing `PRIVATE` finish as `failed` / `private_video`.
- [`run_examples.py`](run_examples.py): runs each example against a fresh mock and checks the full flow. The batch retries a `429`, skips an unsupported URL and a private video, stops on `402`, saves two MP4s, never sends the API key to the signed link, and leaves no `.part` files. An audio run saves an MP3, and the Node S3 example uploads to `moto_server`.

```bash
pip install requests "moto[server]"
(cd examples/node && npm ci && npm run build)
python tests/run_examples.py            # or: python tests/run_examples.py python node
```

Run the mock by itself with `python tests/mock_server.py --port 8787` and point any example at it with `TUBEPULL_API_BASE=http://127.0.0.1:8787/api/v1`. The mock accepts any key that matches `tp_live_` plus 32 hex characters.
