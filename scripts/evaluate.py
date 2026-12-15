"""Offline evaluation: does each configuration put the user's held-out last item in the top 10?

For a sample of test users we ask Recombee for K recommendations under several configurations and
compute HitRate@K (= Recall@K with one held-out item), Precision@K, NDCG@K, MRR, catalog coverage,
the share of recommended slots that go to long-tail items, and HitRate@K on two groups of users:
those whose next item was an accessory bought after a main product, and those whose next item is in
the group their simulated onboarding answer names.

Three kinds of configuration, all scored against the same held-out item:
  user        homepage-style requests (RecommendItemsToUser)
  item        product-page requests: the user's last training item is the product being viewed
              (RecommendItemsToItem), the held-out item is what they went to next
  onboarding  cold start: popular items with the new-user scenario's filter and booster, built
              from simulated onboarding answers (the user's most frequent group / brand in train)

Requests use the scenarios "offline-eval" (Items to User) and "offline-eval-item" (Items to Item)
when they exist in the Admin UI, keeping them out of the demo scenarios' KPIs.

Requests count toward the Recombee plan quota: users x configurations (default 1,000 x 10).
"""

from __future__ import annotations

import argparse
import math
import sys
from dataclasses import dataclass

import pandas as pd
from recombee_api_client.api_requests import Batch, RecommendItemsToItem, RecommendItemsToUser

from electrorec.config import ITEMS_CSV, REPORTS_DIR, TEST_CSV, TRAIN_CSV, get_client
from electrorec.recombee_io import add_popularity, read_items
from electrorec.reql import build_booster, build_filter
from electrorec.scenarios import SCENARIOS, Scenario


@dataclass(frozen=True)
class Config:
    name: str
    logic: str
    diversity: float | None = None
    boosters: tuple[str, ...] = ()
    note: str = ""
    kind: str = "user"  # user | item | onboarding
    answers: tuple[str, ...] = ()  # onboarding answers to simulate: "groups", "brands"


CONFIGS = (
    Config("popular", "recombee:popular", note="baseline: same list for everyone"),
    Config("personal", "recombee:personal", note="pure collaborative filtering"),
    Config("homepage", "ecommerce:homepage", note="main hybrid"),
    Config("homepage+diversity", "ecommerce:homepage", diversity=0.3, note="diversity 0.3"),
    Config("homepage+long-tail", "ecommerce:homepage", boosters=("long_tail",), note="long-tail booster"),
    Config("product: similar", "ecommerce:similar-products", kind="item", note="product page, similar"),
    Config("product: cross-sell", "ecommerce:cross-sell", kind="item", note="product page, accessories"),
    Config("new-user: no answers", "recombee:popular", kind="onboarding", note="cold start, in stock only"),
    Config(
        "new-user: group",
        "recombee:popular",
        kind="onboarding",
        answers=("groups",),
        note="cold start, onboarding group",
    ),
    Config(
        "new-user: group+brand",
        "recombee:popular",
        kind="onboarding",
        answers=("groups", "brands"),
        note="cold start, onboarding group and brand",
    ),
)


@dataclass
class Context:
    """What each kind of configuration needs to know about a test user, all from train.csv."""

    last_item: dict[str, str]  # user -> most recent training item (the "product page" they are on)
    top_group: dict[str, str]  # user -> most frequent group (simulated onboarding answer)
    top_brand: dict[str, str]  # user -> most frequent brand


def build_context(train: pd.DataFrame, items: pd.DataFrame) -> Context:
    rows = train.merge(items[["item_id", "group", "brand"]], on="item_id", how="left")
    last = rows.sort_values("timestamp").groupby("user_id")["item_id"].last()

    def most_frequent(column: str) -> dict[str, str]:
        known = rows.dropna(subset=[column])
        counts = known.groupby(["user_id", column]).size().reset_index(name="n")
        top = counts.sort_values(["user_id", "n", column], ascending=[True, False, True])
        return top.drop_duplicates("user_id").set_index("user_id")[column].to_dict()

    return Context(last.to_dict(), most_frequent("group"), most_frequent("brand"))


def onboarding_profile(config: Config, user: str, context: Context) -> dict:
    profile: dict = {}
    if "groups" in config.answers and user in context.top_group:
        profile["preferred_groups"] = [context.top_group[user]]
    if "brands" in config.answers and user in context.top_brand:
        profile["preferred_brands"] = [context.top_brand[user]]
    return profile


def metrics(
    recommended: dict[str, list[str]], truth: dict[str, str], k: int, catalog: int
) -> dict[str, float]:
    hits, ndcg, rr = 0, 0.0, 0.0
    distinct: set[str] = set()
    for user, held_out in truth.items():
        items = recommended.get(user, [])[:k]
        distinct.update(items)
        if held_out in items:
            rank = items.index(held_out) + 1
            hits += 1
            ndcg += 1 / math.log2(rank + 1)
            rr += 1 / rank
    n = max(len(truth), 1)
    return {
        f"HitRate@{k}": hits / n,
        f"Precision@{k}": hits / (n * k),
        f"NDCG@{k}": ndcg / n,
        "MRR": rr / n,
        "coverage": len(distinct) / max(catalog, 1),
    }


def long_tail_share(recommended: dict[str, list[str]], long_tail: set[str]) -> float:
    """Fraction of all recommended slots that went to long-tail items."""
    slots = [item for items in recommended.values() for item in items]
    return sum(item in long_tail for item in slots) / max(len(slots), 1)


