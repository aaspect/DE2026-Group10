import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from elering_prices.config import PROJECT_DIR, ConfigError, Settings, load_bidding_zones

VALID_ENTRY = """
[[zones]]
code = "EE"
name = "Estonia"
historical_mtu_minutes = 60
current_mtu_minutes = 15
valid_from = "1970-01-01T00:00:00Z"
mtu_switch_utc = "2025-09-30T22:00:00Z"
"""
CREDENTIALS = {"CLICKHOUSE_USER": "pipeline", "CLICKHOUSE_PASSWORD": "pipeline"}


@pytest.mark.parametrize(
    ("toml_text", "expected_message"),
    [
        pytest.param("", "no [[zones]] entries", id="no-entries"),
        pytest.param(VALID_ENTRY + VALID_ENTRY, "zone 'EE': duplicate code", id="duplicate"),
        pytest.param(
            VALID_ENTRY.replace('name = "Estonia"', ""),
            "zone 'EE': missing required key 'name'",
            id="missing-name",
        ),
        pytest.param(
            VALID_ENTRY.replace('"EE"', '"ee"'),
            "zone 'ee': 'code' must match [A-Z]{2}",
            id="lowercase-code",
        ),
        pytest.param(
            VALID_ENTRY.replace("historical_mtu_minutes = 60", "historical_mtu_minutes = 45"),
            "zone 'EE': 'historical_mtu_minutes' must be a positive divisor of 60",
            id="invalid-mtu-divisor",
        ),
        pytest.param(
            VALID_ENTRY.replace("current_mtu_minutes = 15", "current_mtu_minutes = true"),
            "zone 'EE': 'current_mtu_minutes' must be a positive divisor of 60",
            id="bool-mtu",
        ),
        pytest.param(
            VALID_ENTRY.replace("2025-09-30T22:00:00Z", "not-a-timestamp"),
            "zone 'EE': 'mtu_switch_utc' must be a valid ISO-8601 UTC timestamp",
            id="invalid-timestamp",
        ),
        pytest.param(
            VALID_ENTRY.replace("2025-09-30T22:00:00Z", "2025-09-30T22:00:00+02:00"),
            "zone 'EE': 'mtu_switch_utc' must be a valid ISO-8601 UTC timestamp",
            id="non-utc-timestamp",
        ),
        pytest.param(
            VALID_ENTRY.replace("1970-01-01T00:00:00Z", "2025-09-30T22:00:00Z"),
            "zone 'EE': 'valid_from' must be before 'mtu_switch_utc'",
            id="valid-from-not-before-switch",
        ),
        pytest.param(
            VALID_ENTRY + "extra = 1",
            "zone 'EE': unknown key 'extra'",
            id="unknown-key",
        ),
        pytest.param(
            VALID_ENTRY + VALID_ENTRY.replace('code = "EE"', ""),
            "zone #2: missing required key 'code'",
            id="missing-code-named-by-position",
        ),
        pytest.param(None, "cannot be read", id="missing-file"),
    ],
)
def test_load_bidding_zones_rejects_invalid_file(
    tmp_path: Path, toml_text: str | None, expected_message: str
) -> None:
    path = tmp_path / "bidding_zones.toml"
    if toml_text is not None:
        path.write_text(toml_text, encoding="utf-8")

    with pytest.raises(ConfigError, match=re.escape(expected_message)):
        load_bidding_zones(path)


def test_shipped_bidding_zones_file_has_four_zones() -> None:
    zones = load_bidding_zones(PROJECT_DIR / "elering_prices" / "bidding_zones.toml")

    assert [zone.code for zone in zones] == ["EE", "FI", "LV", "LT"]
    assert zones[0].name == "Estonia"
    assert zones[0].historical_mtu_minutes == 60
    assert zones[0].current_mtu_minutes == 15
    assert zones[0].valid_from == datetime(1970, 1, 1, 0, 0, tzinfo=UTC)
    assert zones[0].mtu_switch_utc == datetime(2025, 9, 30, 22, 0, tzinfo=UTC)


def test_settings_defaults() -> None:
    settings = Settings.from_env(CREDENTIALS)

    assert settings.prices_url == "https://dashboard.elering.ee/api/nps/price"
    assert settings.chunk_days == 31
    assert settings.max_attempts == 3
    assert settings.retry_base_seconds == 2.0
    assert settings.timeout_seconds == 30.0
    assert settings.output_dir == PROJECT_DIR / "output/elering_prices"
    assert settings.zones_file == PROJECT_DIR / "elering_prices/bidding_zones.toml"
    assert settings.destination == "warehouse"
    assert settings.clickhouse_url == "http://localhost:8123"
    assert (settings.writes_warehouse, settings.writes_file) == (True, False)


