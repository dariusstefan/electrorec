"""Service tests with a fake Recombee client (no network)."""

import pandas as pd
from recombee_api_client.api_requests import (
    Batch,
    GetItemValues,
    GetUserValues,
    RecommendItemsToItem,
    RecommendItemsToUser,
    SetUserValues,
)
from recombee_api_client.exceptions import ResponseException

from electrorec.service import MISSING_SCENARIO_RETRY, RecommenderService
from scripts.evaluate import (
    CONFIGS,
    build_context,
    build_request,
    long_tail_share,
    metrics,
)
from scripts.split import leave_last_out


class FakeClient:
    def __init__(self, reject_logic=False, items=None, history=0, scenarios=None):
        self.sent = []
        self.reject_logic = reject_logic
        self.scenarios = scenarios  # None = every scenario exists
        self.items = items or {}
        self.history = history

    def send(self, request):
        self.sent.append(request)
        if isinstance(request, GetUserValues):
            return {}
        if isinstance(request, GetItemValues):
            return dict(self.items[request.item_id])
        if isinstance(request, Batch):
            rows = [{"itemId": "X", "timestamp": 1}] * self.history
            return [{"code": 200, "json": rows}] + [{"code": 200, "json": []}] * (len(request.requests) - 1)
        if isinstance(request, (RecommendItemsToUser, RecommendItemsToItem)):
            body = request.get_body_parameters()
            if "scenario" in body and self.scenarios is not None and body["scenario"] not in self.scenarios:
                raise ResponseException(request, 403, '{"message": "Scenario does not exist."}')
            if self.reject_logic and "logic" in body:
                raise ResponseException(request, 400, "unsupported logic")
            return {"recommId": "r-1", "recomms": [{"id": "A", "values": {"title": "Item A"}}]}
        return "ok"


def test_new_user_homepage_switches_to_cold_start_scenario():
    client = FakeClient(history=0)
    result = RecommenderService(client).recommend("u1", "homepage")
    assert result.scenario == "new-user"
    assert result.logic == "recombee:popular"
    assert result.notes and "Cold start" in result.notes[0]
    assert result.items == [{"id": "A", "title": "Item A"}]


def test_user_with_history_gets_homepage_scenario():
    result = RecommenderService(FakeClient(history=3)).recommend("u1", "homepage")
    assert result.scenario == "homepage"
    assert result.logic == "ecommerce:homepage"
    assert result.recomm_id == "r-1"


def test_rejected_logic_falls_back_to_default():
    client = FakeClient(reject_logic=True, items={"I1": {"group": "Headphones"}})
    result = RecommenderService(client).recommend("u1", "product-similar", item_id="I1")
    assert result.error is None
    assert result.logic is None
    assert "rejected" in result.notes[-1]
    assert result.filter == "'in_stock' == true and 'group' == \"Headphones\""


def test_missing_scenario_retries_without_it_and_remembers():
    client = FakeClient(history=0, scenarios=set())
    service = RecommenderService(client)
    result = service.recommend("u1", "homepage")
    assert result.error is None
    assert result.items == [{"id": "A", "title": "Item A"}]
    assert any("Admin UI" in note for note in result.notes)
    assert "new-user" in service.missing_scenarios
    recs = [r for r in client.sent if isinstance(r, RecommendItemsToUser)]
    assert len(recs) == 2 and "scenario" not in recs[1].get_body_parameters()

    client.sent.clear()
    service.recommend("u1", "homepage")
    recs = [r for r in client.sent if isinstance(r, RecommendItemsToUser)]
    assert len(recs) == 1 and "scenario" not in recs[0].get_body_parameters()


def test_a_scenario_created_later_is_used_after_the_retry_window():
    client = FakeClient(history=0, scenarios=set())
    service = RecommenderService(client)
    service.recommend("u1", "homepage")
    assert "new-user" in service.missing_scenarios

    client.scenarios = {"new-user"}  # someone creates it in the Admin UI
    service.missing_scenarios["new-user"] -= MISSING_SCENARIO_RETRY + 1
    client.sent.clear()
    result = service.recommend("u1", "homepage")
    recs = [r for r in client.sent if isinstance(r, RecommendItemsToUser)]
    assert len(recs) == 1 and recs[0].get_body_parameters()["scenario"] == "new-user"
    assert not any("Admin UI" in note for note in result.notes)


