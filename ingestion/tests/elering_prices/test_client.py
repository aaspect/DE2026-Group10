import io
import re
from datetime import UTC, datetime
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from elering_prices.client import FetchError, InvalidResponseError, fetch_prices

URL = "https://dashboard.elering.invalid/api/nps/price"
START = datetime(2026, 11, 22, 22, 0, tzinfo=UTC)
END = datetime(2026, 11, 23, 22, 0, tzinfo=UTC)
OK_BODY = b'{"success": true, "data": {"ee": []}}'
REJECTION_BODY = b'{"status": "BAD_REQUEST", "messages": ["Maximum period is 1 year"]}'


def http_error(code: int, body: bytes = b"") -> HTTPError:
    return HTTPError(URL, code, "provider error", {}, io.BytesIO(body))


def test_fetch_prices_maps_half_open_window_to_inclusive_end_minus_one_second() -> None:
    requested_urls: list[str] = []

    def opener(url: str, timeout: float) -> io.BytesIO:
        requested_urls.append(url)
        return io.BytesIO(OK_BODY)

    result = fetch_prices(
        URL,
        START,
        END,
        timeout=30.0,
        max_attempts=3,
        retry_base_seconds=2.0,
        sleep=lambda _: None,
        opener=opener,
    )

    assert result == {"success": True, "data": {"ee": []}}
    [requested_url] = requested_urls
    assert parse_qs(urlsplit(requested_url).query) == {
        "start": ["2026-11-22T22:00:00Z"],
        "end": ["2026-11-23T21:59:59Z"],
    }


@pytest.mark.parametrize(
    ("outcomes", "expected_error", "expected_sleeps"),
    [
        pytest.param(
            [URLError("connection refused"), OK_BODY],
            None,
            [2.0],
            id="connection-error-is-retried",
        ),
        pytest.param(
            [http_error(503), http_error(503), http_error(503)],
            (FetchError, "HTTP 503 after 3 attempts"),
            [2.0, 4.0],
            id="server-error-fails-after-last-attempt",
        ),
        pytest.param([http_error(429), OK_BODY], None, [2.0], id="rate-limit-is-retried"),
        pytest.param([TimeoutError("timed out"), OK_BODY], None, [2.0], id="timeout-is-retried"),
        pytest.param(
            [http_error(400, REJECTION_BODY)],
            (InvalidResponseError, "Maximum period is 1 year"),
            [],
            id="client-4xx-is-not-retried",
        ),
        pytest.param(
            [b"not json"],
            (InvalidResponseError, "response body is not valid JSON"),
            [],
            id="non-json-body-is-not-retried",
        ),
    ],
)
def test_fetch_prices_retries_only_temporary_failures(
    outcomes: list[Exception | bytes],
    expected_error: tuple[type[Exception], str] | None,
    expected_sleeps: list[float],
) -> None:
    remaining = list(outcomes)
    sleeps: list[float] = []

    def opener(url: str, timeout: float) -> io.BytesIO:
        outcome = remaining.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return io.BytesIO(outcome)

    def run_fetch() -> object:
        return fetch_prices(
            URL,
            START,
            END,
            timeout=30.0,
            max_attempts=3,
            retry_base_seconds=2.0,
            sleep=sleeps.append,
            opener=opener,
        )

    if expected_error is None:
        assert run_fetch() == {"success": True, "data": {"ee": []}}
    else:
        error_type, message = expected_error
        with pytest.raises(error_type, match=re.escape(message)):
            run_fetch()

    assert sleeps == expected_sleeps
