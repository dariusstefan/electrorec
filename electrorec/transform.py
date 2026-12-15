"""Rules that turn raw Amazon Reviews 2023 records into ElectroRec items and interactions.

Everything here is a pure function, so it is easy to unit-test (see tests/test_transform.py).
"""

from __future__ import annotations

import re
import zlib
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

# --- Product groups ------------------------------------------------------------------------------
# A group is our own coarse category. Main products are what people buy rarely (a laptop);
# accessories are what they buy around them (a sleeve, a mouse). First matching rule wins.


@dataclass(frozen=True)
class Group:
    name: str
    is_accessory: bool
    any_of: tuple[str, ...]  # category levels, at least one must appear in the path
    none_of: tuple[str, ...] = ()  # category levels that must not appear


# Category names checked against the real metadata with `build_subset --show-categories 400`.
GROUPS: tuple[Group, ...] = (
    Group("Laptop accessories", True, ("Laptop Accessories", "Tablet Accessories")),
    Group("Headphones", False, ("Headphones & Earbuds",)),
    # Cases, earpads, adapters, amplifiers: everything else under the headphones branch
    Group("Audio accessories", True, ("Headphones, Earbuds & Accessories",)),
    Group("Laptops and tablets", False, ("Laptops", "Tablets"), ("Tablet Replacement Parts",)),
    Group("Data storage", False, ("Data Storage",)),
    Group("Peripherals", True, ("Keyboards, Mice & Accessories", "USB Hubs", "Hard Drive Accessories")),
)
GROUP_BY_NAME = {g.name: g for g in GROUPS}
MAIN_GROUPS = tuple(g.name for g in GROUPS if not g.is_accessory)
ACCESSORY_GROUPS = tuple(g.name for g in GROUPS if g.is_accessory)

ACCESSORY_WORDS = ("Accessories", "Cables", "Cases", "Skins", "Bands", "Adapters", "Chargers", "Sleeves")


def group_of(categories: list[str]) -> Group | None:
    levels = set(categories or [])
    for group in GROUPS:
        if levels & set(group.any_of) and not levels & set(group.none_of):
            return group
    return None


def is_accessory(categories: list[str], group: Group | None) -> bool:
    if group is not None:
        return group.is_accessory
    return any(word in level for level in categories or [] for word in ACCESSORY_WORDS)


# --- Device families -----------------------------------------------------------------------------
# Used twice: on a main product it says what the product is (device_family); on an accessory it
# says what the accessory fits (compatible_with). Order matters: specific patterns first.

DEVICE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("MacBook Pro", re.compile(r"\bmacbook\s*pro\b", re.I)),
    ("MacBook Air", re.compile(r"\bmacbook\s*air\b", re.I)),
    ("MacBook", re.compile(r"\bmacbook\b(?!\s*(pro|air))", re.I)),
    ("iPad", re.compile(r"\bipad\b", re.I)),
    ("iPhone", re.compile(r"\biphone\b", re.I)),
    ("Galaxy", re.compile(r"\bgalaxy\b", re.I)),
    ("Surface", re.compile(r"\bsurface\s*(pro|laptop|go|book)\b", re.I)),
    ("Chromebook", re.compile(r"\bchromebook\b", re.I)),
    ("ThinkPad", re.compile(r"\bthinkpad\b", re.I)),
    ("Dell XPS", re.compile(r"\bxps\b", re.I)),
    ("AirPods", re.compile(r"\bairpods\b", re.I)),
    ("Kindle", re.compile(r"\bkindle\b", re.I)),
    ("PlayStation", re.compile(r"\b(playstation|ps4|ps5)\b", re.I)),
    ("Nintendo Switch", re.compile(r"\bnintendo\s*switch\b", re.I)),
)


def device_families(text: str) -> list[str]:
    found = [name for name, pattern in DEVICE_PATTERNS if pattern.search(text or "")]
    # "MacBook" is implied by "MacBook Pro"/"MacBook Air"; keep the generic one too so a user who
    # owns "a MacBook" still matches accessories made for either.
    if ("MacBook Pro" in found or "MacBook Air" in found) and "MacBook" not in found:
        found.append("MacBook")
    return found