def test_missing_scenario_and_rejected_logic_both_fall_back():
    client = FakeClient(history=0, scenarios=set(), reject_logic=True)
    result = RecommenderService(client).recommend("u1", "homepage")
    assert result.error is None
    assert result.logic is None
    assert result.items


def test_buying_a_main_product_records_group_and_device():
    client = FakeClient(items={"L1": {"group": "Laptops and tablets", "device_family": ["MacBook Air"]}})
    RecommenderService(client).purchase("u1", "L1")
    update = next(r for r in client.sent if isinstance(r, SetUserValues))
    values = update.get_body_parameters()
    assert values["last_purchase_group"] == "Laptops and tablets"
    assert values["owned_devices"] == ["MacBook Air"]


def test_leave_last_out_split():
    df = pd.DataFrame(
        {
            "user_id": ["a", "a", "a", "b"],
            "item_id": ["1", "2", "3", "9"],
            "rating": [5, 4, 3, 5],
            "timestamp": [10, 30, 20, 5],
            "purchase": [True, True, False, True],
        }
    )
    train, test = leave_last_out(df)
    assert test.to_dict("records") == [
        {"user_id": "a", "item_id": "2", "rating": 4, "timestamp": 30, "purchase": True}
    ]
    assert len(train) == 3  # user b has one interaction, so it stays in train


def test_metrics():
    result = metrics({"u1": ["x", "y"], "u2": ["z"]}, {"u1": "y", "u2": "q"}, k=10, catalog=10)
    assert result["HitRate@10"] == 0.5
    assert round(result["NDCG@10"], 4) == round(0.5 / 1.5849625, 4)
    assert result["MRR"] == 0.25
    assert result["coverage"] == 0.3


def test_long_tail_share():
    assert long_tail_share({"u1": ["A", "B"], "u2": ["B", "C"]}, {"B"}) == 0.5
    assert long_tail_share({}, {"B"}) == 0.0


def _eval_context():
    train = pd.DataFrame(
        {
            "user_id": ["u1", "u1", "u1", "u2"],
            "item_id": ["H1", "H2", "L1", "L1"],
            "timestamp": [1, 2, 3, 5],
        }
    )
    items = pd.DataFrame(
        {
            "item_id": ["H1", "H2", "L1"],
            "group": ["Headphones", "Headphones", "Laptops and tablets"],
            "brand": ["sony", "sony", "apple"],
        }
    )
    return build_context(train, items)


def test_eval_context_from_training_history():
    context = _eval_context()
    assert context.last_item == {"u1": "L1", "u2": "L1"}
    assert context.top_group["u1"] == "Headphones"
    assert context.top_brand["u1"] == "sony"


def test_eval_requests_per_kind():
    context = _eval_context()
    by_name = {c.name: c for c in CONFIGS}

    item = build_request(by_name["product: similar"], "u1", 10, context)
    assert isinstance(item, RecommendItemsToItem) and item.item_id == "L1"
    assert item.get_body_parameters()["scenario"] == "offline-eval-item"

    bare = build_request(by_name["new-user: no answers"], "u1", 10, context).get_body_parameters()
    assert bare["filter"] == "'in_stock' == true" and "booster" not in bare

    full = build_request(by_name["new-user: group+brand"], "u1", 10, context).get_body_parameters()
    assert full["logic"] == "recombee:popular"
    assert "'group' in {\"Headphones\"}" in full["filter"]
    assert "'brand' in {\"sony\"}" in full["booster"]


def test_persona_description_shows_the_whole_rating_picture():
    from scripts.pick_personas import describe

    rows = pd.DataFrame({"group": ["Headphones"] * 3 + ["Peripherals"], "rating": [5.0, 4.0, 1.0, 4.0]})
    assert describe(rows) == (
        "4 interactions (3 in Headphones, 1 in Peripherals); average 3.5★, 1 of 4 at 1–2★"
    )
    assert describe(rows.assign(rating=5.0)).endswith("average 5.0★, none at 1–2★")
