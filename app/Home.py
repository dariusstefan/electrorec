"""ElectroRec demo shop.

Run from the repository root:  streamlit run app/Home.py
"""

from __future__ import annotations

from datetime import UTC, datetime

import streamlit as st
from recombee_api_client.exceptions import APIException
from ui import (
    demo_users,
    go,
    init_state,
    interaction_count,
    item_grid,
    known_brands,
    note_interactions,
    notify,
    price_text,
    rating_text,
    rec_section,
    recommend,
    record_action,
    service,
    short,
    show_toasts,
    switch_user,
)

from electrorec.config import ConfigError
from electrorec.service import new_user_id
from electrorec.transform import DEVICE_PATTERNS, GROUPS

st.set_page_config(page_title="ElectroRec", page_icon="🔌", layout="wide")
init_state()
show_toasts()

try:
    svc = service()
except ConfigError as exc:
    st.error(str(exc))
    st.stop()

USER = st.session_state.user_id


# --- sidebar: user switcher, profile, navigation -------------------------------------------------


def sidebar(profile: dict, activity, interactions: int) -> None:
    with st.sidebar:
        st.title("🔌 ElectroRec")
        st.caption(f"**{st.session_state.user_label}**  \n`{USER}`")
        c1, c2 = st.columns(2)
        c1.metric("Interactions", interactions)
        c2.metric("Cart", len(st.session_state.cart))

        for label, route in (
            ("Home", "home"),
            ("Browse", "browse"),
            ("Search", "search"),
            ("Cart", "cart"),
            ("Onboarding", "onboarding"),
            ("Demo users", "personas"),
            ("Admin", "admin"),
        ):
            if st.button(label, key=f"nav-{route}", width="stretch"):
                go(route)
                st.rerun()

        st.divider()
        if st.button("➕ New anonymous visitor", width="stretch"):
            switch_user(new_user_id(), "New anonymous visitor", "first visit")
            st.rerun()
        st.toggle("Show “why these?” panels", key="show_debug")

        with st.expander("Profile stored in Recombee"):
            st.json({k: v for k, v in profile.items() if v not in (None, [], "")} or {"(empty)": True})
        with st.expander("Recent activity"):
            if not activity.history:
                st.caption("No interactions yet.")
            for event in activity.history[:10]:
                extra = f" ({event['rating']:+.1f})" if event.get("rating") is not None else ""
                st.caption(f"{event['kind']}{extra} · `{event['item_id']}`")


# --- views ---------------------------------------------------------------------------------------


def home_view(profile: dict, interactions: int) -> None:
    st.header("Home")
    if interactions == 0 and not profile.get("onboarding_done"):
        with st.container(border=True):
            st.markdown("**New here?** Answer 4 quick questions so we can tailor recommendations.")
            if st.button("Start onboarding", type="primary"):
                go("onboarding")
                st.rerun()

    result = recommend("homepage", profile=profile, interactions=interactions)
    rec_section(result, "home")
    remember_snapshot(result)

    # Products added in the last 30 days; shown only when there are some (see scenarios.py).
    arrivals = recommend("new-arrivals", profile=profile)
    if arrivals.items or arrivals.error:
        rec_section(arrivals, "new")
    snapshots_panel()


def remember_snapshot(result) -> None:
    titles = [short(i.get("title"), 48) for i in result.items]
    snapshots = st.session_state.snapshots
    last = snapshots[-1] if snapshots else None
    if last is None or (last["scenario"], last["titles"]) != (result.scenario, titles):
        snapshots.append(
            {"after": st.session_state.last_action, "scenario": result.scenario, "titles": titles}
        )
        del snapshots[:-4]


def snapshots_panel() -> None:
    snapshots = st.session_state.snapshots
    if len(snapshots) < 2:
        return
    st.subheader("How the homepage changed")
    columns = st.columns(len(snapshots))
    for column, snap in zip(columns, snapshots, strict=True):
        with column, st.container(border=True):
            st.markdown(f"**After: {snap['after']}**")
            st.caption(f"scenario `{snap['scenario']}`")
            for title in snap["titles"]:
                st.write(f"- {title}")


def record_product_view(item_id: str, recomm_id: str | None) -> dict | None:
    """Send the detail view once per visit, before the sidebar counts the user's interactions."""
    item = svc.item(item_id)
    view_key = (USER, item_id, recomm_id)
    if item is not None and st.session_state.viewed_key != view_key:
        svc.view(USER, item_id, recomm_id)
        note_interactions()
        st.session_state.viewed_key = view_key
        record_action(f"viewed {short(item.get('title'), 30)}")
    return item


