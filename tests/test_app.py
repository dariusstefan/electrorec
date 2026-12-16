"""Smoke tests: the Streamlit app renders and the main flows work against a fake Recombee."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import electrorec.service as service_module
from tests.fake_recombee import FakeRecombee

APP = str(Path(__file__).resolve().parents[1] / "app" / "Home.py")


@pytest.fixture()
def app(monkeypatch):
    fake = FakeRecombee()
    monkeypatch.setattr(service_module, "get_client", lambda: fake)
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    at.session_state  # noqa: B018 - make sure the run created state
    # cache_resource keeps the service between tests; point it at this test's fake
    import ui

    ui.service.clear()
    at.run()
    return at, fake


def labels(at):
    return [s.value for s in at.subheader]


def click(at, label):
    next(b for b in at.button if b.label == label).click().run()


def test_new_visitor_sees_cold_start_list(app):
    at, _ = app
    assert not at.exception
    assert "Popular right now" in labels(at)
    assert any("Cold start" in c.value for c in at.caption)


def test_viewing_a_product_records_the_view_and_shows_both_lists(app):
    at, fake = app
    next(b for b in at.button if b.label == "View").click().run()
    assert not at.exception
    assert {"Similar products", "Frequently bought together"} <= set(labels(at))
    assert len(fake.events["views"]) == 1
    assert fake.events["views"][0]["recommId"].startswith("r-")  # click attributed to the list


def test_clicking_a_rotating_recommendation_opens_it(app):
    # Every click reruns the script; if the list were fetched again, the clicked card would be gone.
    at, fake = app
    fake.rotate = True
    at.run()
    shown = [s.value for s in at.markdown if s.value.startswith("**")]
    next(b for b in at.button if b.label == "View").click().run()
    assert not at.exception
    assert "Similar products" in labels(at)
    assert len(fake.events["views"]) == 1
    assert fake.items[fake.events["views"][0]["itemId"]]["title"] in " ".join(shown)


@pytest.mark.parametrize("list_lag", [False, True])
def test_buying_updates_the_sidebar_counter_at_once(app, list_lag):
    at, fake = app
    fake.list_lag = list_lag
    next(b for b in at.button if b.label == "View").click().run()
    assert at.metric[0].value == "1"  # the view is counted on the product page itself
    click(at, "Buy now")
    assert not at.exception
    assert at.metric[0].value == "2"


def test_after_a_view_the_homepage_scenario_is_used(app):
    at, _ = app
    next(b for b in at.button if b.label == "View").click().run()
    click(at, "Home")
    assert "Recommended for you" in labels(at)
    assert "How the homepage changed" in labels(at)


def test_buying_a_laptop_sets_the_recent_purchase_rule(app):
    at, fake = app
    at.session_state.route = ("product", {"item_id": "L1"})
    at.run()
    click(at, "Buy now")
    assert not at.exception
    user = at.session_state.user_id
    assert fake.users[user]["last_purchase_group"] == "Laptops and tablets"
    assert "MacBook Air" in fake.users[user]["owned_devices"]


def test_onboarding_saves_preferences(app):
    at, fake = app
    click(at, "Onboarding")
    at.multiselect[0].set_value(["Headphones"])
    at.number_input[0].set_value(150)
    at.button(key="FormSubmitter:onboarding-Save").click().run()
    assert not at.exception
    profile = fake.users[at.session_state.user_id]
    assert profile["preferred_groups"] == ["Headphones"]
    assert profile["budget_max"] == 150.0
    assert profile["onboarding_done"] is True


@pytest.mark.parametrize("page", ["Browse", "Search", "Cart", "Demo users", "Admin"])
def test_every_page_renders(app, page):
    at, _ = app
    click(at, page)
    assert not at.exception


def test_merging_into_an_account_keeps_the_history(app):
    at, fake = app
    fake.list_lag = True  # Recombee lists the merged history a few seconds later
    next(b for b in at.button if b.label == "View").click().run()
    click(at, "Admin")
    next(t for t in at.text_input if t.label == "Account ID").set_value("account-x").run()
    click(at, "Create account and merge history")
    assert not at.exception
    assert at.session_state.user_id == "account-x"
    assert at.metric[0].value == "1"


def test_a_product_added_in_admin_shows_in_new_arrivals(app):
    at, _ = app
    assert "New arrivals" not in labels(at)  # the dataset's products are all old
    click(at, "Admin")
    click(at, "Create product")
    click(at, "Home")
    assert not at.exception
    assert "New arrivals" in labels(at)
    assert any("WH-1000XM6" in m.value for m in at.markdown)


def test_browse_remembers_group_and_page(app):
    at, _ = app
    click(at, "Browse")
    at.selectbox[0].select("Laptops and tablets").run()
    at.number_input[0].set_value(2).run()
    click(at, "Home")
    click(at, "Browse")
    assert at.selectbox[0].value == "Laptops and tablets"
    assert at.number_input[0].value == 2


def test_a_new_anonymous_visitor_is_a_first_visit(app):
    at, _ = app
    click(at, "➕ New anonymous visitor")
    assert at.session_state.last_action == "first visit"
