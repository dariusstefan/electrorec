"""Progressive onboarding wizard shared between the Home pop-up dialog and the Onboarding page."""

from __future__ import annotations

from collections import Counter
from typing import Any

import streamlit as st
from recombee_api_client.exceptions import APIException
from ui import go, known_brands, notify, record_action

from electrorec.service import RecommenderService
from electrorec.transform import DEVICE_PATTERNS, GROUPS

GROUP_ICONS: dict[str, str] = {
    "Headphones": "🎧",
    "Laptops and tablets": "💻",
    "Data storage": "💾",
    "Laptop accessories": "🎒",
    "Audio accessories": "🎵",
    "Peripherals": "⌨️",
}

DEVICE_ICONS: dict[str, str] = {
    "MacBook Pro": "💻",
    "MacBook Air": "💻",
    "MacBook": "💻",
    "iPad": "📱",
    "iPhone": "📱",
    "Galaxy": "📱",
    "Surface": "💻",
    "Chromebook": "💻",
    "ThinkPad": "💻",
    "Dell XPS": "💻",
    "AirPods": "🎧",
    "Kindle": "📖",
    "PlayStation": "🎮",
    "Nintendo Switch": "🎮",
}

MAIN_FIRST_GROUPS: tuple[str, ...] = tuple(
    [g.name for g in GROUPS if not g.is_accessory] + [g.name for g in GROUPS if g.is_accessory]
)
DEVICE_NAMES: tuple[str, ...] = tuple(name for name, _ in DEVICE_PATTERNS)

BUDGET_PRESETS: tuple[tuple[str, int | None], ...] = (
    ("No limit", None),
    ("Under $50", 50),
    ("Under $150", 150),
    ("Under $300", 300),
    ("Under $600", 600),
    ("Under $1,000", 1000),
    ("Custom", -1),
)
BUDGET_BY_LABEL: dict[str, int | None] = dict(BUDGET_PRESETS)
PRESET_BY_AMOUNT: dict[int, str] = {
    amount: label for label, amount in BUDGET_PRESETS if amount is not None and amount > 0
}

DEFAULT_BRANDS: tuple[str, ...] = (
    "apple",
    "sony",
    "bose",
    "logitech",
    "samsung",
    "sandisk",
    "anker",
    "lenovo",
    "dell",
    "hp",
    "jbl",
    "sennheiser",
    "seagate",
    "asus",
    "microsoft",
    "corsair",
    "razer",
    "beats",
    "crucial",
    "kingston",
    "mosiso",
    "ugreen",
    "belkin",
    "audio-technica",
)

FEATURED_BRAND_LIMIT = 12

STEPS: tuple[tuple[str, str, str], ...] = (
    (
        "Interests",
        "What are you shopping for?",
        "Pick any product categories you'd like to focus on (optional).",
    ),
    (
        "Budget",
        "Do you have a budget in mind?",
        "We'll filter out items above your maximum price per product.",
    ),
    (
        "Brands",
        "Any favourite brands?",
        "Products from brands you pick get boosted across your recommendations.",
    ),
    (
        "Devices",
        "Which devices do you already own?",
        "Helps us boost compatible accessories like sleeves, hubs, and adapters.",
    ),
)


def _budget_to_controls(budget_max: Any) -> tuple[str, int]:
    if not budget_max:
        return "No limit", 150
    amount = int(round(float(budget_max)))
    if amount <= 0:
        return "No limit", 150
    if amount in PRESET_BY_AMOUNT:
        return PRESET_BY_AMOUNT[amount], amount
    return "Custom", amount


def _resolve_budget(draft: dict[str, Any]) -> int | None:
    preset = draft.get("budget_preset") or "No limit"
    if preset == "Custom":
        custom = int(draft.get("budget_custom") or 0)
        return custom if custom > 0 else None
    return BUDGET_BY_LABEL.get(preset)