def test_password_is_hidden_from_repr() -> None:
    secret = "s3cret-password-value"
    settings = Settings.from_env({"CLICKHOUSE_USER": "pipeline", "CLICKHOUSE_PASSWORD": secret})

    assert secret not in repr(settings)


def test_from_env_loads_dotenv_without_overriding_process_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "ELERING_DESTINATION=file\nELERING_CHUNK_DAYS=14\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("elering_prices.config.PROJECT_DIR", tmp_path)
    monkeypatch.setenv("ELERING_CHUNK_DAYS", "7")
    monkeypatch.delenv("ELERING_DESTINATION", raising=False)

    settings = Settings.from_env()

    assert settings.destination == "file"
    assert settings.chunk_days == 7
    assert settings.output_dir == tmp_path / "output/elering_prices"


@pytest.mark.parametrize(
    ("destination", "writes_warehouse", "writes_file"),
    [("file", False, True), ("both", True, True)],
)
def test_destination_can_be_file_or_both(
    destination: str, writes_warehouse: bool, writes_file: bool
) -> None:
    settings = Settings.from_env(CREDENTIALS | {"ELERING_DESTINATION": destination})

    assert settings.destination == destination
    assert (settings.writes_warehouse, settings.writes_file) == (writes_warehouse, writes_file)


def test_unknown_destination_is_refused() -> None:
    expected_message = "ELERING_DESTINATION must be one of warehouse, file, both, got 'bronze'"

    with pytest.raises(ConfigError, match=re.escape(expected_message)):
        Settings.from_env(CREDENTIALS | {"ELERING_DESTINATION": "bronze"})


def test_destination_argument_overrides_the_environment() -> None:
    settings = Settings.from_env({"ELERING_DESTINATION": "warehouse"}, destination="file")

    assert settings.destination == "file"


@pytest.mark.parametrize("destination", ["warehouse", "both"])
@pytest.mark.parametrize(
    "credentials",
    [
        pytest.param({"CLICKHOUSE_PASSWORD": "pipeline"}, id="no-user"),
        pytest.param({"CLICKHOUSE_USER": "pipeline"}, id="no-password"),
        pytest.param({"CLICKHOUSE_USER": "pipeline", "CLICKHOUSE_PASSWORD": " "}, id="blank"),
    ],
)
def test_warehouse_destination_needs_credentials(
    destination: str, credentials: dict[str, str]
) -> None:
    expected_message = (
        "CLICKHOUSE_USER and CLICKHOUSE_PASSWORD must be set when the destination includes "
        "warehouse"
    )

    with pytest.raises(ConfigError, match=re.escape(expected_message)):
        Settings.from_env(credentials | {"ELERING_DESTINATION": destination})


def test_file_destination_needs_no_credentials() -> None:
    settings = Settings.from_env({"ELERING_DESTINATION": "file"})

    assert settings.clickhouse_user is None
    assert settings.clickhouse_password is None


@pytest.mark.parametrize(
    ("override", "expected_message"),
    [
        pytest.param(
            {"ELERING_CHUNK_DAYS": "0"},
            "ELERING_CHUNK_DAYS must be a whole number, from 1 to 365, got '0'",
            id="chunk-days-too-small",
        ),
        pytest.param(
            {"ELERING_CHUNK_DAYS": "366"},
            "ELERING_CHUNK_DAYS must be a whole number, from 1 to 365, got '366'",
            id="chunk-days-too-large",
        ),
        pytest.param(
            {"ELERING_PRICES_URL": "ftp://example.invalid"},
            "ELERING_PRICES_URL must be an http(s) URL, got 'ftp://example.invalid'",
            id="invalid-url",
        ),
        pytest.param(
            {"ELERING_RETRY_BASE_SECONDS": "-1"},
            "ELERING_RETRY_BASE_SECONDS must be a number 0 or more, got '-1'",
            id="negative-retry-base",
        ),
        pytest.param(
            {"ELERING_TIMEOUT_SECONDS": "0"},
            "ELERING_TIMEOUT_SECONDS must be a number greater than 0, got '0'",
            id="zero-timeout",
        ),
    ],
)
def test_invalid_environment_settings_are_refused(
    override: dict[str, str], expected_message: str
) -> None:
    with pytest.raises(ConfigError, match=re.escape(expected_message)):
        Settings.from_env(CREDENTIALS | override)
