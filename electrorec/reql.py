"""Build ReQL filter and booster strings from a scenario, the user's profile and the current item.

The user's real values are written into the expression in Python. A rule whose input is missing
(no budget, no preferred brands...) is left out, so no expression compares against null user data.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from electrorec.scenarios import NOVELTY_DAYS, RECENT_PURCHASE_DAYS, Scenario

DAY = 86_400


def quote(value: str) -> str:
    """A ReQL string literal: double quotes, escaped like JSON."""
    return json.dumps(str(value), ensure_ascii=False)


def reql_set(values: Iterable[str]) -> str:
    return "{" + ", ".join(quote(v) for v in sorted(set(values))) + "}"


def as_list(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [value]
    return [str(v) for v in value if v]


def as_timestamp(value: Any) -> float | None:
    """Recombee may return a timestamp as a number or an ISO string."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        try:
            return float(value)
        except ValueError:
            return None


def number(value: Any) -> str:
    return f"{float(value):g}"


def build_filter(
    scenario: Scenario,
    profile: dict[str, Any] | None = None,
    item: dict[str, Any] | None = None,
    now: float | None = None,
) -> str | None:
    profile, item = profile or {}, item or {}
    now = time.time() if now is None else now
    parts: list[str] = []

    for rule in scenario.rules:
        if rule == "in_stock":
            parts.append("'in_stock' == true")
        elif rule == "budget" and profile.get("budget_max"):
            parts.append(f"('price' == null or 'price' <= {number(profile['budget_max'])})")
        elif rule == "preferred_groups" and as_list(profile.get("preferred_groups")):
            parts.append(f"'group' in {reql_set(as_list(profile['preferred_groups']))}")
        elif rule == "recent_purchase":
            group = profile.get("last_purchase_group")
            bought_at = as_timestamp(profile.get("last_purchase_ts"))
            if group and bought_at and now - bought_at < RECENT_PURCHASE_DAYS * DAY:
                parts.append(f"'group' != {quote(group)}")
        elif rule == "same_group" and item.get("group"):
            parts.append(f"'group' == {quote(item['group'])}")
        elif rule == "not_same_group" and item.get("group"):
            parts.append(f"'group' != {quote(item['group'])}")
        elif rule == "accessory":
            parts.append("'is_accessory' == true")
        elif rule == "new_only":
            since = int(now - NOVELTY_DAYS * DAY)
            parts.append(f"('release_date' != null and 'release_date' > {since})")

    return " and ".join(parts) or None


def build_booster(
    scenario: Scenario,
    profile: dict[str, Any] | None = None,
    item: dict[str, Any] | None = None,
    now: float | None = None,
    extra: Iterable[str] = (),
) -> str | None:
    profile, item = profile or {}, item or {}
    now = time.time() if now is None else now
    factors: list[str] = []

    for booster in (*scenario.boosters, *extra):
        if booster == "groups" and as_list(profile.get("preferred_groups")):
            groups = as_list(profile["preferred_groups"])
            factors.append(f"(if 'group' in {reql_set(groups)} then 1.5 else 1)")
        elif booster == "brands" and as_list(profile.get("preferred_brands")):
            brands = [b.lower() for b in as_list(profile["preferred_brands"])]
            factors.append(f"(if 'brand' in {reql_set(brands)} then 1.5 else 1)")
        elif booster == "devices":
            devices = set(as_list(profile.get("owned_devices"))) | set(as_list(item.get("device_family")))
            if devices:
                factors.append(f"(if size('compatible_with' & {reql_set(devices)}) > 0 then 2 else 1)")
        elif booster == "novelty":
            since = int(now - NOVELTY_DAYS * DAY)
            factors.append(f"(if 'release_date' != null and 'release_date' > {since} then 1.3 else 1)")
        elif booster == "long_tail":
            factors.append("(if 'is_long_tail' == true then 1.2 else 1)")

    return " * ".join(factors) or None
