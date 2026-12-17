# ElectroRec

A recommender system for an electronics shop, built on [Recombee](https://www.recombee.com/) and the
[Amazon Reviews 2023](https://amazon-reviews-2023.github.io/) Electronics dataset.
Project for the *Sisteme de Recomandare* course, Stage 2.

**Recommender type:** hybrid Recombee configuration. Collaborative filtering and content-based models
come from Recombee logics (`ecommerce:homepage`, `ecommerce:similar-products`, `ecommerce:cross-sell`,
`recombee:popular`); our own business rules are added to every request as ReQL filters and boosters,
built from the user's profile.

Authors: Stefan Darius, Andrei Vasilescu.

## How it works

```
Amazon Reviews 2023 ──► scripts (subset, 5-core, split) ──► Recombee (items, users, interactions, models)
                                                                ▲            │
Streamlit shop ◄──► electrorec.service (scenario, ReQL) ────────┘  requests  │ lists + recommId
                                                                ◄────────────┘
```

* `scripts/` load the data once.
* `electrorec/service.py` handles every recommendation: it picks the scenario, switches a user with no
  history to the cold-start scenario, builds the ReQL filter and booster, and returns the explanation that
  the app's **"Why these?"** panel shows.
* Every click on a recommendation is sent back with its `recommId`, so Recombee reports CTR per scenario.

### Scenarios

| Scenario | Page | Endpoint | Logic | Filter rules | Boosters |
| --- | --- | --- | --- | --- | --- |
| `homepage` | Home (user with history) | RecommendItemsToUser | `ecommerce:homepage` | in stock, budget, no repeat of a main product bought in the last 30 days | brands ×1.5, compatible devices ×2, new items ×1.3, long tail ×1.2 |
| `new-user` | Home (no history) | RecommendItemsToUser | `recombee:popular` | in stock, onboarding groups, budget | brands ×1.5 |
| `new-arrivals` | Home, below the main list, when there are products added in the last 30 days | RecommendItemsToUser | `recombee:personal` | in stock, released in the last 30 days, budget | onboarding groups ×1.5, brands ×1.5, compatible devices ×2 |
| `product-similar` | Product | RecommendItemsToItem | `ecommerce:similar-products` | in stock, same group | new items ×1.3 |
| `product-accessories` | Product | RecommendItemsToItem | `ecommerce:cross-sell` | in stock, accessories only | compatible devices ×2 |
| `cart` | Cart | RecommendItemsToItem (last cart item) | `ecommerce:cross-sell` | in stock, budget, other groups | compatible devices ×2 |
| `search` | Search | SearchItems | default (personalized) | in stock | brands ×1.5 |

The table lives in [`electrorec/scenarios.py`](electrorec/scenarios.py); the ReQL builder is
[`electrorec/reql.py`](electrorec/reql.py). If Recombee rejects a logic for an endpoint, the service retries
with the scenario's default model and says so in the "Why these?" panel.

`new-arrivals` exists because of item cold start. Recombee's recommendation models only include a product
after they retrain with it, so a product added through Admin is not returned by the other scenarios at
first, not even in the top 50 (tested), and a booster cannot help, because it only reorders the items
Recombee already returns. Search finds the new product right away, and a request whose filter allows only
recent products returns it with any logic. The dataset's products all have old release dates, so this
section only appears once a product has been added.

Example of what the service sends for a user with a 600 USD budget, who likes Lenovo and Logitech and bought
a laptop 5 days ago:

```text
filter:  'in_stock' == true and ('price' == null or 'price' <= 600) and 'group' != "Laptops and tablets"
booster: (if 'brand' in {"lenovo", "logitech"} then 1.5 else 1) * (if 'release_date' != null and 'release_date' > <now - 30 days> then 1.3 else 1)
```

### User model

Stored in Recombee as user properties and interactions; the app keeps only the current user ID, the cart
and recent `recommId`s in its session. No names or emails are collected.

| Data | Source | Used for |
| --- | --- | --- |
| `preferred_groups`, `budget_max`, `preferred_brands`, `owned_devices` | onboarding questions | filters and boosters |
| `last_purchase_group`, `last_purchase_ts` | buying a main product | 30-day "no second laptop" rule |
| `owned_devices` (extended) | buying a laptop/tablet adds its device family | accessory compatibility booster |
| detail views, cart additions, bookmarks, purchases, ratings | app events + dataset | collaborative filtering |

Anonymous visitors get a random ID; "create account" in the Admin page calls `MergeUsers`, so their history
moves to the account.

### Data pipeline

Amazon 1–5 star ratings become Recombee ratings with `(stars − 3) / 2` (1★ = −1, 3★ = 0, 5★ = +1).
A review with `verified_purchase = true` also becomes an `AddPurchase`. Items are kept if their category path
falls into one of six product groups:

| Group | Category levels matched | Role |
| --- | --- | --- |
| Laptops and tablets | Laptops, Tablets | main product |
| Headphones | Headphones & Earbuds | main product |
| Data storage | Data Storage | main product |
| Laptop accessories | Laptop Accessories, Tablet Accessories | accessory |
| Audio accessories | rest of Headphones, Earbuds & Accessories | accessory |
| Peripherals | Keyboards, Mice & Accessories; USB Hubs; Hard Drive Accessories | accessory |

The subset is 5-core (every user and item has at least 5 reviews) and is sized for the Recombee free plan
(under 20,000 items, 100,000 interactions and 20,000 active users a month). A few items without any
interactions are added on purpose, for the item cold-start demo. Each item property and its source field is
listed in [`electrorec/schema.py`](electrorec/schema.py) and [`electrorec/transform.py`](electrorec/transform.py).

To keep the 5-core intact while shrinking, `build_subset` first keeps the 3,000 most-reviewed items and then
removes users in small random steps, re-applying the 5-core after each step. Removing most users in one step
would leave every item under 5 reviews and the whole core would collapse.

**Subset built from the metadata and the first 1.5 GB of reviews** (`reports/subset_stats.json`):

| | Count |
| --- | --- |
| Items in our six groups (whole catalog) | 459,545 |
| Reviews of those items read | 2,797,210 |
| After 5-core | 569,636 reviews · 27,039 items · 73,887 users |
| **Final subset** | **38,960 reviews · 5,679 users · 2,331 items** |
| Items added without interactions (cold start) | 200 |
| Recombee interactions (ratings + verified purchases) | 74,712 (63,742 uploaded for training) |
| Items with no price in the data | 709 |
| Ratings 5★ / 4★ / 3★ / 2★ / 1★ | 25,522 / 6,354 / 2,877 / 1,759 / 2,448 |

| Group | Items |
| --- | --- |
| Laptop accessories | 713 |
| Peripherals | 546 |
| Headphones | 534 |
| Data storage | 412 |
| Audio accessories | 187 |
| Laptops and tablets | 139 |

**Edge cases found in the real data**

* `price` is missing for 709 of 2,531 items, so price filters always let `null` through.
* Some source categories are wrong. A camping lantern and a TV wall mount sit under
  *Headphones, Earbuds & Accessories > Adapters*, and a headphone splitter sits under *Earbud Headphones*.
  Our rules follow the source categories, so these items show up in the audio groups.
* `main_category` is unreliable (a watch band is tagged "AMAZON FASHION"), so only `categories` is used.
* Brands come from `details.Brand`, then `details.Manufacturer`, then `store`, and are lower-cased; some stores
  have long names ("sennheiser professional audio").
* Reviews are in milliseconds; a user may review the same item twice (the latest review is kept).

## Setup

Requirements: Python 3.11+, a free [Recombee](https://www.recombee.com/) account with one database.

```bash
git clone <this repository> electrorec && cd electrorec
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then fill in RECOMBEE_DB_ID, RECOMBEE_PRIVATE_TOKEN, RECOMBEE_REGION
```

### Create the scenarios in the Recombee Admin UI

Recombee does not let the API create scenarios, so add these once in the Admin UI of your database
(**Scenarios → Create scenario**; the names must match exactly):

| Scenario | Type in the Admin UI |
| --- | --- |
| `homepage` | Items to User |
| `new-user` | Items to User |
| `new-arrivals` | Items to User |
| `product-similar` | Items to Item |
| `product-accessories` | Items to Item |
| `cart` | Items to Item |
| `search` | Search Items |
| `offline-eval` | Items to User |
| `offline-eval-item` | Items to Item |

The app sends the logic, filter and booster with every request, so the scenarios can be left with their
default settings: they are there so Recombee reports CTR and other KPIs per scenario. If one is missing,
the app and `evaluate` still work: they send that request without a scenario and say so in the
"Why these?" panel or the console.

## Build the data and load Recombee

Run from the repository root, in this order:

```bash
python -m scripts.download --reviews-mb 1500   # metadata (1.3 GB) + first 1.5 GB of reviews; omit the flag for all 6.5 GB
python -m scripts.build_subset                 # items.csv + interactions.csv (about 1 minute)
python -m scripts.split                        # train.csv / test.csv, last interaction per user held out
python -m scripts.setup_recombee               # item and user properties (add --reset to wipe the database)
python -m scripts.load_recombee                # items, then ratings + purchases in Batch calls
python -m scripts.pick_personas                # data/demo_users.json
```

`build_subset --show-categories 400` prints the most frequent category paths, which is how the group rules
were checked. `load_recombee --dry-run` shows what would be sent without contacting Recombee.
Give Recombee some time after the first upload to train its models before the demo.

## Run the app

```bash
streamlit run app/Home.py
```

Pages: Home, Browse, Search, Cart, Onboarding, Demo users (dataset personas), Admin (add a new product,
turn the visitor into an account). The sidebar switches users and shows the profile and recent activity
stored in Recombee.

### Demo flows

1. **Cold start.** "New anonymous visitor" → Home shows `new-user` (popular items). Fill in Onboarding
   (e.g. Headphones, budget 150, Sony + Bose) → Home changes immediately.
2. **Interest evolves.** Open three laptops, going back Home after each: the scenario switches to
   `homepage` and the "How the homepage changed" panel shows the lists side by side.
3. **Purchase → accessories.** Buy a laptop: other laptops disappear from Home for 30 days, accessories
   take over, and accessories compatible with its device family are boosted.
4. **Warm start.** Demo users → pick a persona; its history is in the sidebar and Home follows it.
5. **New item (item cold start).** Admin → create a product with properties only (the default is a Sony
   WH-1000XM6). Home → it is in "New arrivals"; searching for it finds it first; "Open" it and its
   "Similar products" come from its properties alone (eight Sony noise-cancelling headphones). Recombee's
   other lists include it only after its models retrain, which takes longer than a demo.
6. **Cart and account.** Add a product to the cart → the Cart page suggests complements from other
   groups → buy everything. Admin → "Create account and merge history" moves the visitor's history to
   the account.

Before presenting: every click goes to the live database, and Recombee weights recent activity, so the
items clicked during rehearsals become "Popular right now" for every new visitor. Rehearse with a few
different products, and merge rehearsal visitors into a test account rather than `account-demo`.

## Offline evaluation

```bash
python -m scripts.evaluate --users 1000
```

For 1,000 test users the script asks for 10 recommendations under ten configurations and reports
HitRate@10 (equal to Recall@10 with one held-out item), Precision@10, NDCG@10, MRR, catalog coverage and
long-tail share in `reports/offline_results.csv`. Every configuration is scored against the same held-out
item, from three angles:

* **Homepage** (`RecommendItemsToUser`): the user's whole history is known.
* **Product page** (`RecommendItemsToItem`): the user is on their last training item; the held-out item is
  where they went next.
* **Cold start**: popular items with the app's new-user filter and booster, built from simulated onboarding
  answers (the user's most frequent group and brand in `train.csv`).

`python -m scripts.evaluate --configs "product: similar"` re-runs only the named configurations and
updates their rows. Search is not evaluated offline: the Amazon reviews contain no search queries, so it
is judged in the live demo and by its CTR in the Recombee Admin UI.

Only `train.csv` is uploaded to Recombee, so the held-out item is never in the data the models see.
With one held-out item per user, Precision@10 is always HitRate@10 / 10.

### Homepage

Results (run on 2026-12-15, 1,000 test users, 2,531-item catalog). "Long-tail share" is the fraction of
all recommended slots that went to long-tail items: items with interactions, but among the
least-interacted 20% in `train.csv` (593 items, at most 5 interactions each).

| Configuration | Logic | HitRate@10 | NDCG@10 | MRR | Coverage | Long-tail share |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| popular (baseline) | `recombee:popular` | 0.037 | 0.019 | 0.013 | 0.6% | 0.0% |
| personal | `recombee:personal` | **0.055** | **0.028** | 0.020 | 51.2% | 7.4% |
| homepage (main hybrid) | `ecommerce:homepage` | 0.054 | **0.028** | 0.020 | 51.3% | 7.5% |
| homepage + diversity 0.3 | `ecommerce:homepage` | **0.055** | **0.028** | 0.020 | 51.1% | 7.4% |
| homepage + long-tail booster | `ecommerce:homepage` | 0.053 | 0.027 | 0.019 | 37.2% | **34.7%** |

What the table shows:

* **Personalization beats popularity.** The personalized models find the held-out item about 1.5× as
  often as the popular baseline (0.053–0.055 vs 0.037, NDCG 0.028 vs 0.019). They also use about half of
  the catalog across users, against 14 items (0.6%) for the popular list, which never shows a long-tail item.
* **The personalized configurations are tied on accuracy.** With 1,000 users the standard error of
  HitRate is about 0.007, so 0.053, 0.054 and 0.055 are not different. Diversity 0.3 makes each list more
  varied at no measurable cost.
* **The long-tail booster multiplies long-tail exposure by 4.6 at no measurable cost in accuracy.** Its
  price is coverage: the boosted items are a quarter of the catalog, so lists for different users draw
  more on the same set and fewer distinct items are shown overall (37% vs 51%). The factor (×1.2 in
  [`reql.py`](electrorec/reql.py)) is the knob for this trade-off. Because accuracy holds, the app's
  `homepage` scenario uses this booster.
* **Why the long tail is measured on our data.** The first version boosted items with fewer than 20
  Amazon ratings. The subset keeps the most-reviewed products (median 3,012 Amazon ratings), so only 91
  items qualified and 89 of them were cold items with no interactions at all: the booster pushed the same
  new items to everyone and lowered HitRate to 0.047. `load_recombee` now stores `interaction_count` and
  `is_long_tail`, computed from `train.csv`, as item properties; cold items are covered separately by the
  novelty booster and the new-item flow.

### Product page

| Configuration | Logic | HitRate@10 | NDCG@10 | Coverage | Long-tail share | HitRate@10, main product → accessory (219 users) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| popular, in stock (baseline) | `recombee:popular` | 0.035 | 0.018 | 0.6% | 0.0% | 0.059 |
| similar products | `ecommerce:similar-products` | **0.046** | 0.025 | **70.1%** | **19.3%** | 0.009 |
| cross-sell | `ecommerce:cross-sell` | 0.043 | 0.025 | 13.0% | 0.2% | 0.046 |

* **One product is almost as informative as the whole history.** Similar products, which only know the
  page the user is on, reach 0.046 against 0.054 for the homepage. They are also the most varied list in
  the project: 70% of the catalog and a fifth of all slots going to long-tail items.
* **Cross-sell does its job where similar products cannot.** For the 219 users who went from a main
  product to an accessory, cross-sell finds it 5× as often as similar products (0.046 vs 0.009), which
  stay inside the product's own group. Its coverage is low (13%) because the complements of a product
  are a small, stable set.
* **It does not beat popularity on that group, though.** With 219 users the standard error is about
  0.015, so 0.046 and 0.059 are tied: half of all next items are accessories, and the most popular items
  are cheap accessories (memory cards, hubs, mice). The test sends the plain logic; the app's cart and
  accessories scenarios also keep only accessories and boost those compatible with the user's devices.

### Cold start

| Configuration | HitRate@10 | NDCG@10 | Coverage | HitRate@10 when the answer matches (357 users) |
| --- | ---: | ---: | ---: | ---: |
| new user, no answers (in stock only) | **0.035** | **0.018** | 0.6% | 0.028 |
| new user, group answered | 0.033 | 0.017 | 3.0% | **0.092** |
| new user, group and brand answered | 0.032 | 0.017 | **5.9%** | 0.090 |

* **When the onboarding answer is right, it more than triples the hit rate** (0.028 → 0.092, 10 vs 33
  hits out of 357). This is what the four onboarding questions are for.
* **Across all users it gives no gain**, because the simulated answer is a weak proxy: the group a user
  reviewed most is the group of their next item only 36% of the time, and for the other 64% the group
  filter removes the right item. A real visitor answers about what they are shopping for now, so in the
  app the answer should match more often than here.
* **The brand answer adds nothing measurable** (only 4% of next items match both the top group and the
  top brand), but each extra answer makes lists more personal: coverage grows from 14 items (0.6%) to 150
  (5.9%) of the catalog.
* "No answers" scores slightly below plain popular (0.035 vs 0.037) because the app hides out-of-stock
  items, and about one in ten items is marked out of stock.

## Development

```bash
pytest          # unit tests: mapping rules, ReQL builder, service with a fake client, metrics
ruff check .
black --check .
```

## Repository layout

```
electrorec/
├── electrorec/            the recommender itself: shared by the scripts, the app and the tests
│   ├── config.py
│   ├── schema.py
│   ├── transform.py
│   ├── scenarios.py
│   ├── reql.py
│   ├── service.py
│   └── recombee_io.py
├── scripts/               one command per pipeline step, run as `python -m scripts.<name>`
│   ├── download.py
│   ├── build_subset.py
│   ├── split.py
│   ├── setup_recombee.py
│   ├── load_recombee.py
│   ├── pick_personas.py
│   └── evaluate.py
├── app/                   Streamlit shop: Home.py (pages and router) + ui.py (state, caching, cards)
├── tests/                 pytest suite; fake_recombee.py stands in for Recombee, so no network is needed
├── data/                  raw/ and processed/ are generated and gitignored; demo_users.json is committed
├── reports/               subset_stats.json (dataset statistics) and offline_results.csv (evaluation)
├── .env.example           template for the Recombee credentials (.env itself is never committed)
├── requirements.txt       pinned dependencies; installs this package in editable mode
└── pyproject.toml         package metadata and black / ruff settings
```

### `electrorec/`: the recommender

The scripts and the app both import from this package, so every rule lives in exactly one place.

| File | What it does |
| --- | --- |
| [`config.py`](electrorec/config.py) | Paths of every data file and report, the dataset URLs, and `get_client()`, which reads `RECOMBEE_DB_ID`, `RECOMBEE_PRIVATE_TOKEN` and `RECOMBEE_REGION` from `.env` and raises a clear `ConfigError` if one is missing. |
| [`schema.py`](electrorec/schema.py) | The item properties (title, brand, group, price, rating, accessory flag, compatible devices, release date, stock, long-tail flag…) and user properties (onboarding answers, owned devices, last purchase) created in Recombee, with their types. |
| [`transform.py`](electrorec/transform.py) | Pure functions that turn raw Amazon records into our items and interactions: the category → product group rules (`GROUPS`), accessory detection, device families from titles (MacBook, iPad, Galaxy…), price, date and brand parsing, and the star rating → Recombee scale conversion `(stars − 3) / 2`. |
| [`scenarios.py`](electrorec/scenarios.py) | The table of recommendation scenarios: for each page, which Recombee endpoint and logic it uses, which filter rules and boosters apply, how many items to return, and diversity / rotation. Also the 30-day windows and the cold-start threshold. |
| [`reql.py`](electrorec/reql.py) | `build_filter` and `build_booster`: turn a scenario, the user's profile and the current product into ReQL expressions, writing the user's real values into them (budget, onboarding groups, brands, devices, last purchase). Rules whose input is missing are left out. |
| [`service.py`](electrorec/service.py) | `RecommenderService`, the only layer the app talks to. `recommend` picks the scenario, switches a user with no interactions to the cold-start scenario, builds the ReQL, sends the request and falls back if a logic is rejected or a scenario was not created. It also sends events (view, cart, purchase, rating, wishlist), saves onboarding answers, merges users and adds new products. `RecResult.explain()` feeds the "Why these?" panel. |
| [`recombee_io.py`](electrorec/recombee_io.py) | Bulk upload helpers: converts a row of `items.csv` into Recombee values, computes `interaction_count` and `is_long_tail` from `train.csv`, turns reviews into `AddRating` / `AddPurchase` requests, and sends them in Batch calls of 1,000 with retries, counting the response codes (409 = already there). |

### `scripts/`: the pipeline, in run order

| Script | What it does | Main options |
| --- | --- | --- |
| [`download.py`](scripts/download.py) | Downloads the Amazon Reviews 2023 Electronics metadata and reviews into `data/raw/`, resuming an interrupted download. | `--what all\|meta\|reviews`, `--reviews-mb N` (only the first N MB of reviews) |
| [`build_subset.py`](scripts/build_subset.py) | Streams the raw files, keeps products in our six groups and their reviews, applies the 5-core filter, shrinks the subset to fit the Recombee free plan and adds 200 cold items. Writes `items.csv`, `interactions.csv` and `reports/subset_stats.json`. | `--show-categories N`, `--user-k`, `--item-k`, `--max-items`, `--max-users`, `--cold-items`, `--seed` |
| [`split.py`](scripts/split.py) | Leave-last-out split: each user's latest interaction goes to `test.csv`, the rest to `train.csv`. Only `train.csv` is uploaded, so the evaluation is fair. | — |
| [`setup_recombee.py`](scripts/setup_recombee.py) | Creates the item and user properties from `schema.py` in the Recombee database; existing ones are skipped. | `--reset --yes` (wipe the database first) |
| [`load_recombee.py`](scripts/load_recombee.py) | Uploads the items (with `interaction_count` and `is_long_tail`), then every training review as a rating and, if verified, a purchase. Safe to re-run. | `--only items\|interactions`, `--limit N`, `--dry-run` |
| [`pick_personas.py`](scripts/pick_personas.py) | Picks the demo users from the training data (a fan of each main group, a laptop owner with accessories, a critic, an all-rounder) and writes `data/demo_users.json`. | — |
| [`evaluate.py`](scripts/evaluate.py) | Offline evaluation of 10 configurations (homepage, product page, cold start) against each test user's held-out item: HitRate@10, Precision@10, NDCG@10, MRR, coverage and long-tail share. Writes `reports/offline_results.csv`. | `--users`, `--k`, `--seed`, `--configs NAME…` (re-run only those rows) |

## Sources

* Hou, Y., Li, J., He, Z., Yan, A., Chen, X., McAuley, J. *Bridging Language and Items for Retrieval and
  Recommendation*, 2024. Dataset: <https://amazon-reviews-2023.github.io/>
* Recombee API reference: <https://docs.recombee.com/api>, recommendation logics:
  <https://docs.recombee.com/recommendation_logics>, ReQL: <https://docs.recombee.com/reql>
* Recombee Python client: <https://github.com/recombee/python-api-client>
