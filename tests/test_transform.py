import pandas as pd

from electrorec.recombee_io import add_popularity, item_values
from electrorec.transform import (
    device_families,
    group_of,
    interaction_from_review,
    item_from_meta,
    parse_date,
    parse_price,
    recombee_rating,
)

# Shapes taken from real records of meta_Electronics.jsonl / Electronics.jsonl
MACBOOK_SKIN = {
    "main_category": "Computers",
    "title": "Digi-Tatoo Decal Skin Compatible With MacBook Pro 13 inch (Model A2338/ A2289/ A2251)",
    "average_rating": 4.5,
    "rating_number": 246,
    "features": ["WARNING: Please IDENTIFY MODEL NUMBER on the bottom of your Macbook."],
    "price": 19.99,
    "store": "Digi-Tatoo",
    "categories": [
        "Electronics",
        "Computers & Accessories",
        "Laptop Accessories",
        "Skins & Decals",
        "Decals",
    ],
    "details": {"Brand": "Digi-Tatoo", "Date First Available": "May 29, 2020"},
    "images": [{"large": "https://example.com/skin.jpg"}],
    "parent_asin": "B07SM135LS",
}

HEADPHONES_REVIEW = {
    "rating": 5.0,
    "title": "Best Headphones in the Fifties price range!",
    "asin": "B013J7WUGC",
    "parent_asin": "B07CJYMRWM",
    "user_id": "AG2L7H23R5LLKDKLBEF2Q3L2MVDA",
    "timestamp": 1676601581238,
    "verified_purchase": True,
}


def test_accessory_item_from_real_record():
    item = item_from_meta(MACBOOK_SKIN)
    assert item is not None
    assert item["group"] == "Laptop accessories"
    assert item["is_accessory"] is True
    assert item["brand"] == "digi-tatoo"
    assert item["category"] == "Decals"
    assert set(item["compatible_with"]) == {"MacBook Pro", "MacBook"}
    assert item["device_family"] == []
    assert item["price"] == 19.99
    assert item["release_date"] == 1590710400  # 2020-05-29 UTC
    assert item["image"] == "https://example.com/skin.jpg"


def test_items_outside_our_groups_are_dropped():
    record = dict(MACBOOK_SKIN, categories=["Electronics", "Car & Vehicle Electronics", "Marine Electronics"])
    assert item_from_meta(record) is None


def test_main_product_gets_device_family_not_compatibility():
    record = dict(
        MACBOOK_SKIN,
        title="Apple MacBook Air 13-inch M2",
        categories=["Electronics", "Computers & Accessories", "Computers & Tablets", "Laptops"],
    )
    item = item_from_meta(record)
    assert item["group"] == "Laptops and tablets"
    assert item["is_accessory"] is False
    assert "MacBook Air" in item["device_family"]
    assert item["compatible_with"] == []


def test_group_rules_first_match_wins():
    assert group_of(["Electronics", "Computers & Accessories", "Tablet Accessories", "Tablets"]).name == (
        "Laptop accessories"
    )
    assert (
        group_of(["Electronics", "Headphones, Earbuds & Accessories", "Headphones & Earbuds"]).name
        == "Headphones"
    )
    earpads = group_of(["Electronics", "Headphones, Earbuds & Accessories", "Earpads"])
    assert earpads.name == "Audio accessories" and earpads.is_accessory
    internal = ["Electronics", "Computers & Accessories", "Computer Components", "Internal Components"]
    assert group_of(internal) is None  # CPUs, RAM, GPUs: outside our groups
    assert group_of([]) is None


def test_price_parsing_handles_dataset_variants():
    assert parse_price("None") is None
    assert parse_price(None) is None
    assert parse_price(98.49) == 98.49
    assert parse_price("$1,299.00") == 1299.0
    assert parse_price("0") is None


def test_date_parsing():
    assert parse_date("August 2, 2014") == 1406937600
    assert parse_date("not a date") is None
    assert parse_date(None) is None


def test_device_families():
    assert device_families("Case for iPhone 15 and iPad Air") == ["iPad", "iPhone"]
    assert device_families("Generic USB cable") == []


def test_review_to_interaction():
    row = interaction_from_review(HEADPHONES_REVIEW)
    assert row == {
        "user_id": "AG2L7H23R5LLKDKLBEF2Q3L2MVDA",
        "item_id": "B07CJYMRWM",
        "rating": 5.0,
        "timestamp": 1676601581,
        "purchase": True,
    }
    assert interaction_from_review({"rating": 5}) is None


def test_rating_scale():
    assert recombee_rating(1) == -1.0
    assert recombee_rating(3) == 0.0
    assert recombee_rating(5) == 1.0


def test_item_values_from_csv_row():
    row = {
        "item_id": "B1",
        "title": "T",
        "price": float("nan"),
        "categories": '["Electronics", "Laptops"]',
        "compatible_with": "[]",
        "device_family": '["MacBook"]',
        "is_accessory": False,
        "in_stock": True,
        "rating_count": 12.0,
        "release_date": float("nan"),
    }
    values = item_values(row)
    assert values["price"] is None
    assert values["categories"] == ["Electronics", "Laptops"]
    assert values["device_family"] == ["MacBook"]
    assert values["rating_count"] == 12
    assert values["release_date"] is None
    assert "item_id" not in values


def test_long_tail_is_measured_on_training_interactions():
    items = pd.DataFrame({"item_id": [f"I{i}" for i in range(7)]})
    # I0..I4 have 1..5 interactions, I5 has 50, I6 has none (cold)
    counts = {"I0": 1, "I1": 2, "I2": 3, "I3": 4, "I4": 5, "I5": 50}
    train = pd.DataFrame({"item_id": [i for i, n in counts.items() for _ in range(n)]})
    out = add_popularity(items, train, share=0.2).set_index("item_id")
    assert out.loc["I5", "interaction_count"] == 50
    assert out.loc["I6", "interaction_count"] == 0
    assert not out.loc["I6", "is_long_tail"]  # cold, not long tail
    assert out.loc["I0", "is_long_tail"] and not out.loc["I5", "is_long_tail"]
    values = item_values(out.reset_index().iloc[0].to_dict())
    assert values["is_long_tail"] is True and values["interaction_count"] == 1
