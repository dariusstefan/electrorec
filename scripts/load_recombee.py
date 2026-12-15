"""Upload items and training interactions to Recombee.

Items go first (SetItemValues, with interaction_count and is_long_tail measured on train.csv),
then every training review becomes an AddRating and, when the purchase was verified, an
AddPurchase. Requests are sent in Batch calls of 1,000.
Re-running is safe: interactions that already exist come back as 409 and are skipped.

Use --dry-run to see what would be sent without contacting Recombee.
"""

from __future__ import annotations

import argparse
import sys

import pandas as pd
from recombee_api_client.api_requests import ListItems, ListUsers, SetItemValues

from electrorec.config import ITEMS_CSV, TRAIN_CSV, get_client
from electrorec.recombee_io import (
    add_popularity,
    interaction_requests,
    item_values,
    read_items,
    send_in_batches,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--only", choices=["items", "interactions"], help="upload just one part")
    parser.add_argument("--limit", type=int, help="upload only the first N interaction rows (testing)")
    parser.add_argument("--dry-run", action="store_true", help="build the requests and print counts only")
    args = parser.parse_args(argv)

    for path in (ITEMS_CSV, TRAIN_CSV):
        if not path.exists():
            raise SystemExit(f"Missing {path}. Run build_subset and split first.")

    train = pd.read_csv(TRAIN_CSV, dtype={"user_id": str, "item_id": str})
    items = add_popularity(read_items(ITEMS_CSV), train)  # on the full training set, before --limit
    print(
        f"long tail: {int(items['is_long_tail'].sum()):,} items "
        f"(at most {int(items.loc[items['is_long_tail'], 'interaction_count'].max() or 0)} interactions), "
        f"{int((items['interaction_count'] == 0).sum()):,} cold items"
    )
    if args.limit:
        train = train.head(args.limit)

    item_requests = [
        SetItemValues(row["item_id"], item_values(row), cascade_create=True)
        for row in items.to_dict("records")
    ]
    interaction_reqs = [req for row in train.to_dict("records") for req in interaction_requests(row)]
    print(
        f"{len(item_requests):,} items, {len(interaction_reqs):,} interactions "
        f"({len(train):,} reviews) to upload"
    )
    if args.dry_run:
        print("sample item:", item_requests[0].get_body_parameters() if item_requests else None)
        return 0

    client = get_client()
    if args.only in (None, "items"):
        codes = send_in_batches(client, item_requests, "items")
        print(f"items: {dict(codes)}")
    if args.only in (None, "interactions"):
        codes = send_in_batches(client, interaction_reqs, "interactions")
        print(f"interactions: {dict(codes)} (409 = already present)")

    n_items = len(client.send(ListItems(count=100_000)))
    n_users = len(client.send(ListUsers(count=100_000)))
    print(f"Recombee now holds {n_items:,} items and {n_users:,} users.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
