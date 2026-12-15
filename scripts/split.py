"""Split interactions into train and test (leave-last-out).

Each user's latest interaction goes to test.csv; everything else goes to train.csv.
Only train.csv is uploaded to Recombee, so evaluate.py can check whether the system
would have recommended the held-out item.
"""

from __future__ import annotations

import argparse
import sys

import pandas as pd

from electrorec.config import INTERACTIONS_CSV, TEST_CSV, TRAIN_CSV


def leave_last_out(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    ordered = df.sort_values(["user_id", "timestamp", "item_id"])
    is_last = ~ordered.duplicated("user_id", keep="last")
    has_history = ordered["user_id"].map(ordered["user_id"].value_counts()) >= 2
    test = ordered[is_last & has_history]
    train = ordered.drop(test.index)
    return train.reset_index(drop=True), test.reset_index(drop=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    if not INTERACTIONS_CSV.exists():
        raise SystemExit(f"Missing {INTERACTIONS_CSV}. Run: python -m scripts.build_subset")

    df = pd.read_csv(INTERACTIONS_CSV, dtype={"user_id": str, "item_id": str})
    train, test = leave_last_out(df)
    train.to_csv(TRAIN_CSV, index=False)
    test.to_csv(TEST_CSV, index=False)
    print(f"train: {len(train):,} rows · test: {len(test):,} rows (one per user)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
