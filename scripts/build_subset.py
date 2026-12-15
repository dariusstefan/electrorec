"""Build the ElectroRec subset from the raw Amazon Reviews 2023 Electronics files.

Steps:
  1. Stream the metadata file and keep items that fall into one of our product groups.
  2. Stream the reviews file and keep reviews of those items (latest review per user-item pair).
  3. Apply an iterative k-core filter (every user and item has at least k interactions).
  4. Down-sample users until the subset fits the Recombee free plan
     (< 20,000 catalog items, < 100,000 interactions, < 20,000 active users).
  5. Add a few items with no interactions ("cold items") for the cold-start / long-tail demo.

Outputs data/processed/items.csv, data/processed/interactions.csv and reports/subset_stats.json.

Use --show-categories first to see which category names exist in the metadata.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import time
import zlib
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pandas as pd

from electrorec.config import INTERACTIONS_CSV, ITEMS_CSV, META_FILE, PROCESSED_DIR, REPORTS_DIR, REVIEWS_FILE
from electrorec.transform import GROUPS, interaction_from_review, item_from_meta

LIST_COLUMNS = ("categories", "compatible_with", "device_family")
ASIN_RE = re.compile(r'"parent_asin":\s*"([^"]+)"')


def stream_lines(path: Path, max_lines: int | None = None) -> Iterator[str]:
    """Yield lines of a .jsonl.gz file; a truncated (partially downloaded) file ends quietly."""
    count = 0
    try:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            for line in handle:
                yield line
                count += 1
                if max_lines and count >= max_lines:
                    return
    except (EOFError, gzip.BadGzipFile, zlib.error, OSError) as exc:
        print(
            f"  note: {path.name} ended early after {count:,} lines ({type(exc).__name__}); "
            "using what was read",
            file=sys.stderr,
        )


def show_categories(meta_path: Path, top: int) -> None:
    counts: Counter[str] = Counter()
    for i, line in enumerate(stream_lines(meta_path), 1):
        try:
            categories = json.loads(line).get("categories") or []
        except json.JSONDecodeError:
            continue
        counts.update(" > ".join(categories[: depth + 1]) for depth in range(min(len(categories), 4)))
        if i % 200_000 == 0:
            print(f"  read {i:,} items", file=sys.stderr)
    for path, n in counts.most_common(top):
        print(f"{n:>9,}  {path}")


def load_items(meta_path: Path) -> dict[str, dict]:
    markers = tuple(f'"{level}"' for group in GROUPS for level in group.any_of)
    items: dict[str, dict] = {}
    for i, line in enumerate(stream_lines(meta_path), 1):
        if i % 250_000 == 0:
            print(f"  metadata: {i:,} lines read, {len(items):,} items kept", file=sys.stderr)
        if not any(marker in line for marker in markers):
            continue  # cheap pre-check before parsing JSON
        try:
            item = item_from_meta(json.loads(line))
        except json.JSONDecodeError:
            continue
        if item:
            items[item["item_id"]] = item
    return items


def load_interactions(reviews_path: Path, item_ids: set[str], max_lines: int | None) -> pd.DataFrame:
    rows: dict[tuple[str, str], dict] = {}
    for i, line in enumerate(stream_lines(reviews_path, max_lines), 1):
        if i % 1_000_000 == 0:
            print(f"  reviews: {i:,} lines read, {len(rows):,} kept", file=sys.stderr)
        match = ASIN_RE.search(line)
        if not match or match.group(1) not in item_ids:
            continue
        try:
            row = interaction_from_review(json.loads(line))
        except json.JSONDecodeError:
            continue
        if row is None:
            continue
        key = (row["user_id"], row["item_id"])
        if key not in rows or rows[key]["timestamp"] < row["timestamp"]:
            rows[key] = row  # keep the latest review of a user-item pair
    return pd.DataFrame(
        list(rows.values()), columns=["user_id", "item_id", "rating", "timestamp", "purchase"]
    )


def k_core(df: pd.DataFrame, user_k: int, item_k: int) -> pd.DataFrame:
    while True:
        before = len(df)
        item_counts = df["item_id"].map(df["item_id"].value_counts())
        df = df[item_counts >= item_k]
        user_counts = df["user_id"].map(df["user_id"].value_counts())
        df = df[user_counts >= user_k]
        if len(df) == before:
            return df.reset_index(drop=True)


def recombee_interactions(df: pd.DataFrame) -> int:
    """Each review becomes one rating, plus one purchase when the purchase was verified."""
    return int(len(df) + df["purchase"].sum())


def describe(df: pd.DataFrame) -> str:
    return (
        f"{len(df):,} reviews, {df['item_id'].nunique():,} items, {df['user_id'].nunique():,} users, "
        f"{recombee_interactions(df):,} Recombee interactions"
    )


def fit_limits(df: pd.DataFrame, args: argparse.Namespace) -> pd.DataFrame:
    """Shrink the subset until it fits the plan limits without breaking the k-core.

    Sampling most users away in one step leaves every item under k reviews and the k-core
    collapses. So we first keep the most-reviewed items (a denser core), then remove users
    in small random steps, re-applying the k-core after each step.
    """
    popular = df["item_id"].value_counts().head(args.core_items).index
    df = k_core(df[df["item_id"].isin(popular)], args.user_k, args.item_k)
    print(f"  kept the {args.core_items:,} most-reviewed items: {describe(df)}", file=sys.stderr)

    seed = args.seed
    for _ in range(60):
        limits = {
            "items": (df["item_id"].nunique(), args.max_items - args.cold_items),
            "users": (df["user_id"].nunique(), args.max_users),
            "interactions": (recombee_interactions(df), args.max_interactions),
        }
        ratios = [limit / have for have, limit in limits.values() if have > limit]
        if not ratios:
            return df
        fraction = max(min(ratios) * 0.98, 0.85)  # at most 15% of users per step
        users = pd.Series(df["user_id"].unique())
        keep = set(users.sample(frac=fraction, random_state=seed))
        df = k_core(df[df["user_id"].isin(keep)], args.user_k, args.item_k)
        seed += 1
        if df.empty:
            break
    raise SystemExit(
        "Could not fit the subset into the limits; try a smaller --core-items or lower --user-k/--item-k."
    )


def pick_cold_items(items: dict[str, dict], used: set[str], n: int, seed: int) -> list[str]:
    candidates = [
        item_id
        for item_id, item in items.items()
        if item_id not in used and item["price"] is not None and item["image"]
    ]
    if not candidates or n <= 0:
        return []
    return list(pd.Series(candidates).sample(n=min(n, len(candidates)), random_state=seed))


def write_items(items: dict[str, dict], ids: list[str], path: Path) -> pd.DataFrame:
    frame = pd.DataFrame([items[i] for i in ids])
    for column in LIST_COLUMNS:
        frame[column] = frame[column].map(lambda values: json.dumps(values, ensure_ascii=False))
    frame["rating_count"] = frame["rating_count"].astype("Int64")
    frame["release_date"] = frame["release_date"].astype("Int64")
    frame.to_csv(path, index=False)
    return frame


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--show-categories", type=int, metavar="N", help="print the N most frequent category paths and exit"
    )
    parser.add_argument(
        "--max-review-lines", type=int, help="read at most this many review lines (quick runs)"
    )
    parser.add_argument("--user-k", type=int, default=5, help="minimum interactions per user (default 5)")
    parser.add_argument("--item-k", type=int, default=5, help="minimum interactions per item (default 5)")
    parser.add_argument(
        "--core-items", type=int, default=3000, help="keep only the N most-reviewed items before sampling"
    )
    parser.add_argument("--max-items", type=int, default=10_000)
    parser.add_argument("--max-users", type=int, default=15_000)
    parser.add_argument(
        "--max-interactions", type=int, default=80_000, help="Recombee interactions (ratings + purchases)"
    )
    parser.add_argument("--cold-items", type=int, default=200, help="items added without interactions")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    for path in (META_FILE, REVIEWS_FILE):
        if not path.exists():
            raise SystemExit(f"Missing {path}. Run: python -m scripts.download")

    if args.show_categories:
        show_categories(META_FILE, args.show_categories)
        return 0

    started = time.time()
    print("1/5 reading metadata", file=sys.stderr)
    items = load_items(META_FILE)
    print(f"    {len(items):,} items in our groups", file=sys.stderr)

    print("2/5 reading reviews", file=sys.stderr)
    df = load_interactions(REVIEWS_FILE, set(items), args.max_review_lines)
    print(f"    {len(df):,} reviews of those items", file=sys.stderr)

    print(f"3/5 {args.user_k}/{args.item_k}-core filter", file=sys.stderr)
    df = k_core(df, args.user_k, args.item_k)
    print(
        f"    {len(df):,} reviews, {df['item_id'].nunique():,} items, {df['user_id'].nunique():,} users",
        file=sys.stderr,
    )
    if df.empty:
        raise SystemExit(
            "Nothing left after the k-core filter. Read more reviews or lower --user-k/--item-k."
        )

    print("4/5 fitting Recombee free-plan limits", file=sys.stderr)
    df = fit_limits(df, args)

    print("5/5 writing files", file=sys.stderr)
    used = set(df["item_id"])
    cold = pick_cold_items(items, used, args.cold_items, args.seed)
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    item_frame = write_items(items, sorted(used) + cold, ITEMS_CSV)
    df.sort_values(["user_id", "timestamp"]).to_csv(INTERACTIONS_CSV, index=False)

    item_frame["has_interactions"] = item_frame["item_id"].isin(used)
    stats = {
        "reviews": int(len(df)),
        "recombee_interactions": recombee_interactions(df),
        "purchases": int(df["purchase"].sum()),
        "users": int(df["user_id"].nunique()),
        "items_with_interactions": int(len(used)),
        "cold_items": len(cold),
        "items_total": int(len(item_frame)),
        "items_without_price": int(item_frame["price"].isna().sum()),
        "rating_distribution": {str(k): int(v) for k, v in df["rating"].value_counts().sort_index().items()},
        "items_per_group": {str(k): int(v) for k, v in item_frame["group"].value_counts().items()},
        "k_core": [args.user_k, args.item_k],
        "seed": args.seed,
    }
    (REPORTS_DIR / "subset_stats.json").write_text(json.dumps(stats, indent=2))
    print(json.dumps(stats, indent=2))
    print(
        f"done in {time.time() - started:.0f}s -> {ITEMS_CSV.name}, {INTERACTIONS_CSV.name}", file=sys.stderr
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
