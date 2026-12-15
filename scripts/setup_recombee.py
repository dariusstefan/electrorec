"""Create the item and user properties in the Recombee database.

Safe to re-run: existing properties are skipped. --reset wipes the whole database first
(items, users, interactions and properties) and asks for confirmation unless --yes is given.
"""

from __future__ import annotations

import argparse
import sys
import time

from recombee_api_client.api_requests import (
    AddItemProperty,
    AddUserProperty,
    ListItemProperties,
    ListUserProperties,
    ResetDatabase,
)
from recombee_api_client.exceptions import APIException, ResponseException

from electrorec.config import get_client
from electrorec.schema import ITEM_PROPERTIES, USER_PROPERTIES


def existing(client, request) -> dict[str, str]:
    return {p["name"]: p["type"] for p in client.send(request)}


def create_properties(client, wanted: dict[str, str], have: dict[str, str], factory, label: str) -> None:
    for name, kind in wanted.items():
        if name in have:
            if have[name] != kind:
                print(f"  ! {label} property '{name}' exists as {have[name]}, expected {kind} (use --reset)")
            continue
        for attempt in range(5):
            try:
                client.send(factory(name, kind))
                print(f"  + {label}.{name} ({kind})")
                break
            except ResponseException as exc:
                if exc.status_code == 409:
                    break
                if attempt == 4:
                    raise
                time.sleep(2**attempt)  # the database may still be resetting


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset", action="store_true", help="erase the whole database first")
    parser.add_argument("--yes", action="store_true", help="do not ask before --reset")
    args = parser.parse_args(argv)

    client = get_client()
    if args.reset:
        if not args.yes and input("Erase ALL data in this Recombee database? Type 'yes': ").strip() != "yes":
            print("Aborted.")
            return 1
        client.send(ResetDatabase())
        print("Database reset requested; waiting for it to finish...")
        time.sleep(10)

    try:
        create_properties(
            client, ITEM_PROPERTIES, existing(client, ListItemProperties()), AddItemProperty, "item"
        )
        create_properties(
            client, USER_PROPERTIES, existing(client, ListUserProperties()), AddUserProperty, "user"
        )
    except APIException as exc:
        print(f"Recombee error: {exc}")
        return 1
    print("Schema ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
