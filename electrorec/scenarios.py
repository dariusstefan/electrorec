"""Recommendation scenarios: which Recombee endpoint, logic, rules and boosters each page uses.

Keeping this table in code (instead of the Recombee admin UI) means the whole configuration
lives in Git and can be explained line by line in the demo.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Endpoint = Literal["user", "item", "search"]


@dataclass(frozen=True)
class Scenario:
    name: str  # sent to Recombee as `scenario`, so KPIs are reported per scenario
    title: str  # heading shown in the app
    endpoint: Endpoint  # RecommendItemsToUser / RecommendItemsToItem / SearchItems
    logic: str | None  # Recombee logic; None = the scenario's default
    rules: tuple[str, ...] = ()  # filter rules, see reql.build_filter
    boosters: tuple[str, ...] = ()  # booster factors, see reql.build_booster
    count: int = 8
    diversity: float | None = None
    rotation_rate: float | None = None


SCENARIOS: dict[str, Scenario] = {
    s.name: s
    for s in (
        Scenario(
            name="homepage",
            title="Recommended for you",
            endpoint="user",
            logic="ecommerce:homepage",
            rules=("in_stock", "budget", "recent_purchase"),
            # long_tail: products with few interactions get ×1.2 (offline: 34.7% vs 7.5% of slots,
            # same HitRate; see README > Offline evaluation)
            boosters=("brands", "devices", "novelty", "long_tail"),
            diversity=0.3,
            rotation_rate=0.2,
        ),
        Scenario(
            name="new-user",
            title="Popular right now",
            endpoint="user",
            logic="recombee:popular",
            rules=("in_stock", "preferred_groups", "budget"),
            boosters=("brands",),
            diversity=0.3,
        ),
        Scenario(
            # Item cold start: Recombee's models only include a new product after they retrain, so
            # restricting the candidates to recent products is what gets it in front of users.
            name="new-arrivals",
            title="New arrivals",
            endpoint="user",
            logic="recombee:personal",
            rules=("in_stock", "new_only", "budget"),
            boosters=("groups", "brands", "devices"),
            count=4,
        ),
        Scenario(
            name="product-similar",
            title="Similar products",
            endpoint="item",
            logic="ecommerce:similar-products",
            rules=("in_stock", "same_group"),
            boosters=("novelty",),
        ),
        Scenario(
            name="product-accessories",
            title="Frequently bought together",
            endpoint="item",
            logic="ecommerce:cross-sell",
            rules=("in_stock", "accessory"),
            boosters=("devices",),
        ),
        Scenario(
            name="cart",
            title="Complete your setup",
            endpoint="item",  # cross-sell from the last item added to the cart
            logic="ecommerce:cross-sell",
            rules=("in_stock", "budget", "not_same_group"),
            boosters=("devices",),
        ),
        Scenario(
            name="search",
            title="Search results",
            endpoint="search",
            logic=None,
            rules=("in_stock",),
            boosters=("brands",),
            count=12,
        ),
    )
}

NOVELTY_DAYS = 30
RECENT_PURCHASE_DAYS = 30
COLD_START_THRESHOLD = 1  # fewer interactions than this -> the user is "new"
