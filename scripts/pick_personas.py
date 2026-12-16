"""Pick demo personas from the training data and write data/demo_users.json.

Personas are chosen after the k-core filter, so every one of them exists in Recombee:
  - a fan of each main product group (most interactions in that group)
  - a laptop owner who also bought accessories
  - a critic with several low ratings (shows negative feedback)
  - an all-rounder active in three or more groups
"""

from __future__ import annotations

import argparse
import json
import sys

import pandas as pd

from electrorec.config import DEMO_USERS_JSON, ITEMS_CSV, TRAIN_CSV
from electrorec.transform import MAIN_GROUPS


def describe(rows: pd.DataFrame) -> str:
    """One line for the Demo users page: size, top groups and the whole rating picture."""
    groups = rows["group"].value_counts()
    parts = [f"{n} in {g}" for g, n in groups.head(3).items()]
    n = len(rows)
    low = int((rows["rating"] <= 2).sum())
    low_text = f"{low} of {n} at 1–2★" if low else "none at 1–2★"
    return f"{n} interactions ({', '.join(parts)}); average {rows['rating'].mean():.1f}★, {low_text}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.parse_args(argv)

    train = pd.read_csv(TRAIN_CSV, dtype={"user_id": str, "item_id": str})
    items = pd.read_csv(ITEMS_CSV, usecols=["item_id", "group", "is_accessory"], dtype={"item_id": str})
    df = train.merge(items, on="item_id", how="left")
    df["is_accessory"] = df["is_accessory"].fillna(False).astype(bool)
    df["purchase"] = df["purchase"].astype(str).str.lower().isin(["true", "1"])
    per_user = df.groupby("user_id")

    personas: list[dict] = []
    used: set[str] = set()

    def add(user_id: str | None, label: str) -> None:
        if user_id and user_id not in used:
            used.add(user_id)
            personas.append(
                {"user_id": user_id, "label": label, "description": describe(per_user.get_group(user_id))}
            )

    for group in MAIN_GROUPS:
        share = df[df["group"] == group].groupby("user_id").size().sort_values(ascending=False)
        add(next((u for u in share.index if u not in used), None), f"{group} fan")

    laptop_buyers = set(df[(df["group"] == "Laptops and tablets") & df["purchase"]]["user_id"])
    accessory_buyers = df[df["is_accessory"] & df["purchase"]].groupby("user_id").size()
    candidates = accessory_buyers[accessory_buyers.index.isin(laptop_buyers)].sort_values(ascending=False)
    add(next((u for u in candidates.index if u not in used), None), "Laptop owner with accessories")

    critics = df[df["rating"] <= 2].groupby("user_id").size().sort_values(ascending=False)
    add(next((u for u in critics.index if u not in used), None), "Critic (low ratings)")

    spread = df.groupby("user_id")["group"].nunique()
    spread = spread[spread >= 3].index
    sizes = per_user.size()
    rounders = sizes[sizes.index.isin(spread)].sort_values(ascending=False)
    add(next((u for u in rounders.index if u not in used), None), "All-rounder")

    DEMO_USERS_JSON.write_text(json.dumps(personas, indent=2))
    for persona in personas:
        print(f"{persona['label']:<32} {persona['user_id']}  {persona['description']}")
    print(f"-> {DEMO_USERS_JSON}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
