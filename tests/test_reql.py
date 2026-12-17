from electrorec.reql import as_timestamp, build_booster, build_filter, reql_set
from electrorec.scenarios import SCENARIOS

NOW = 1_800_000_000
DAY = 86_400


def test_homepage_filter_for_user_without_profile_is_only_stock():
    assert build_filter(SCENARIOS["homepage"], {}, now=NOW) == "'in_stock' == true"


def test_homepage_filter_with_budget_and_recent_laptop_purchase():
    profile = {
        "budget_max": 600,
        "last_purchase_group": "Laptops and tablets",
        "last_purchase_ts": NOW - 5 * DAY,
    }
    assert build_filter(SCENARIOS["homepage"], profile, now=NOW) == (
        "'in_stock' == true and ('price' == null or 'price' <= 600)" " and 'group' != \"Laptops and tablets\""
    )


def test_recent_purchase_rule_expires_after_30_days():
    profile = {"last_purchase_group": "Laptops and tablets", "last_purchase_ts": NOW - 31 * DAY}
    assert "group" not in build_filter(SCENARIOS["homepage"], profile, now=NOW)


def test_new_user_filter_uses_onboarding_groups():
    profile = {"preferred_groups": ["Headphones"], "budget_max": 150}
    assert build_filter(SCENARIOS["new-user"], profile, now=NOW) == (
        "'in_stock' == true and 'group' in {\"Headphones\"} and ('price' == null or 'price' <= 150)"
    )


def test_item_scenarios_use_context_item_values():
    item = {"group": "Headphones"}
    assert build_filter(SCENARIOS["product-similar"], {}, item, now=NOW) == (
        "'in_stock' == true and 'group' == \"Headphones\""
    )
    assert build_filter(SCENARIOS["product-accessories"], {}, item, now=NOW) == (
        "'in_stock' == true and 'is_accessory' == true"
    )


def test_boosters_multiply_and_skip_missing_inputs():
    profile = {"preferred_brands": ["Sony", "bose"], "owned_devices": ["MacBook"]}
    booster = build_booster(SCENARIOS["homepage"], profile, now=NOW)
    assert booster == (
        '(if \'brand\' in {"bose", "sony"} then 1.5 else 1)'
        " * (if size('compatible_with' & {\"MacBook\"}) > 0 then 2 else 1)"
        f" * (if 'release_date' != null and 'release_date' > {NOW - 30 * DAY} then 1.3 else 1)"
        " * (if 'is_long_tail' == true then 1.2 else 1)"
    )
    assert build_booster(SCENARIOS["new-user"], {}, now=NOW) is None


def test_device_booster_includes_the_viewed_item_family():
    booster = build_booster(SCENARIOS["product-accessories"], {}, {"device_family": ["MacBook Air"]}, now=NOW)
    assert booster == "(if size('compatible_with' & {\"MacBook Air\"}) > 0 then 2 else 1)"


def test_strings_are_escaped():
    assert reql_set(['say "hi"']) == '{"say \\"hi\\""}'


def test_timestamps_from_recombee():
    assert as_timestamp(1700000000) == 1700000000.0
    assert as_timestamp("2023-11-14T22:13:20Z") == 1700000000.0
    assert as_timestamp(None) is None


def test_long_tail_booster_uses_subset_flag():
    booster = build_booster(SCENARIOS["homepage"], extra=("long_tail",), now=0)
    assert "(if 'is_long_tail' == true then 1.2 else 1)" in booster
    assert "rating_count" not in booster


def test_new_arrivals_keeps_only_recent_products_and_boosts_chosen_groups():
    profile = {"preferred_groups": ["Headphones"], "preferred_brands": ["sony"]}
    now = 100 * 86_400
    flt = build_filter(SCENARIOS["new-arrivals"], profile, now=now)
    assert flt == "'in_stock' == true and ('release_date' != null and 'release_date' > 6048000)"
    booster = build_booster(SCENARIOS["new-arrivals"], profile, now=now)
    assert booster.startswith("(if 'group' in {\"Headphones\"} then 1.5 else 1) * ")


def test_homepage_boosts_the_long_tail():
    booster = build_booster(SCENARIOS["homepage"], {}, now=NOW)
    assert "(if 'is_long_tail' == true then 1.2 else 1)" in booster
