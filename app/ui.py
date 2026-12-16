"""Small Streamlit helpers shared by the ElectroRec app views."""

from __future__ import annotations

import html
import json
from typing import Any

import pandas as pd
import streamlit as st

from electrorec.config import DEMO_USERS_JSON, ITEMS_CSV
from electrorec.service import RecommenderService, RecResult, new_user_id

# --- state ---------------------------------------------------------------------------------------


def init_state() -> None:
    defaults: dict[str, Any] = {
        "user_id": new_user_id(),
        "user_label": "New anonymous visitor",
        "route": ("home", {}),
        "cart": [],
        "snapshots": [],
        "last_action": "first visit",
        "viewed_key": None,
        "show_debug": True,
        "version": 0,  # bumped by every event; recommendation lists are kept until it changes
        "rec_cache": {},
        "toasts": [],
        "known_interactions": {},  # user -> interactions we know about, including ones just sent
        "onboarding_prompt_pending": set(),  # users who just had their first interaction
        "onboarding_dismissed": set(),  # users who dismissed or finished the onboarding pop-up
        "onboarding_modal_open": False,
        "onboarding_modal_reason": "manual",
        "onboarding_step": 0,
        "onboarding_draft": None,
        "catalog_brands": None,
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def go(route: str, **params: Any) -> None:
    st.session_state.route = (route, params)
    if route != "home":
        st.session_state.onboarding_modal_open = False
    if route == "onboarding":
        st.session_state.onboarding_draft = None
        st.session_state.onboarding_step = 0


def switch_user(user_id: str, label: str, action: str = "switched user") -> None:
    st.session_state.user_id = user_id
    st.session_state.user_label = label
    st.session_state.cart = []
    st.session_state.snapshots = []
    st.session_state.onboarding_modal_open = False
    st.session_state.onboarding_draft = None
    st.session_state.onboarding_step = 0
    record_action(action)
    go("home")


def record_action(text: str) -> None:
    """Remember what the user just did and let the next page fetch fresh recommendations."""
    st.session_state.last_action = text
    st.session_state.version += 1
    st.session_state.rec_cache = {}


def recommend(scenario: str, **kwargs: Any) -> RecResult:
    """Ask Recombee once per page state, not once per script run.

    Streamlit reruns the whole script on every click. Asking again would return a different list
    (the homepage rotates its items), the clicked card's button would no longer exist, and the click
    would be lost. Lists are kept until record_action() reports an event.
    """
    user = st.session_state.user_id
    key = (user, scenario, kwargs.get("item_id"), kwargs.get("query"), st.session_state.version)
    cache = st.session_state.rec_cache
    if key not in cache:
        result = service().recommend(user, scenario, **kwargs)
        if result.error:
            return result  # don't keep errors: the next run tries again
        if len(cache) > 50:
            cache.clear()
        cache[key] = result
    return cache[key]


def note_interactions(n: int = 1) -> None:
    """Count interactions this session just sent (views, cart additions, purchases, ratings)."""
    known = st.session_state.known_interactions
    user = st.session_state.user_id
    prior = known.get(user, 0)
    known[user] = prior + n
    if prior == 0 and n > 0 and user not in st.session_state.onboarding_dismissed:
        st.session_state.onboarding_prompt_pending.add(user)


def interaction_count(fetched: int) -> int:
    """Recombee lists a new event a few seconds after it is sent, so a fresh ListUser* call can miss it.
    Use whichever is higher: what Recombee reports, or what this session knows it sent."""
    known = st.session_state.known_interactions
    user = st.session_state.user_id
    known[user] = max(known.get(user, 0), fetched)
    return known[user]


def notify(message: str) -> None:
    """Show a toast after the next rerun (a toast sent right before st.rerun() would be lost)."""
    st.session_state.toasts.append(message)


def show_toasts() -> None:
    while st.session_state.toasts:
        st.toast(st.session_state.toasts.pop(0))


@st.cache_resource(show_spinner=False)
def service() -> RecommenderService:
    return RecommenderService()


@st.cache_data(show_spinner=False)
def demo_users() -> list[dict[str, Any]]:
    if DEMO_USERS_JSON.exists():
        return json.loads(DEMO_USERS_JSON.read_text())
    return []


@st.cache_data(show_spinner=False)
def known_brands(limit: int = 60) -> list[str]:
    if not ITEMS_CSV.exists():
        return []
    brands = pd.read_csv(ITEMS_CSV, usecols=["brand"])["brand"].dropna()
    return [b for b in brands.value_counts().head(limit).index]


# --- formatting ----------------------------------------------------------------------------------


def price_text(item: dict[str, Any]) -> str:
    price = item.get("price")
    return f"${price:,.2f}" if isinstance(price, (int, float)) and price == price else "price n/a"


def rating_text(item: dict[str, Any]) -> str:
    rating, count = item.get("avg_rating"), item.get("rating_count")
    if not isinstance(rating, (int, float)):
        return ""
    return f"★ {rating:.1f}" + (f" ({int(count):,})" if isinstance(count, (int, float)) else "")


def short(text: str | None, n: int = 70) -> str:
    text = text or "(untitled)"
    return text if len(text) <= n else text[: n - 1] + "…"


# --- components ----------------------------------------------------------------------------------


def _item_image(item: dict[str, Any]) -> None:
    """Render product image (or a placeholder) inside a fixed-height frame so grid rows stay aligned."""
    url = item.get("image")
    alt = html.escape(short(item.get("title"), 80), quote=True)
    if url:
        safe_url = html.escape(str(url), quote=True)
        body = (
            '<div style="height:180px;width:100%;display:flex;align-items:center;'
            "justify-content:center;background:#ffffff;border-radius:0.5rem;"
            'padding:8px;box-sizing:border-box;overflow:hidden;">'
            f'<img src="{safe_url}" alt="{alt}" '
            'style="max-width:100%;max-height:100%;object-fit:contain;display:block;" />'
            "</div>"
        )
    else:
        body = (
            '<div style="height:180px;width:100%;display:flex;align-items:center;'
            "justify-content:center;background:rgba(128,128,128,0.08);"
            'color:rgba(128,128,128,0.65);border-radius:0.5rem;font-size:0.85rem;">'
            "No image"
            "</div>"
        )
    st.html(body)


def item_card(item: dict[str, Any], key: str, recomm_id: str | None = None) -> None:
    with st.container(border=True, height="stretch", vertical_alignment="distribute"):
        with st.container(gap="xsmall"):
            _item_image(item)
            st.markdown(f"**{short(item.get('title'))}**")
            brand = (item.get("brand") or "").title()
            st.caption(" · ".join(x for x in (brand, item.get("group"), rating_text(item)) if x))
        with st.container(gap="xsmall"):
            flags = [price_text(item)]
            if item.get("is_accessory"):
                flags.append("accessory")
            if item.get("in_stock") is False:
                flags.append("out of stock")
            if item.get("is_long_tail"):
                flags.append("long tail")
            st.write(" · ".join(flags))
            if st.button("View", key=f"view-{key}-{item['id']}", width="stretch"):
                go("product", item_id=item["id"], recomm_id=recomm_id)
                st.rerun()


def item_grid(items: list[dict[str, Any]], key: str, recomm_id: str | None = None, per_row: int = 4) -> None:
    if not items:
        st.info("No items to show.")
        return
    with st.grid(per_row, gap="small"):
        for item in items:
            item_card(item, key, recomm_id)


def rec_section(result: RecResult, key: str, per_row: int = 4) -> None:
    st.subheader(result.title)
    if result.error:
        st.error(f"Recombee error: {result.error}")
    for note in result.notes:
        st.caption(f"ℹ️ {note}")
    item_grid(result.items, key, result.recomm_id, per_row)
    if st.session_state.show_debug:
        with st.expander(f"Why these? · scenario `{result.scenario}`"):
            st.json(result.explain())
