"""Project paths, constants and the Recombee client factory."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
REPORTS_DIR = ROOT / "reports"

ITEMS_CSV = PROCESSED_DIR / "items.csv"
INTERACTIONS_CSV = PROCESSED_DIR / "interactions.csv"
TRAIN_CSV = PROCESSED_DIR / "train.csv"
TEST_CSV = PROCESSED_DIR / "test.csv"
DEMO_USERS_JSON = DATA_DIR / "demo_users.json"

DATASET_BASE_URL = "https://mcauleylab.ucsd.edu/public_datasets/data/amazon_2023/raw"
REVIEWS_URL = f"{DATASET_BASE_URL}/review_categories/Electronics.jsonl.gz"
META_URL = f"{DATASET_BASE_URL}/meta_categories/meta_Electronics.jsonl.gz"
REVIEWS_FILE = RAW_DIR / "Electronics.jsonl.gz"
META_FILE = RAW_DIR / "meta_Electronics.jsonl.gz"

load_dotenv(ROOT / ".env")


class ConfigError(RuntimeError):
    """Raised when the Recombee credentials are missing."""


def recombee_settings() -> tuple[str, str, str]:
    db_id = os.environ.get("RECOMBEE_DB_ID", "").strip()
    token = os.environ.get("RECOMBEE_PRIVATE_TOKEN", "").strip()
    region = os.environ.get("RECOMBEE_REGION", "EU_WEST").strip().upper()
    if not db_id or not token:
        raise ConfigError(
            "RECOMBEE_DB_ID and RECOMBEE_PRIVATE_TOKEN must be set. "
            "Copy .env.example to .env and fill in the values from the Recombee admin."
        )
    return db_id, token, region


def get_client():
    """Build a RecombeeClient from the values in .env."""
    from recombee_api_client.api_client import RecombeeClient, Region

    db_id, token, region = recombee_settings()
    try:
        region_value = Region[region]
    except KeyError as exc:
        valid = ", ".join(r.name for r in Region)
        raise ConfigError(f"Unknown RECOMBEE_REGION '{region}'. Use one of: {valid}") from exc
    return RecombeeClient(db_id, token, region=region_value)
