"""The service layer between the app and Recombee.

Every recommendation goes through `RecommenderService.recommend`, which picks the scenario,
switches a user with no history to the cold-start scenario, builds the ReQL filter and booster
from the user's profile and returns everything the "why this?" panel shows.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from recombee_api_client.api_requests import (
    AddBookmark,
    AddCartAddition,
    AddDetailView,
    AddPurchase,
    AddRating,
    Batch,
    GetItemValues,
    GetUserValues,
    ListItems,
    ListUserCartAdditions,
    ListUserDetailViews,
    ListUserPurchases,
    ListUserRatings,
    MergeUsers,
    RecommendItemsToItem,
    RecommendItemsToUser,
    SearchItems,
    SetItemValues,
    SetUserValues,
)
from recombee_api_client.exceptions import APIException, ResponseException

from electrorec.config import get_client
from electrorec.reql import as_list, as_timestamp, build_booster, build_filter, quote
from electrorec.scenarios import COLD_START_THRESHOLD, SCENARIOS, Scenario
from electrorec.transform import MAIN_GROUPS, device_families, recombee_rating

MISSING_SCENARIO_RETRY = 60  # seconds before asking again for a scenario Recombee said is missing


@dataclass
class RecResult:
    scenario: str
    title: str
    logic: str | None
    filter: str | None
    booster: str | None
    recomm_id: str | None = None
    items: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: str | None = None

    def explain(self) -> dict[str, Any]:
        return {
            "scenario": self.scenario,
            "logic": self.logic or "(scenario default)",
            "filter": self.filter or "(none)",
            "booster": self.booster or "(none)",
            "recommId": self.recomm_id,
            "notes": self.notes,
        }


@dataclass
class Activity:
    views: int = 0
    carts: int = 0
    purchases: int = 0
    ratings: int = 0
    history: list[dict[str, Any]] = field(default_factory=list)  # newest first

    @property
    def total(self) -> int:
        return self.views + self.carts + self.purchases + self.ratings


def new_user_id() -> str:
    return f"anon-{uuid.uuid4().hex[:12]}"


class RecommenderService:
    def __init__(self, client=None):
        self.client = client or get_client()
        # Scenarios Recombee reported as not created in the Admin UI (they can't be made via the API),
        # with the time it said so. They are tried again after MISSING_SCENARIO_RETRY seconds, so a
        # scenario created while the app runs is picked up without a restart.
        self.missing_scenarios: dict[str, float] = {}

    # --- reading ---------------------------------------------------------------------------------

    def profile(self, user_id: str) -> dict[str, Any]:
        try:
            return self.client.send(GetUserValues(user_id)) or {}
        except ResponseException as exc:
            if exc.status_code == 404:
                return {}
            raise

    def item(self, item_id: str) -> dict[str, Any] | None:
        try:
            values = self.client.send(GetItemValues(item_id))
        except ResponseException as exc:
            if exc.status_code == 404:
                return None
            raise
        return {"id": item_id, **values}

    def activity(self, user_id: str, history_size: int = 15) -> Activity:
        kinds = (
            ("view", ListUserDetailViews),
            ("cart", ListUserCartAdditions),
            ("purchase", ListUserPurchases),
            ("rating", ListUserRatings),
        )
        responses = self.client.send(Batch([request(user_id) for _, request in kinds]))
        activity = Activity()
        events: list[dict[str, Any]] = []
        for (kind, _), response in zip(kinds, responses, strict=True):
            rows = response.get("json") if int(response.get("code", 0)) == 200 else []
            rows = rows if isinstance(rows, list) else []
            setattr(
                activity,
                {"view": "views", "cart": "carts", "purchase": "purchases", "rating": "ratings"}[kind],
                len(rows),
            )
            for row in rows:
                events.append(
                    {
                        "kind": kind,
                        "item_id": row.get("itemId"),
                        "timestamp": row.get("timestamp"),
                        "rating": row.get("rating"),
                    }
                )
        events.sort(key=lambda e: _ts(e["timestamp"]), reverse=True)
        activity.history = events[:history_size]
        return activity

    def browse(self, group: str | None = None, count: int = 24, offset: int = 0) -> list[dict[str, Any]]:
        flt = f"'group' == {quote(group)}" if group else None
        kwargs = {"count": count, "offset": offset, "return_properties": True}
        if flt:
            kwargs["filter"] = flt
        rows = self.client.send(ListItems(**kwargs))
        return [{"id": r["itemId"], **{k: v for k, v in r.items() if k != "itemId"}} for r in rows]

    # --- recommendations -------------------------------------------------------------------------

    def recommend(
        self,
        user_id: str,
        scenario_name: str,
        item_id: str | None = None,
        query: str | None = None,
        profile: dict[str, Any] | None = None,
        interactions: int | None = None,
        logic: str | None = None,
        extra_boosters: tuple[str, ...] = (),
        count: int | None = None,
        use_rules: bool = True,
    ) -> RecResult:
        scenario = SCENARIOS[scenario_name]
        notes: list[str] = []
        profile = self.profile(user_id) if profile is None else profile

        if scenario.name == "homepage":
            n = self.activity(user_id).total if interactions is None else interactions
            if n < COLD_START_THRESHOLD:
                scenario = SCENARIOS["new-user"]
                notes.append(
                    "Cold start: no interactions yet, so homepage switched to the new-user scenario."
                )

        context_item = (self.item(item_id) or {}) if scenario.endpoint == "item" and item_id else {}
        flt = build_filter(scenario, profile, context_item) if use_rules else None
        bst = build_booster(scenario, profile, context_item, extra=extra_boosters) if use_rules else None
        chosen_logic = logic or scenario.logic
        result = RecResult(scenario.name, scenario.title, chosen_logic, flt, bst, notes=notes)

        missing_since = self.missing_scenarios.get(scenario.name)
        use_scenario = missing_since is None or time.time() - missing_since > MISSING_SCENARIO_RETRY
        if not use_scenario:
            notes.append(_missing_scenario_note(scenario.name))
        attempt_logic = chosen_logic
        while True:
            try:
                response = self._send_recommendation(
                    scenario, user_id, item_id, query, flt, bst, attempt_logic, count, use_scenario
                )
                break
            except ResponseException as exc:
                if use_scenario and _is_missing_scenario(exc):
                    # Recombee only accepts scenarios created in its Admin UI. Recommendations still
                    # work without one; only the per-scenario KPIs are lost until it is created.
                    self.missing_scenarios[scenario.name] = time.time()
                    notes.append(_missing_scenario_note(scenario.name))
                    use_scenario = False
                    continue
                if exc.status_code == 400 and attempt_logic:
                    # A logic not supported by this endpoint, or not available on this plan:
                    # fall back to the scenario's default model rather than showing nothing.
                    notes.append(
                        f"Logic '{attempt_logic}' was rejected ({exc.description}); used the default."
                    )
                    attempt_logic = None
                    result.logic = None
                    continue
                result.error = str(exc)
                return result
            except APIException as exc:
                result.error = str(exc)
                return result

        result.recomm_id = response.get("recommId")
        result.items = [{"id": r["id"], **(r.get("values") or {})} for r in response.get("recomms", [])]
        return result

    def _send_recommendation(
        self, scenario: Scenario, user_id, item_id, query, flt, bst, logic, count, use_scenario=True
    ):
        kwargs: dict[str, Any] = {"cascade_create": True, "return_properties": True}
        if use_scenario:
            kwargs["scenario"] = scenario.name
        if flt:
            kwargs["filter"] = flt
        if bst:
            kwargs["booster"] = bst
        if logic:
            kwargs["logic"] = logic
        n = count or scenario.count
        if scenario.endpoint != "search":
            if scenario.diversity is not None:
                kwargs["diversity"] = scenario.diversity
            if scenario.rotation_rate is not None:
                kwargs["rotation_rate"] = scenario.rotation_rate

        if scenario.endpoint == "user":
            request = RecommendItemsToUser(user_id, n, **kwargs)
        elif scenario.endpoint == "item":
            if not item_id:
                raise ValueError(f"scenario {scenario.name} needs an item_id")
            request = RecommendItemsToItem(item_id, user_id, n, **kwargs)
        else:
            request = SearchItems(user_id, query or "", n, **kwargs)
        return self.client.send(request)

    # --- events ----------------------------------------------------------------------------------

    def view(self, user_id: str, item_id: str, recomm_id: str | None = None) -> None:
        self.client.send(AddDetailView(user_id, item_id, cascade_create=True, **_recomm(recomm_id)))

    def add_to_cart(self, user_id: str, item_id: str, recomm_id: str | None = None) -> None:
        self.client.send(AddCartAddition(user_id, item_id, cascade_create=True, **_recomm(recomm_id)))

    def bookmark(self, user_id: str, item_id: str, recomm_id: str | None = None) -> None:
        self.client.send(AddBookmark(user_id, item_id, cascade_create=True, **_recomm(recomm_id)))

    def rate(self, user_id: str, item_id: str, stars: int) -> None:
        self.client.send(AddRating(user_id, item_id, recombee_rating(stars), cascade_create=True))

    def purchase(self, user_id: str, item_id: str, recomm_id: str | None = None) -> None:
        self.client.send(AddPurchase(user_id, item_id, cascade_create=True, **_recomm(recomm_id)))
        item = self.item(item_id) or {}
        if item.get("group") in MAIN_GROUPS:
            owned = set(as_list(self.profile(user_id).get("owned_devices"))) | set(
                as_list(item.get("device_family"))
            )
            self.client.send(
                SetUserValues(
                    user_id,
                    {
                        "last_purchase_group": item["group"],
                        "last_purchase_ts": int(time.time()),
                        "owned_devices": sorted(owned),
                    },
                    cascade_create=True,
                )
            )

    def save_onboarding(
        self,
        user_id: str,
        groups: list[str],
        budget: float | None,
        brands: list[str],
        devices: list[str],
    ) -> None:
        self.client.send(
            SetUserValues(
                user_id,
                {
                    "preferred_groups": groups,
                    "budget_max": float(budget) if budget else None,
                    "preferred_brands": [b.lower() for b in brands],
                    "owned_devices": devices,
                    "onboarding_done": True,
                },
                cascade_create=True,
            )
        )

    def merge_users(self, target_user_id: str, source_user_id: str) -> None:
        """Move an anonymous user's history into an account (the source user is deleted)."""
        self.client.send(MergeUsers(target_user_id, source_user_id, cascade_create=True))

    def add_item(self, values: dict[str, Any], item_id: str | None = None) -> str:
        """Create a brand-new product (item cold start) with properties only."""
        item_id = item_id or f"NEW-{uuid.uuid4().hex[:8].upper()}"
        title = values.get("title", "")
        payload = {
            "release_date": int(time.time()),
            "in_stock": True,
            "rating_count": 0,
            "interaction_count": 0,
            "is_long_tail": False,
            "compatible_with": device_families(title) if values.get("is_accessory") else [],
            "device_family": [] if values.get("is_accessory") else device_families(title),
            **values,
        }
        self.client.send(SetItemValues(item_id, payload, cascade_create=True))
        return item_id


def _recomm(recomm_id: str | None) -> dict[str, str]:
    return {"recomm_id": recomm_id} if recomm_id else {}


def _ts(value: Any) -> float:
    return as_timestamp(value) or 0.0


def _is_missing_scenario(exc: ResponseException) -> bool:
    return exc.status_code in (403, 404) and "scenario does not exist" in str(exc.description).lower()


def _missing_scenario_note(name: str) -> str:
    return (
        f"Scenario '{name}' is not created in the Recombee Admin UI yet, so this request was sent "
        "without a scenario (no per-scenario KPIs). See README > Setup."
    )
