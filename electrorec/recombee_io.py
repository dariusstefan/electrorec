"""Helpers for bulk traffic to Recombee: chunked Batch calls with result accounting."""

from __future__ import annotations

import json
import math
import time
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Any

import pandas as pd
from recombee_api_client.api_requests import Batch, Request
from recombee_api_client.exceptions import APIException

from electrorec.transform import recombee_rating

LIST_COLUMNS = ("categories", "compatible_with", "device_family")
LONG_TAIL_SHARE = 0.2


def clean(value: Any) -> Any:
    """NaN / pandas NA -> None, numpy scalars -> Python scalars."""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(value, "item"):
        return value.item()
    return value


def item_values(row: dict[str, Any]) -> dict[str, Any]:
    """One row of items.csv -> the values dict for SetItemValues."""
    values = {key: clean(value) for key, value in row.items() if key != "item_id"}
    for column in LIST_COLUMNS:
        raw = values.get(column)
        values[column] = json.loads(raw) if isinstance(raw, str) and raw else []
    for column in ("is_accessory", "in_stock", "is_long_tail"):
        if values.get(column) is not None:
            values[column] = bool(values[column])
    for column in ("rating_count", "interaction_count", "release_date"):
        if values.get(column) is not None:
            values[column] = int(values[column])
    return values


def add_popularity(items: pd.DataFrame, train: pd.DataFrame, share: float = LONG_TAIL_SHARE) -> pd.DataFrame:
    """Add interaction_count and is_long_tail, measured on the training interactions.

    Long tail = items that have interactions but whose count is at or below the `share` quantile of
    the items that have any. Items with no interactions are cold, not long tail: the novelty booster
    and the new-item flow cover those. Amazon's own rating_count is no use here, because the subset
    keeps the most-reviewed products, so almost every item has thousands of Amazon reviews.
    """
    counts = train["item_id"].astype(str).value_counts()
    out = items.copy()
    out["interaction_count"] = out["item_id"].astype(str).map(counts).fillna(0).astype(int)
    seen = out.loc[out["interaction_count"] > 0, "interaction_count"]
    threshold = seen.quantile(share) if len(seen) else 0
    out["is_long_tail"] = (out["interaction_count"] > 0) & (out["interaction_count"] <= threshold)
    return out


def read_items(path) -> pd.DataFrame:
    return pd.read_csv(path, dtype={"item_id": str})


def interaction_requests(row: dict[str, Any]) -> list[Request]:
    """One interaction row -> AddRating (+ AddPurchase if verified)."""
    from recombee_api_client.api_requests import AddPurchase, AddRating

    user, item, ts = str(row["user_id"]), str(row["item_id"]), int(row["timestamp"])
    requests = [
        AddRating(user, item, recombee_rating(float(row["rating"])), timestamp=ts, cascade_create=True)
    ]
    if str(row["purchase"]).lower() in ("true", "1"):
        requests.append(AddPurchase(user, item, timestamp=ts, cascade_create=True))
    return requests


def send_in_batches(
    client,
    requests: Sequence[Request] | Iterable[Request],
    label: str,
    chunk: int = 1000,
    retries: int = 3,
) -> Counter:
    """Send requests in Batch calls; return a Counter of response codes.

    409 (already exists) is expected when a load is re-run, so it is not an error.
    """
    requests = list(requests)
    codes: Counter = Counter()
    total_chunks = math.ceil(len(requests) / chunk) if requests else 0
    first_errors: list[str] = []
    for index in range(total_chunks):
        part = requests[index * chunk : (index + 1) * chunk]
        for attempt in range(retries):
            try:
                responses = client.send(Batch(part))
                break
            except APIException as exc:
                if attempt == retries - 1:
                    raise
                wait = 2 ** (attempt + 1)
                print(f"  {label}: batch {index + 1} failed ({exc}); retrying in {wait}s")
                time.sleep(wait)
        for response in responses:
            code = int(response.get("code", 0))
            codes[code] += 1
            if code >= 400 and code != 409 and len(first_errors) < 5:
                first_errors.append(f"{code}: {response.get('json')}")
        if (index + 1) % 10 == 0 or index + 1 == total_chunks:
            print(f"  {label}: {min((index + 1) * chunk, len(requests)):,} / {len(requests):,} sent")
    for error in first_errors:
        print(f"  {label} error sample -> {error}")
    return codes
