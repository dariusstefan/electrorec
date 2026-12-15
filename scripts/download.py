"""Download the Amazon Reviews 2023 Electronics files.

Full files are large (reviews ~6.5 GB, metadata ~1.3 GB compressed). For a quick
development run, download only the first part of the reviews file with
``--reviews-mb``; build_subset.py reads a truncated file up to its last complete line.

Examples:
    python -m scripts.download                     # both files, complete
    python -m scripts.download --reviews-mb 400    # full metadata, first 400 MB of reviews
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import requests

from electrorec.config import META_FILE, META_URL, RAW_DIR, REVIEWS_FILE, REVIEWS_URL

CHUNK = 1 << 20  # 1 MiB


def remote_size(url: str) -> int:
    response = requests.head(url, timeout=30, allow_redirects=True)
    response.raise_for_status()
    return int(response.headers.get("content-length", 0))


def download(url: str, target: Path, limit_bytes: int | None = None) -> None:
    """Download url to target, resuming a partial file when possible."""
    total = remote_size(url)
    wanted = min(total, limit_bytes) if limit_bytes else total
    have = target.stat().st_size if target.exists() else 0

    if have >= wanted:
        print(f"{target.name}: already have {have / 1e6:.0f} MB, skipping")
        return
    if limit_bytes and have > 0:
        # A partial download is a prefix of the file, so it can be extended.
        print(f"{target.name}: extending partial file from {have / 1e6:.0f} MB")

    headers = {"Range": f"bytes={have}-{wanted - 1}"}
    with requests.get(url, headers=headers, stream=True, timeout=60) as response:
        response.raise_for_status()
        mode = "ab" if response.status_code == 206 and have else "wb"
        if mode == "wb":
            have = 0
        with open(target, mode) as handle:
            done = have
            last_report = 0
            for chunk in response.iter_content(CHUNK):
                handle.write(chunk)
                done += len(chunk)
                if done - last_report >= 100 * CHUNK:
                    print(f"  {target.name}: {done / 1e6:,.0f} / {wanted / 1e6:,.0f} MB", flush=True)
                    last_report = done
    print(f"{target.name}: done ({target.stat().st_size / 1e6:,.0f} MB)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--what", choices=["all", "meta", "reviews"], default="all")
    parser.add_argument(
        "--reviews-mb",
        type=int,
        default=None,
        help="download only the first N MB of the reviews file (quick development mode)",
    )
    args = parser.parse_args(argv)

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    if args.what in ("all", "meta"):
        download(META_URL, META_FILE)
    if args.what in ("all", "reviews"):
        limit = args.reviews_mb * 1_000_000 if args.reviews_mb else None
        download(REVIEWS_URL, REVIEWS_FILE, limit)
    return 0


if __name__ == "__main__":
    sys.exit(main())