def product_view(item: dict | None, item_id: str, recomm_id: str | None) -> None:
    if item is None:
        st.error(f"Item {item_id} not found.")
        return

    left, right = st.columns([1, 2])
    with left:
        if item.get("image"):
            st.image(item["image"], width="stretch")
    with right:
        st.header(short(item.get("title"), 120))
        st.caption(
            " · ".join(
                x
                for x in (
                    (item.get("brand") or "").title(),
                    item.get("group"),
                    item.get("category"),
                    rating_text(item),
                )
                if x
            )
        )
        st.subheader(price_text(item))
        if item.get("device_family"):
            st.write("Device family: " + ", ".join(item["device_family"]))
        if item.get("compatible_with"):
            st.write("Compatible with: " + ", ".join(item["compatible_with"]))
        if item.get("in_stock") is False:
            st.warning("Out of stock")
        if item.get("features"):
            with st.expander("Features"):
                st.write(item["features"])

        b1, b2, b3 = st.columns(3)
        if b1.button("Add to cart", width="stretch"):
            svc.add_to_cart(USER, item_id, recomm_id)
            note_interactions()
            st.session_state.cart.append(item_id)
            record_action(f"added {short(item.get('title'), 30)} to cart")
            notify("Added to cart")
            st.rerun()
        if b2.button("Buy now", type="primary", width="stretch"):
            svc.purchase(USER, item_id, recomm_id)
            note_interactions()
            record_action(f"bought {short(item.get('title'), 30)}")
            notify("Purchase recorded")
            st.rerun()
        if b3.button("Wishlist", width="stretch"):
            svc.bookmark(USER, item_id, recomm_id)
            record_action(f"wishlisted {short(item.get('title'), 30)}")
            notify("Saved to wishlist")
            st.rerun()
        stars = st.select_slider("Your rating", options=[1, 2, 3, 4, 5], value=5, key=f"stars-{item_id}")
        if st.button("Rate"):
            svc.rate(USER, item_id, stars)
            note_interactions()
            record_action(f"rated {short(item.get('title'), 30)} {stars}★")
            notify(f"Rated {stars}★")
            st.rerun()

    st.divider()
    rec_section(recommend("product-similar", item_id=item_id), "similar")
    rec_section(recommend("product-accessories", item_id=item_id), "accessories")


def browse_view() -> None:
    st.header("Browse")
    # Kept in session state: Streamlit forgets a widget's value once its page is left.
    names = [g.name for g in GROUPS]
    saved = st.session_state.get("browse_group")
    group = st.selectbox("Product group", names, index=names.index(saved) if saved in names else 0)
    if group != saved:
        st.session_state.browse_page = 1  # a new group starts at its first page
    st.session_state.browse_group = group
    page = st.number_input("Page", min_value=1, value=st.session_state.get("browse_page", 1), step=1)
    st.session_state.browse_page = page
    items = svc.browse(group, count=24, offset=(page - 1) * 24)
    item_grid(items, "browse")


def search_view() -> None:
    st.header("Search")
    query = st.text_input("Search products", placeholder="e.g. wireless headphones")
    if query:
        rec_section(recommend("search", query=query), "search")


def cart_view() -> None:
    st.header("Cart")
    cart = st.session_state.cart
    if not cart:
        st.info("Your cart is empty.")
        return
    items = [svc.item(i) for i in cart]
    for item in [i for i in items if i]:
        st.write(f"- {short(item.get('title'), 90)} · {price_text(item)}")
    if st.button("Buy everything in the cart", type="primary"):
        for item_id in cart:
            svc.purchase(USER, item_id)
        note_interactions(len(cart))
        record_action(f"bought {len(cart)} cart item(s)")
        st.session_state.cart = []
        notify("Purchase recorded")
        st.rerun()
    rec_section(recommend("cart", item_id=cart[-1]), "cart")


