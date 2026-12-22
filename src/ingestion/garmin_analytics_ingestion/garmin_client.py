"""Garmin Connect Personal API client.

Endpoint paths are taken from Garmin's official Python client
(github.com/garmin/connect-personal-api-python, client.py).

Authentication: POST to the token endpoint with ``Authorization: ApiKey <key>``
returns a 24-hour JWT, used as ``Authorization: Bearer <jwt>`` on data requests.

Reference: https://developer.garmin.com/gc-developer-program/personal/personal-api/
"""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any

import requests
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from garmin_analytics_common.exceptions import (
    GarminApiError,
    GarminAuthError,
    GarminEndpointChangedError,
)
from garmin_analytics_common.logging import get_logger, truncate_for_log

logger = get_logger(__name__)

_BASE_URL = "https://personal.connectapi.garmin.com"
_TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"
_TOKEN_REFRESH_BUFFER = timedelta(hours=1)
_TOKEN_ATTEMPTS = 4
_TOKEN_WAITS_S = (5.0, 15.0, 45.0)  # Waits between the attempts.
# Only what ingestion uses. Garmin omits optional fields such as activityName
# when they are empty, so checking those would reject valid activities.
_REQUIRED_ACTIVITY_KEYS = {"activityId"}
_START_TIME_KEYS = {"startTimeLocal", "beginTimestamp"}

# Daily metrics with a date-range endpoint, from Garmin's official client.
# metric -> (path, dates as query params (True) or in the path (False), extra params)
# Training readiness and training status have no Personal API endpoint.
DAILY_RANGE_ENDPOINTS: dict[str, tuple[str, bool, dict[str, str]]] = {
    # Resting heart rate, stress, steps, calories.
    "daily_summaries": ("/usersummary-service/v2/dailysummaries", True, {}),
    "sleep": ("/sleep-service/sleep/dailySleepSummariesByDate", True, {}),
    "body_battery": ("/wellness-service/wellness/bodyBattery/reports/daily", True, {}),
    "hrv": ("/hrv-service/hrv/daily/{start}/{end}", False, {}),
    "vo2_max": ("/metrics-service/metrics/maxmet/daily/{start}/{end}", False, {}),
    "weight": ("/weight-service/weight/range/{start}/{end}", False, {"includeAll": "true"}),
}
_RETRIABLE_CODES = {429, 500, 502, 503, 504}


