"""Recombee property schema for items and users."""

ITEM_PROPERTIES: dict[str, str] = {
    "title": "string",
    "brand": "string",
    "category": "string",
    "categories": "set",
    "group": "string",
    "price": "double",
    "avg_rating": "double",
    "rating_count": "int",  # Amazon-wide review count (from the metadata)
    "interaction_count": "int",  # training interactions in our subset
    "is_long_tail": "boolean",  # has interactions, but among the least-interacted 20% (see recombee_io)
    "features": "string",
    "is_accessory": "boolean",
    "compatible_with": "set",
    "device_family": "set",
    "release_date": "timestamp",
    "image": "image",
    "in_stock": "boolean",
}

USER_PROPERTIES: dict[str, str] = {
    "preferred_groups": "set",
    "preferred_brands": "set",
    "budget_max": "double",
    "owned_devices": "set",
    "onboarding_done": "boolean",
    "last_purchase_group": "string",
    "last_purchase_ts": "timestamp",
}
