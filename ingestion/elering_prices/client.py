"""HTTP requests to the Elering NPS price endpoint, with retries for temporary failures."""

import http.client
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

HTTP_TOO_MANY_REQUESTS = 429
CONNECTION_ERRORS = (
    urllib.error.URLError,
    TimeoutError,
    ConnectionError,
    http.client.HTTPException,
)


class FetchError(Exception):
    """A temporary failure was still there after the last attempt."""


class InvalidResponseError(Exception):
    """The provider answered, but the answer cannot be used. Retrying would not help."""


def fetch_prices(
    url: str,
    start_utc: datetime,
    end_utc: datetime,
    *,
    timeout: float,
    max_attempts: int,
    retry_base_seconds: float,
    sleep: Callable[[float], None] = time.sleep,
    opener: Callable[..., Any] = urllib.request.urlopen,
) -> Any:
    """GET prices for half-open UTC window `[start_utc, end_utc)` and return parsed JSON.

    Elering's `end` query parameter is inclusive on interval start timestamps, so `end` is sent as
    `end_utc - 1 second` to avoid overlapping adjacent windows.
    """
    params = {
        "start": _format_utc(start_utc),
        "end": _format_utc(end_utc - timedelta(seconds=1)),
    }
    full_url = f"{url}?{urllib.parse.urlencode(params)}"
    for attempt in range(1, max_attempts + 1):
        try:
            with opener(full_url, timeout=timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            if not _is_temporary_status(exc.code):
                raise InvalidResponseError(_describe_rejection(exc)) from exc
            problem = f"HTTP {exc.code}"
        except CONNECTION_ERRORS as exc:
            problem = _describe_connection_error(exc)
        else:
            return _parse_json(body)

        if attempt < max_attempts:
            wait_seconds = retry_base_seconds * 2 ** (attempt - 1)
            logger.warning(
                "attempt %d of %d failed (%s); retrying in %s s",
                attempt,
                max_attempts,
                problem,
                wait_seconds,
            )
            sleep(wait_seconds)
    attempts_text = "1 attempt" if max_attempts == 1 else f"{max_attempts} attempts"
    raise FetchError(f"{problem} after {attempts_text}")


def _format_utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _is_temporary_status(status: int) -> bool:
    return status == HTTP_TOO_MANY_REQUESTS or status >= 500


def _describe_rejection(error: urllib.error.HTTPError) -> str:
    try:
        payload = json.loads(error.read())
    except (OSError, ValueError):
        payload = None
    if isinstance(payload, dict):
        messages = payload.get("messages")
        if isinstance(messages, list) and messages:
            detail = "; ".join(str(item) for item in messages)
            return f"HTTP {error.code}: {detail}"
        reason = payload.get("reason")
        if reason:
            return f"HTTP {error.code}: {reason}"
    return f"HTTP {error.code}"


def _describe_connection_error(error: Exception) -> str:
    cause = error.reason if isinstance(error, urllib.error.URLError) else error
    return str(cause) or type(cause).__name__


def _parse_json(body: bytes) -> Any:
    try:
        return json.loads(body)
    except ValueError as exc:
        raise InvalidResponseError("response body is not valid JSON") from exc