def _init_draft(user_id: str, profile: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
    draft = st.session_state.get("onboarding_draft")
    if force or not isinstance(draft, dict) or draft.get("user_id") != user_id:
        preset, custom = _budget_to_controls(profile.get("budget_max"))
        draft = {
            "user_id": user_id,
            "groups": list(profile.get("preferred_groups") or []),
            "budget_preset": preset,
            "budget_custom": custom,
            "brands": [b.lower() for b in (profile.get("preferred_brands") or [])],
            "devices": list(profile.get("owned_devices") or []),
        }
        st.session_state.onboarding_draft = draft
        st.session_state.onboarding_step = 0
    return draft


def _reset_onboarding_state(user_id: str, *, dismiss: bool) -> None:
    st.session_state.onboarding_modal_open = False
    st.session_state.onboarding_draft = None
    st.session_state.onboarding_step = 0
    st.session_state.onboarding_prompt_pending.discard(user_id)
    if dismiss:
        st.session_state.onboarding_dismissed.add(user_id)


def _on_dismiss_dialog() -> None:
    _reset_onboarding_state(st.session_state.user_id, dismiss=True)


def should_auto_open_onboarding(user_id: str, profile: dict[str, Any]) -> bool:
    """True once a user has had their first interaction and returns to Home without onboarding."""
    if profile.get("onboarding_done"):
        st.session_state.onboarding_prompt_pending.discard(user_id)
        return False
    return (
        user_id in st.session_state.onboarding_prompt_pending
        and user_id not in st.session_state.onboarding_dismissed
    )


def open_onboarding_modal(user_id: str, profile: dict[str, Any], *, reason: str = "manual") -> None:
    st.session_state.onboarding_prompt_pending.discard(user_id)
    st.session_state.onboarding_modal_open = True
    st.session_state.onboarding_modal_reason = reason
    _init_draft(user_id, profile, force=True)


def available_brands(svc: RecommenderService, profile: dict[str, Any], limit: int = 60) -> list[str]:
    """Return popular catalog brands (from items.csv, Recombee, or curated defaults) plus saved ones."""
    brands = [b.lower() for b in known_brands(limit) if b]
    if not brands:
        cached = st.session_state.get("catalog_brands")
        if cached is None:
            counts: Counter[str] = Counter()
            try:
                for item in svc.browse(count=250):
                    brand = (item.get("brand") or "").strip().lower()
                    if brand:
                        counts[brand] += 1
            except APIException:
                counts = Counter()
            cached = [b for b, _ in counts.most_common(limit)]
            if len(cached) < FEATURED_BRAND_LIMIT:
                cached = list(dict.fromkeys([*cached, *DEFAULT_BRANDS]))[:limit]
            st.session_state.catalog_brands = cached
        brands = list(cached)
    saved = [b.lower() for b in (profile.get("preferred_brands") or []) if b]
    return list(dict.fromkeys([*brands, *saved]))


def _render_step_header(step: int, *, show_welcome: bool) -> None:
    if show_welcome and step == 0:
        st.caption("Looks like you started exploring! Answer 4 quick questions so we can tailor your feed.")
    crumbs = []
    for idx, (short_label, _, _) in enumerate(STEPS):
        if idx < step:
            crumbs.append(f"✓ {short_label}")
        elif idx == step:
            crumbs.append(f"**{idx + 1}. {short_label}**")
        else:
            crumbs.append(f"{idx + 1}. {short_label}")
    st.markdown("  ·  ".join(crumbs))
    st.progress((step + 1) / len(STEPS))

    _, heading, subtitle = STEPS[step]
    st.subheader(heading)
    st.caption(subtitle)


def _render_summary(draft: dict[str, Any]) -> None:
    budget = _resolve_budget(draft)
    lines: list[str] = []
    if draft["groups"]:
        lines.append(f"**Interests:** {', '.join(draft['groups'])}")
    if budget:
        lines.append(f"**Max budget:** ${budget:,}")
    if draft["brands"]:
        lines.append(f"**Brands:** {', '.join(b.title() for b in draft['brands'])}")
    if draft["devices"]:
        lines.append(f"**Devices:** {', '.join(draft['devices'])}")

    with st.container(border=True):
        st.caption("Summary of what will be saved")
        if lines:
            st.markdown("  \n".join(lines))
        else:
            st.caption("No filters chosen yet — we'll keep recommendations broad across the shop.")


def render_onboarding_wizard(
    svc: RecommenderService,
    user_id: str,
    profile: dict[str, Any],
    *,
    in_dialog: bool,
) -> None:
    """Render the 4-step progressive onboarding flow."""
    draft = _init_draft(user_id, profile)
    step = max(0, min(int(st.session_state.get("onboarding_step", 0)), len(STEPS) - 1))
    st.session_state.onboarding_step = step
    prefix = "ob-dlg" if in_dialog else "ob-page"
    show_welcome = in_dialog and st.session_state.get("onboarding_modal_reason") == "first_interaction"

    _render_step_header(step, show_welcome=show_welcome)

    if step == 0:
        valid_groups = [g for g in draft["groups"] if g in MAIN_FIRST_GROUPS]
        picked_groups = st.pills(
            "Product groups",
            list(MAIN_FIRST_GROUPS),
            selection_mode="multi",
            default=valid_groups,
            format_func=lambda g: f"{GROUP_ICONS.get(g, '📦')} {g}",
            label_visibility="collapsed",
            key=f"{prefix}-groups",
        )
        draft["groups"] = list(picked_groups or [])
        if draft["groups"]:
            st.caption(
                f"Selected {len(draft['groups'])} categor{'y' if len(draft['groups']) == 1 else 'ies'}."
            )
        else:
            st.caption("Leave unselected to browse all product categories.")

    elif step == 1:
        preset_labels = [label for label, _ in BUDGET_PRESETS]
        default_preset = draft["budget_preset"] if draft.get("budget_preset") in preset_labels else "No limit"
        picked_preset = st.pills(
            "Budget preset",
            preset_labels,
            selection_mode="single",
            default=default_preset,
            required=True,
            label_visibility="collapsed",
            key=f"{prefix}-budget-preset",
        )
        draft["budget_preset"] = picked_preset or "No limit"
        if draft["budget_preset"] == "Custom":
            draft["budget_custom"] = int(
                st.number_input(
                    "Custom maximum budget (USD, 0 = no limit)",
                    min_value=0,
                    step=25,
                    value=int(draft.get("budget_custom") or 150),
                    key=f"{prefix}-budget-custom",
                )
            )
        resolved = _resolve_budget(draft)
        if resolved:
            st.caption(
                f"Showing products up to **${resolved:,}** (items without a listed price stay visible)."
            )
        else:
            st.caption("No price cap — showing products across all price ranges.")

    elif step == 2:
        all_brands = available_brands(svc, profile)
        featured = all_brands[:FEATURED_BRAND_LIMIT]
        other = sorted(b for b in all_brands[FEATURED_BRAND_LIMIT:] if b not in featured)

        featured_default = [b for b in draft["brands"] if b in featured]
        picked_featured = st.pills(
            "Popular brands",
            featured,
            selection_mode="multi",
            default=featured_default,
            format_func=str.title,
            key=f"{prefix}-brands-pills",
        )
        picked_other: list[str] = []
        if other:
            other_default = [b for b in draft["brands"] if b in other]
            picked_other = st.multiselect(
                "More brands",
                other,
                default=other_default,
                format_func=str.title,
                placeholder="Search other brands…",
                key=f"{prefix}-brands-more",
            )
        draft["brands"] = list(dict.fromkeys([*(picked_featured or []), *picked_other]))

    else:
        valid_devices = [d for d in draft["devices"] if d in DEVICE_NAMES]
        picked_devices = st.pills(
            "Devices you own",
            list(DEVICE_NAMES),
            selection_mode="multi",
            default=valid_devices,
            format_func=lambda d: f"{DEVICE_ICONS.get(d, '🔌')} {d}",
            label_visibility="collapsed",
            key=f"{prefix}-devices",
        )
        draft["devices"] = list(picked_devices or [])
        _render_summary(draft)

    st.divider()
    left, mid, right = st.columns([1.2, 1.0, 1.6])

    def _finish_skip() -> None:
        svc.save_onboarding(user_id, [], None, [], [])
        _reset_onboarding_state(user_id, dismiss=True)
        record_action("skipped onboarding")
        if not in_dialog:
            go("home")
        st.rerun()

    if step == 0:
        if left.button("Skip", key=f"{prefix}-skip", width="stretch"):
            _finish_skip()
    else:
        if left.button("← Back", key=f"{prefix}-back", width="stretch"):
            st.session_state.onboarding_step = step - 1
            st.rerun(scope="fragment" if in_dialog else "app")
        if mid.button("Skip", key=f"{prefix}-skip", type="tertiary", width="stretch"):
            _finish_skip()

    if step < len(STEPS) - 1:
        if right.button("Next →", key=f"{prefix}-next", type="primary", width="stretch"):
            st.session_state.onboarding_step = step + 1
            st.rerun(scope="fragment" if in_dialog else "app")
    else:
        if right.button("Save & personalize", key=f"{prefix}-save", type="primary", width="stretch"):
            budget = _resolve_budget(draft)
            svc.save_onboarding(
                user_id,
                list(draft["groups"]),
                budget,
                list(draft["brands"]),
                list(draft["devices"]),
            )
            _reset_onboarding_state(user_id, dismiss=True)
            record_action("onboarding")
            notify("Preferences saved — recommendations updated")
            if not in_dialog:
                go("home")
            st.rerun()


@st.dialog("Personalize your feed", width="medium", icon="✨", on_dismiss=_on_dismiss_dialog)
def onboarding_dialog(svc: RecommenderService, user_id: str, profile: dict[str, Any]) -> None:
    render_onboarding_wizard(svc, user_id, profile, in_dialog=True)
