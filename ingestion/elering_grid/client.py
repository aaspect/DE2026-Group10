"""Requests to the Elering dashboard API, with retries for temporary failures.

`fetch_json` repeats `open_meteo.client.fetch_json` on purpose: each source keeps its own small
module until a third one needs the same code (constitution, rule of three).
"""

import http.client
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from elering_grid.windows import Window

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


def build_params(window: Window) -> dict[str, str]:
    """Query parameters for one request: ISO 8601 UTC with milliseconds, `end` inclusive."""
    return {"start": _format_moment(window.start), "end": _format_moment(window.end)}


def fetch_json(
    url: str,
    params: Mapping[str, str],
    *,
    timeout: float,
    max_attempts: int,
    retry_base_seconds: float,
    sleep: Callable[[float], None] = time.sleep,
    opener: Callable[..., Any] = urllib.request.urlopen,
) -> Any:
    """GET `url` with `params` and return the parsed JSON body.

    Raises FetchError when temporary failures outlast `max_attempts`, and InvalidResponseError
    when the provider rejects the request or the body is not JSON.
    """
    full_url = f"{url}?{urllib.parse.urlencode(params)}"
    for attempt in range(1, max_attempts + 1):
        try:
            with opener(full_url, timeout=timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            if exc.code != HTTP_TOO_MANY_REQUESTS and exc.code < 500:
                raise InvalidResponseError(f"HTTP {exc.code}") from exc
            problem = f"HTTP {exc.code}"
        except CONNECTION_ERRORS as exc:
            cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            problem = str(cause) or type(cause).__name__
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


def _parse_json(body: bytes) -> Any:
    try:
        return json.loads(body)
    except ValueError as exc:
        raise InvalidResponseError("response body is not valid JSON") from exc


def _format_moment(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"
