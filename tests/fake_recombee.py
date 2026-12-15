"""An in-memory stand-in for RecombeeClient, enough to drive the service and the app in tests."""

from __future__ import annotations

import re
from collections import defaultdict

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
from recombee_api_client.exceptions import ResponseException

ITEMS = {
    "L1": {
        "title": "Apple MacBook Air 13",
        "brand": "apple",
        "group": "Laptops and tablets",
        "price": 999.0,
        "is_accessory": False,
        "device_family": ["MacBook Air", "MacBook"],
        "compatible_with": [],
        "in_stock": True,
        "avg_rating": 4.7,
        "rating_count": 900,
        "image": None,
    },
    "H1": {
        "title": "Sony WH-1000XM4 Headphones",
        "brand": "sony",
        "group": "Headphones",
        "price": 278.0,
        "is_accessory": False,
        "device_family": [],
        "compatible_with": [],
        "in_stock": True,
        "avg_rating": 4.6,
        "rating_count": 5000,
        "image": None,
    },
    "A1": {
        "title": "MacBook Air Sleeve",
        "brand": "mosiso",
        "group": "Laptop accessories",
        "price": 19.0,
        "is_accessory": True,
        "device_family": [],
        "compatible_with": ["MacBook Air", "MacBook"],
        "in_stock": True,
        "avg_rating": 4.5,
        "rating_count": 300,
        "image": None,
    },
}

EVENT_TYPES = {
    AddDetailView: "views",
    AddCartAddition: "carts",
    AddPurchase: "purchases",
    AddRating: "ratings",
    AddBookmark: "bookmarks",
}
LIST_TYPES = {
    ListUserDetailViews: "views",
    ListUserCartAdditions: "carts",
    ListUserPurchases: "purchases",
    ListUserRatings: "ratings",
}


class FakeRecombee:
    def __init__(self):
        self.items = {k: dict(v) for k, v in ITEMS.items()}
        self.users: dict[str, dict] = {}
        self.events: dict[str, list[dict]] = defaultdict(list)
        self.sent: list = []
        self.rotate = False  # like Recombee's rotation: each request returns a different list
        self.list_lag = False  # like Recombee right after a write: new events not listed yet

    def _recomms(self, exclude=None):
        ids = [i for i in self.items if i != exclude]
        if self.rotate:
            ids = [ids[len(self.sent) % len(ids)]]
        return {
            "recommId": f"r-{len(self.sent)}",
            "recomms": [{"id": i, "values": dict(self.items[i])} for i in ids],
        }

    def send(self, request):
        self.sent.append(request)
        if isinstance(request, Batch):
            return [{"code": 200, "json": self.send(r)} for r in request.requests]
        if isinstance(request, GetUserValues):
            if request.user_id not in self.users:
                raise ResponseException(request, 404, "user not found")
            return dict(self.users[request.user_id])
        if isinstance(request, GetItemValues):
            if request.item_id not in self.items:
                raise ResponseException(request, 404, "item not found")
            return dict(self.items[request.item_id])
        if isinstance(request, SetUserValues):
            self.users.setdefault(request.user_id, {}).update(request.values)
            return "ok"
        if isinstance(request, SetItemValues):
            self.items.setdefault(request.item_id, {}).update(request.values)
            return "ok"
        if type(request) in EVENT_TYPES:
            self.users.setdefault(request.user_id, {})
            body = request.get_body_parameters()
            self.events[EVENT_TYPES[type(request)]].append(
                {"userId": request.user_id, "itemId": request.item_id, "timestamp": 1, **body}
            )
            return "ok"
        if type(request) in LIST_TYPES:
            kind = LIST_TYPES[type(request)]
            if self.list_lag:
                return []
            return [e for e in self.events[kind] if e["userId"] == request.user_id]
        if isinstance(request, ListItems):
            return [{"itemId": i, **v} for i, v in self.items.items()]
        if isinstance(request, RecommendItemsToItem):
            return self._recomms(exclude=request.item_id)
        if isinstance(request, (RecommendItemsToUser, SearchItems)):
            since = re.search(r"'release_date' > (\d+)", request.get_body_parameters().get("filter") or "")
            if since:  # the new-arrivals filter: only products released after that time
                new = [i for i, v in self.items.items() if (v.get("release_date") or 0) > int(since[1])]
                recomms = [{"id": i, "values": dict(self.items[i])} for i in new]
                return {"recommId": "r-new", "recomms": recomms}
            return self._recomms()
        if isinstance(request, MergeUsers):
            for events in self.events.values():
                for event in events:
                    if event["userId"] == request.source_user_id:
                        event["userId"] = request.target_user_id
            return "ok"
        raise NotImplementedError(type(request).__name__)