EVAL_SCENARIO = "offline-eval"
EVAL_ITEM_SCENARIO = "offline-eval-item"
_missing_scenarios: set[str] = set()  # scenarios Recombee said were not created in the Admin UI


def _missing_scenario(response: dict) -> bool:
    body = response.get("json") or {}
    return int(response.get("code", 0)) in (403, 404) and "scenario does not exist" in str(body).lower()


def build_request(config: Config, user: str, k: int, context: Context | None):
    scenario = EVAL_ITEM_SCENARIO if config.kind == "item" else EVAL_SCENARIO
    kwargs: dict = {"logic": config.logic}
    if scenario not in _missing_scenarios:
        kwargs["scenario"] = scenario
    if config.diversity is not None:
        kwargs["diversity"] = config.diversity

    if config.kind == "item":
        return RecommendItemsToItem(context.last_item[user], user, k, **kwargs)
    if config.kind == "onboarding":
        # The app's own new-user rules (in stock, preferred groups, brand booster).
        profile = onboarding_profile(config, user, context)
        flt = build_filter(SCENARIOS["new-user"], profile)
        bst = build_booster(SCENARIOS["new-user"], profile)
    else:
        flt = None
        bst = build_booster(Scenario(EVAL_SCENARIO, "", "user", config.logic), extra=config.boosters)
    if flt:
        kwargs["filter"] = flt
    if bst:
        kwargs["booster"] = bst
    return RecommendItemsToUser(user, k, **kwargs)


def run_config(
    client, config: Config, users: list[str], k: int, chunk: int, context: Context | None = None
) -> dict[str, list[str]]:
    if config.kind == "item":
        users = [u for u in users if u in context.last_item]
    scenario = EVAL_ITEM_SCENARIO if config.kind == "item" else EVAL_SCENARIO
    out: dict[str, list[str]] = {}
    for start in range(0, len(users), chunk):
        part = users[start : start + chunk]
        responses = client.send(Batch([build_request(config, u, k, context) for u in part]))
        if scenario not in _missing_scenarios and responses and _missing_scenario(responses[0]):
            print(
                f"  scenario '{scenario}' is not created in the Recombee Admin UI; "
                "continuing without a scenario"
            )
            _missing_scenarios.add(scenario)
            responses = client.send(Batch([build_request(config, u, k, context) for u in part]))
        for user, response in zip(part, responses, strict=True):
            body = response.get("json") or {}
            if int(response.get("code", 0)) == 200:
                out[user] = [r["id"] for r in body.get("recomms", [])]
            elif len(out) == 0 and start == 0:
                print(f"  {config.name}: {response.get('code')} {body}")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--users", type=int, default=1000, help="number of test users to sample")
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--configs", nargs="*", help="subset of configuration names to run")
    args = parser.parse_args(argv)

    test = pd.read_csv(TEST_CSV, dtype={"user_id": str, "item_id": str})
    test = test.sample(n=min(args.users, len(test)), random_state=args.seed)
    truth = dict(zip(test["user_id"], test["item_id"], strict=True))
    train = pd.read_csv(TRAIN_CSV, dtype={"user_id": str, "item_id": str})
    items = add_popularity(read_items(ITEMS_CSV), train)
    catalog = len(items)
    long_tail = set(items.loc[items["is_long_tail"], "item_id"])
    context = build_context(train, items)
    is_accessory = items.set_index("item_id")["is_accessory"].astype(bool).to_dict()
    # Users who were on a main product and went on to an accessory: the cross-sell case.
    to_accessory = {
        u: t
        for u, t in truth.items()
        if u in context.last_item
        and not is_accessory.get(context.last_item[u], True)
        and is_accessory.get(t, False)
    }
    print(f"{len(to_accessory):,} of {len(truth):,} test users went from a main product to an accessory")
    # Users whose next item is in the group their simulated onboarding answer names.
    group_of = items.set_index("item_id")["group"].to_dict()
    answer_matches = {u: t for u, t in truth.items() if group_of.get(t) == context.top_group.get(u)}
    print(f"{len(answer_matches):,} of {len(truth):,} test users' next item is in their onboarding group")
    client = get_client()

    rows = []
    for config in CONFIGS:
        if args.configs and config.name not in args.configs:
            continue
        print(f"evaluating {config.name} on {len(truth):,} users...")
        recommended = run_config(client, config, list(truth), args.k, chunk=100, context=context)
        row = {
            "configuration": config.name,
            "logic": config.logic,
            "note": config.note,
            "answered": len(recommended),
            **metrics(recommended, truth, args.k, catalog),
            "long_tail_share": long_tail_share(recommended, long_tail),
            f"HitRate@{args.k} main->accessory": metrics(recommended, to_accessory, args.k, catalog)[
                f"HitRate@{args.k}"
            ],
            f"HitRate@{args.k} answer matches": metrics(recommended, answer_matches, args.k, catalog)[
                f"HitRate@{args.k}"
            ],
        }
        rows.append(row)

    table = pd.DataFrame(rows)
    out_path = REPORTS_DIR / "offline_results.csv"
    if args.configs and out_path.exists():
        # Re-running some configurations replaces only their rows; the others stay as they were.
        old = pd.read_csv(out_path)
        table = pd.concat([old[~old["configuration"].isin(table["configuration"])], table])
        order = {c.name: i for i, c in enumerate(CONFIGS)}
        table = table.sort_values("configuration", key=lambda col: col.map(order)).reset_index(drop=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    table.to_csv(out_path, index=False)
    with pd.option_context("display.float_format", "{:.4f}".format, "display.width", 160):
        print(table.drop(columns=["note", "logic"]).to_string(index=False))
    print(f"-> {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