# --- Field parsers -------------------------------------------------------------------------------


def parse_price(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    match = re.search(r"\d[\d,]*(\.\d+)?", str(value))
    if not match:
        return None
    price = float(match.group(0).replace(",", ""))
    return price if price > 0 else None


def parse_date(value: Any) -> int | None:
    """'August 2, 2014' -> unix timestamp (UTC midnight)."""
    if not value:
        return None
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(str(value).strip(), fmt)
            return int(parsed.replace(tzinfo=UTC).timestamp())
        except ValueError:
            continue
    return None


def brand_of(record: dict[str, Any]) -> str | None:
    details = record.get("details") or {}
    if not isinstance(details, dict):
        details = {}
    for key in ("Brand", "Brand Name", "Manufacturer"):
        if details.get(key):
            return normalize_brand(details[key])
    if record.get("store"):
        return normalize_brand(record["store"])
    return None


def normalize_brand(value: Any) -> str | None:
    text = re.sub(r"\s+", " ", str(value)).strip().lower()
    text = re.sub(r"^(visit the|brand:)\s+", "", text)
    text = re.sub(r"\s+store$", "", text)
    return text or None


def first_image(record: dict[str, Any]) -> str | None:
    for image in record.get("images") or []:
        if isinstance(image, dict):
            for key in ("large", "hi_res", "thumb"):
                if image.get(key):
                    return image[key]
    return None


def synthetic_in_stock(item_id: str) -> bool:
    """About 90% of items are in stock; fixed per item so every run agrees."""
    return zlib.crc32(item_id.encode()) % 10 != 0


def to_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# --- Records -------------------------------------------------------------------------------------


def item_from_meta(record: dict[str, Any]) -> dict[str, Any] | None:
    """Map one metadata record to our item dict, or None when it is outside our groups."""
    categories = [c for c in record.get("categories") or [] if isinstance(c, str)]
    group = group_of(categories)
    item_id = record.get("parent_asin")
    title = (record.get("title") or "").strip()
    if group is None or not item_id or not title:
        return None

    families = device_families(title)
    accessory = is_accessory(categories, group)
    details = record.get("details") if isinstance(record.get("details"), dict) else {}
    features = " · ".join(str(f) for f in record.get("features") or [])

    return {
        "item_id": item_id,
        "title": title[:200],
        "brand": brand_of(record),
        "category": categories[-1] if categories else None,
        "categories": categories,
        "group": group.name,
        "price": parse_price(record.get("price")),
        "avg_rating": to_float(record.get("average_rating")),
        "rating_count": to_int(record.get("rating_number")),
        "features": features[:1000] or None,
        "is_accessory": accessory,
        "compatible_with": families if accessory else [],
        "device_family": [] if accessory else families,
        "release_date": parse_date(details.get("Date First Available")),
        "image": first_image(record),
        "in_stock": synthetic_in_stock(item_id),
    }


def interaction_from_review(record: dict[str, Any]) -> dict[str, Any] | None:
    """Map one review to an interaction row: rating on Recombee's scale + purchase flag."""
    user_id, item_id = record.get("user_id"), record.get("parent_asin")
    rating = to_float(record.get("rating"))
    timestamp = to_int(record.get("timestamp"))
    if not user_id or not item_id or rating is None or timestamp is None:
        return None
    return {
        "user_id": user_id,
        "item_id": item_id,
        "rating": rating,
        "timestamp": timestamp // 1000,  # milliseconds -> seconds
        "purchase": bool(record.get("verified_purchase")),
    }


def recombee_rating(stars: float) -> float:
    """Amazon 1-5 stars -> Recombee [-1, 1]: 1 -> -1.0, 3 -> 0.0, 5 -> 1.0."""
    return max(-1.0, min(1.0, (stars - 3.0) / 2.0))
