"""Check a URL before spending a download credit, then show remaining credits.

GET /video/metadata uses the separate metadata allowance (50 calls a month on
the free Sandbox plan), so this script works without a paid plan.

Usage:
  export TUBEPULL_API_KEY="tp_live_..."
  python check_metadata.py URL
"""

import sys

from tubepull_download import TubePullError, call, make_session


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        sys.exit("usage: python check_metadata.py URL")

    session = make_session()
    try:
        meta = call(session, "GET", "/video/metadata", params={"url": argv[0]})
    except TubePullError as exc:
        print(f"not downloadable: {exc}")
        return 1

    print(f"{meta['platform']}: {meta['title']!r} ({meta['duration']}s, {meta['content_kind']})")
    options = [o["value"] for o in meta["quality_selector"]["options"]]
    print(f"quality options: {', '.join(options) or 'none'}")

    credits = call(session, "GET", "/credits")
    print(f"plan {credits['plan']}: {credits['downloads']['remaining']} downloads, "
          f"{credits['metadata']['remaining']} metadata calls left this period")
    return 0


if __name__ == "__main__":
    sys.exit(main())