def _jwt_expiry(token: str) -> datetime | None:
    """Extract the expiry datetime from a JWT's exp claim."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        payload_b64 = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64))
        return datetime.fromtimestamp(int(payload["exp"]), tz=timezone.utc)
    except Exception:
        return None


def _is_retriable(exc: BaseException) -> bool:
    """Retry network failures and transient HTTP statuses, never permanent ones."""
    if not isinstance(exc, GarminApiError):
        return False
    return exc.status_code is None or exc.status_code in _RETRIABLE_CODES


_MAX_RETRY_AFTER_SECONDS = 120.0
_backoff = wait_exponential(multiplier=3, min=5, max=60)


def _wait_for_retry(retry_state: RetryCallState) -> float:
    """Wait as long as Garmin asks (Retry-After), else back off exponentially."""
    exc = retry_state.outcome.exception() if retry_state.outcome else None
    retry_after = getattr(exc, "retry_after", None)
    if retry_after is not None:
        return min(retry_after + 1.0, _MAX_RETRY_AFTER_SECONDS)
    return float(_backoff(retry_state))


def _retry_after_seconds(response: requests.Response) -> float | None:
    """Parse the Retry-After header (seconds); None if absent or not numeric."""
    raw = response.headers.get("Retry-After")
    try:
        return float(raw) if raw is not None else None
    except ValueError:
        return None


_api_retry = retry(
    retry=retry_if_exception(_is_retriable),
    stop=stop_after_attempt(5),
    wait=_wait_for_retry,
    reraise=True,
)


class GarminClient:
    """Authenticated Garmin Connect Personal API client."""

    def __init__(
        self,
        bearer_token: str,
        session: requests.Session | None = None,
        min_interval_seconds: float = 1.0,
    ) -> None:
        self._token = bearer_token
        self._session = session or requests.Session()
        # Space out requests: a backfill makes hundreds of calls in a row,
        # and Garmin answers bursts with HTTP 429.
        self._min_interval = min_interval_seconds
        self._last_request_at: float | None = None

    def _throttle(self) -> None:
        """Sleep so consecutive requests are at least min_interval apart."""
        now = time.monotonic()
        if self._last_request_at is not None:
            wait = self._min_interval - (now - self._last_request_at)
            if wait > 0:
                time.sleep(wait)
        self._last_request_at = time.monotonic()

    # ── Authentication ───────────────────────────────────────────────────────

    @classmethod
    def from_api_key(
        cls,
        api_key: str,
        cached_token: str | None = None,
        cached_expires_at: str | None = None,
    ) -> tuple["GarminClient", str, str]:
        """Create a client, reusing a cached token if it has over 1 hour left."""
        if cached_token and cached_expires_at:
            try:
                expires = datetime.fromisoformat(cached_expires_at)
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=timezone.utc)
                if datetime.now(tz=timezone.utc) < expires - _TOKEN_REFRESH_BUFFER:
                    logger.info("Reusing cached bearer token", expires_at=cached_expires_at)
                    return cls(cached_token), cached_token, cached_expires_at
            except ValueError:
                logger.warning("Cached token expiry invalid, re-exchanging")

        token, expires_at = cls._exchange_token(api_key)
        return cls(token), token, expires_at

    @staticmethod
    def _exchange_token(
        api_key: str, sleep: Callable[[float], None] = time.sleep
    ) -> tuple[str, str]:
        """Exchange the personal API key for a bearer token (documented call).

        Temporary failures (network errors, HTTP 429 and 5xx) are retried with a
        growing wait. A rejected key (401) and other client errors are not: waiting
        would not change the answer.
        """
        url = f"{_BASE_URL}{_TOKEN_PATH}"
        problem = ""
        for attempt in range(1, _TOKEN_ATTEMPTS + 1):
            try:
                response = requests.post(
                    url,
                    headers={"Accept": "*/*", "Authorization": f"ApiKey {api_key.strip()}"},
                    timeout=15,
                )
            except requests.RequestException as exc:
                problem = f"network error: {exc}"
            else:
                if response.status_code == 401:
                    raise GarminAuthError(
                        "API key rejected by Garmin (HTTP 401): expired, deleted or truncated."
                    )
                if response.ok:
                    return GarminClient._token_from(response)
                if response.status_code not in _RETRIABLE_CODES:
                    raise GarminAuthError(
                        f"Token exchange failed with HTTP {response.status_code}: "
                        f"{response.text[:200]}"
                    )
                problem = f"HTTP {response.status_code}"
                # What Garmin sends back, to tell an outage from a block (no secrets here).
                logger.warning(
                    "Token endpoint refused the request",
                    status=response.status_code,
                    server=response.headers.get("server"),
                    cf_ray=response.headers.get("cf-ray"),
                    content_type=response.headers.get("content-type"),
                    body_chars=len(response.text),
                )

            if attempt < _TOKEN_ATTEMPTS:
                wait = _TOKEN_WAITS_S[attempt - 1]
                logger.warning(
                    "Token exchange failed, retrying", attempt=attempt, problem=problem, wait_s=wait
                )
                sleep(wait)

        raise GarminAuthError(
            f"Token exchange failed after {_TOKEN_ATTEMPTS} attempts ({problem}). "
            "Garmin may be having an outage."
        )

    @staticmethod
    def _token_from(response: requests.Response) -> tuple[str, str]:
        token = response.text.strip()
        if not token:
            raise GarminAuthError("Token exchange returned an empty response body.")

        expiry = _jwt_expiry(token)
        expires_at = (
            expiry if expiry else datetime.now(tz=timezone.utc) + timedelta(hours=24)
        ).isoformat()
        logger.info("Bearer token obtained", expires_at=expires_at)
        return token, expires_at

    # ── Request helper ───────────────────────────────────────────────────────

    @_api_retry
    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET a Personal API path and return decoded JSON ({} when empty)."""
        self._throttle()
        try:
            response = self._session.get(
                f"{_BASE_URL}{path}",
                params=params,
                headers={"Accept": "application/json", "Authorization": f"Bearer {self._token}"},
                timeout=30,
            )
        except requests.RequestException as exc:
            raise GarminApiError(f"Request error on {path}: {exc}", endpoint=path) from exc

        if response.status_code == 401:
            raise GarminAuthError(f"Bearer token rejected on {path} (HTTP 401).")
        if not response.ok:
            retry_after = _retry_after_seconds(response)
            logger.error(
                "Garmin API error",
                path=path,
                status=response.status_code,
                retry_after=retry_after,
                **truncate_for_log(response.text),
            )
            raise GarminApiError(
                f"HTTP {response.status_code} on {path}",
                status_code=response.status_code,
                endpoint=path,
                retry_after=retry_after,
            )
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise GarminEndpointChangedError(
                f"Response from {path} is not valid JSON", endpoint=path
            ) from exc

    # ── Activities ───────────────────────────────────────────────────────────

    def get_activities(self, start: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        """Fetch one page of activity summaries, newest first."""
        path = "/activitylist-service/activities/search/activities"
        data = self._get(path, params={"start": start, "limit": limit})

        # An unexpected shape must fail loudly, not look like an empty account (FR-1.4).
        if not isinstance(data, list):
            shape = sorted(data.keys()) if isinstance(data, dict) else type(data).__name__
            raise GarminEndpointChangedError(
                f"Expected a list of activities, got: {shape}", endpoint=path
            )
        for item in data:
            keys = item.keys() if isinstance(item, dict) else set()
            if not _REQUIRED_ACTIVITY_KEYS.issubset(keys) or not _START_TIME_KEYS & keys:
                raise GarminEndpointChangedError(
                    "Activity has no activityId or no start time; "
                    f"keys present: {sorted(keys)}",
                    endpoint=path,
                )
        logger.debug("Activities page fetched", start=start, returned=len(data))
        return data

    @_api_retry
    def download_activity_file(self, activity_id: int | str) -> bytes:
        """Download the original activity file as ZIP bytes."""
        path = f"/download-service/files/activity/{activity_id}"
        self._throttle()
        try:
            response = self._session.get(
                f"{_BASE_URL}{path}",
                headers={
                    "Accept": "application/zip, application/x-zip-compressed, "
                    "application/octet-stream",
                    "Authorization": f"Bearer {self._token}",
                },
                timeout=60,
            )
        except requests.RequestException as exc:
            raise GarminApiError(
                f"Download error for activity {activity_id}: {exc}", endpoint=path
            ) from exc
        if not response.ok:
            raise GarminApiError(
                f"HTTP {response.status_code} downloading activity {activity_id}",
                status_code=response.status_code,
                endpoint=path,
                retry_after=_retry_after_seconds(response),
            )
        if not response.content:
            raise GarminApiError(
                f"Empty file for activity {activity_id}", status_code=404, endpoint=path
            )
        return response.content

    # ── Daily metrics ────────────────────────────────────────────────────────

    def get_heart_rate_zones(self) -> Any:
        """The user's HR zones as configured in Garmin Connect (one set per sport)."""
        return self._get("/biometric-service/heartRateZones/v2")

    def get_daily_range(self, metric: str, start: date, end: date) -> Any:
        """Fetch one daily metric for an inclusive date range.

        Args:
            metric: A key of DAILY_RANGE_ENDPOINTS.
            start:  First date (inclusive).
            end:    Last date (inclusive).
        """
        path_template, use_query, extra = DAILY_RANGE_ENDPOINTS[metric]
        s, e = start.isoformat(), end.isoformat()
        params: dict[str, Any] = dict(extra)
        if use_query:
            path = path_template
            params.update({"startDate": s, "endDate": e})
        else:
            path = path_template.format(start=s, end=e)
        return self._get(path, params=params or None)
