"""The dbt bidding-zone seed is derived from `bidding_zones.toml`, because dbt cannot read TOML.

This test keeps the two in sync: a zone or MTU switch change missing from the seed would silently
drop or mislink rows in silver and gold.
"""

import csv
from datetime import UTC, datetime

from elering_prices.config import PROJECT_DIR, load_bidding_zones

SEED_FILE = PROJECT_DIR.parent / "dbt" / "seeds" / "silver" / "bidding_zones.csv"


def _format_utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_dbt_bidding_zones_seed_matches_the_bidding_zones_file() -> None:
    with SEED_FILE.open(encoding="utf-8", newline="") as file:
        seed_rows = [
            row | {"zone_key": int(row["zone_key"]), "mtu_minutes": int(row["mtu_minutes"])}
            for row in csv.DictReader(file)
        ]

    zones = load_bidding_zones(PROJECT_DIR / "elering_prices" / "bidding_zones.toml")
    expected_rows = []
    next_key = 1
    for zone in zones:
        expected_rows.append(
            {
                "zone_key": next_key,
                "zone_code": zone.code,
                "zone_name": zone.name,
                "mtu_minutes": zone.historical_mtu_minutes,
                "valid_from": _format_utc(zone.valid_from),
                "valid_to": _format_utc(zone.mtu_switch_utc),
                "is_current": "false",
            }
        )
        next_key += 1
        expected_rows.append(
            {
                "zone_key": next_key,
                "zone_code": zone.code,
                "zone_name": zone.name,
                "mtu_minutes": zone.current_mtu_minutes,
                "valid_from": _format_utc(zone.mtu_switch_utc),
                "valid_to": "",
                "is_current": "true",
            }
        )
        next_key += 1

    assert seed_rows == expected_rows
