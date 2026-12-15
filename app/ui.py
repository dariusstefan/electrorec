"""Small Streamlit helpers shared by the ElectroRec app views."""

from __future__ import annotations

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
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def go(route: str, **params: Any) -> None:
    st.session_state.route = (route, params)


def switch_user(user_id: str, label: str) -> None:
    st.session_state.user_id = user_id
    st.session_state.user_label = label
    st.session_state.cart = []
    st.session_state.snapshots = []
    st.session_state.last_action = "switched user"
    go("home")


def record_action(text: str) -> None:
    st.session_state.last_action = text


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


def item_card(item: dict[str, Any], key: str, recomm_id: str | None = None) -> None:
    with st.container(border=True):
        if item.get("image"):
            st.image(item["image"], width="stretch")
        st.markdown(f"**{short(item.get('title'))}**")
        brand = (item.get("brand") or "").title()
        st.caption(" · ".join(x for x in (brand, item.get("group"), rating_text(item)) if x))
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
    for start in range(0, len(items), per_row):
        columns = st.columns(per_row)
        for column, item in zip(columns, items[start : start + per_row], strict=False):
            with column:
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