def onboarding_view(profile: dict) -> None:
    st.header("Tell us what you are looking for")
    st.caption(
        "These answers are stored as user properties in Recombee and turned into filters and boosters."
    )
    with st.form("onboarding"):
        groups = st.multiselect(
            "1. Which product groups interest you?",
            [g.name for g in GROUPS],
            default=profile.get("preferred_groups") or [],
        )
        budget = st.number_input(
            "2. Maximum budget per product (USD, 0 = no limit)",
            min_value=0,
            step=25,
            value=int(profile.get("budget_max") or 0),
        )
        brand_options = sorted(set(known_brands()) | set(profile.get("preferred_brands") or []))
        brands = st.multiselect(
            "3. Favourite brands",
            brand_options,
            default=profile.get("preferred_brands") or [],
            format_func=str.title,
        )
        devices = st.multiselect(
            "4. Devices you own",
            [name for name, _ in DEVICE_PATTERNS],
            default=profile.get("owned_devices") or [],
        )
        submitted = st.form_submit_button("Save", type="primary")
    if submitted:
        svc.save_onboarding(USER, groups, budget or None, brands, devices)
        record_action("onboarding")
        go("home")
        st.rerun()
    if st.button("Skip"):
        svc.save_onboarding(USER, [], None, [], [])
        record_action("skipped onboarding")
        go("home")
        st.rerun()


def personas_view() -> None:
    st.header("Demo users")
    st.caption("Real users from the dataset, picked by scripts/pick_personas.py.")
    users = demo_users()
    if not users:
        st.info("No data/demo_users.json yet. Run: python -m scripts.pick_personas")
    for persona in users:
        with st.container(border=True):
            st.markdown(f"**{persona['label']}** · `{persona['user_id']}`")
            st.caption(persona.get("description", ""))
            if st.button("Use this user", key=f"persona-{persona['user_id']}"):
                switch_user(persona["user_id"], persona["label"])
                st.rerun()


def admin_view() -> None:
    st.header("Admin")
    st.subheader("Add a new product (item cold start)")
    st.caption(
        "The product gets properties only, no interactions. Content-based logics can still recommend it."
    )
    with st.form("new-item"):
        title = st.text_input("Title", "Sony WH-1000XM6 Wireless Noise Cancelling Headphones")
        brand = st.text_input("Brand", "sony")
        group = st.selectbox("Group", [g.name for g in GROUPS], index=1)
        price = st.number_input("Price (USD)", min_value=0.0, value=399.0, step=10.0)
        features = st.text_area("Features", "Noise cancelling · 30-hour battery · Bluetooth 5.3")
        create = st.form_submit_button("Create product", type="primary")
    if create:
        chosen = next(g for g in GROUPS if g.name == group)
        new_id = svc.add_item(
            {
                "title": title,
                "brand": brand.lower(),
                "group": group,
                "category": group,
                "categories": ["Electronics", group],
                "price": price,
                "features": features,
                "is_accessory": chosen.is_accessory,
                "avg_rating": None,
            }
        )
        st.session_state.new_item_id = new_id
        record_action(f"added {short(title, 30)}")  # fresh lists, so New arrivals includes it
    new_id = st.session_state.get("new_item_id")
    if new_id:
        st.success(f"Created {new_id} (release date = now, so the novelty booster applies).")
        if st.button(f"Open {new_id}"):
            go("product", item_id=new_id)
            st.rerun()

    st.subheader("Turn this visitor into an account")
    st.caption("MergeUsers moves the anonymous history to the account ID; the anonymous ID is deleted.")
    account = st.text_input("Account ID", value="account-demo")
    if st.button("Create account and merge history"):
        svc.merge_users(account, USER)
        known = st.session_state.known_interactions  # Recombee lists the merged history a bit later
        known[account] = known.get(account, 0) + known.get(USER, 0)
        st.session_state.user_id = account
        st.session_state.user_label = f"Account {account}"
        record_action("signed up (merged history)")
        notify("History merged")
        st.rerun()


# --- router --------------------------------------------------------------------------------------

try:
    route, params = st.session_state.route
    if route == "product":
        product = record_product_view(params["item_id"], params.get("recomm_id"))
    profile = svc.profile(USER)
    activity = svc.activity(USER)
    interactions = interaction_count(activity.total)
    sidebar(profile, activity, interactions)
    if route == "product":
        product_view(product, params["item_id"], params.get("recomm_id"))
    elif route == "browse":
        browse_view()
    elif route == "search":
        search_view()
    elif route == "cart":
        cart_view()
    elif route == "onboarding":
        onboarding_view(profile)
    elif route == "personas":
        personas_view()
    elif route == "admin":
        admin_view()
    else:
        home_view(profile, interactions)
except APIException as exc:
    st.error(f"Recombee request failed: {exc}")

st.caption(
    f"ElectroRec · data: Amazon Reviews 2023 (Electronics) · engine: Recombee · "
    f"{datetime.now(UTC):%Y-%m-%d %H:%M} UTC"
)
