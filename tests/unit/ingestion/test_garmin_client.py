"""Unit tests for the Garmin Personal API client."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
import requests

from garmin_analytics_common.exceptions import (
    GarminAuthError,
    GarminEndpointChangedError,
)
from garmin_analytics_ingestion.garmin_client import GarminClient, _jwt_expiry


def _make_jwt(exp_offset_hours: int = 23) -> str:
    import base64, json, time
    exp = int(time.time()) + exp_offset_hours * 3600
    payload = base64.urlsafe_b64encode(
        json.dumps({"exp": exp}).encode()
    ).rstrip(b"=").decode()
    return f"header.{payload}.signature"


class TestJwtExpiry:
    def test_extracts_expiry_from_valid_jwt(self) -> None:
        token = _make_jwt(exp_offset_hours=23)
        expiry = _jwt_expiry(token)
        assert expiry is not None
        assert expiry > datetime.now(tz=timezone.utc)

    def test_returns_none_for_malformed_token(self) -> None:
        assert _jwt_expiry("not.a.jwt.at.all.extra") is None
        assert _jwt_expiry("only_one_part") is None


class TestFromApiKey:
    def test_reuses_valid_cached_token(self) -> None:
        future = (datetime.now(tz=timezone.utc) + timedelta(hours=12)).isoformat()
        token = _make_jwt(12)
        client, returned_token, _ = GarminClient.from_api_key(
            "my-key", cached_token=token, cached_expires_at=future
        )
        assert returned_token == token

    def test_exchanges_when_no_cache(self) -> None:
        fresh_token = _make_jwt(23)
        with patch.object(GarminClient, "_exchange_token", return_value=(fresh_token, "2099-01-01T00:00:00+00:00")):
            client, token, _ = GarminClient.from_api_key("my-key")
        assert token == fresh_token

    def test_exchanges_when_token_expires_within_buffer(self) -> None:
        soon = (datetime.now(tz=timezone.utc) + timedelta(minutes=30)).isoformat()
        fresh_token = _make_jwt(23)
        with patch.object(GarminClient, "_exchange_token", return_value=(fresh_token, "2099-01-01T00:00:00+00:00")):
            _, token, _ = GarminClient.from_api_key(
                "key", cached_token="old-token", cached_expires_at=soon
            )
        assert token == fresh_token


class TestExchangeToken:
    """Temporary failures are retried with growing waits; client errors are not."""

    PATCH = "garmin_analytics_ingestion.garmin_client.requests.post"

    def test_retries_server_errors_then_succeeds(self) -> None:
        token = _make_jwt(23)
        replies = [_mock_response(500), _mock_response(503), _mock_response(200, text=token)]
        waits: list[float] = []
        with patch(self.PATCH, side_effect=replies) as post:
            result, _ = GarminClient._exchange_token("key", sleep=waits.append)
        assert result == token
        assert post.call_count == 3
        assert waits == [5.0, 15.0]

    def test_gives_up_after_four_attempts(self) -> None:
        waits: list[float] = []
        with patch(self.PATCH, side_effect=[_mock_response(500)] * 4) as post:
            with pytest.raises(GarminAuthError, match="after 4 attempts.*HTTP 500"):
                GarminClient._exchange_token("key", sleep=waits.append)
        assert post.call_count == 4
        assert waits == [5.0, 15.0, 45.0]

    def test_retries_network_errors(self) -> None:
        token = _make_jwt(23)
        replies = [requests.ConnectionError("down"), _mock_response(200, text=token)]
        with patch(self.PATCH, side_effect=replies):
            result, _ = GarminClient._exchange_token("key", sleep=lambda _: None)
        assert result == token

    @pytest.mark.parametrize("status", [400, 401, 403])
    def test_client_errors_are_not_retried(self, status: int) -> None:
        with patch(self.PATCH, side_effect=[_mock_response(status)] * 4) as post:
            with pytest.raises(GarminAuthError):
                GarminClient._exchange_token("key", sleep=lambda _: None)
        assert post.call_count == 1


def _mock_response(status: int, body: object = None, text: str = "") -> MagicMock:
    mock = MagicMock(spec=requests.Response)
    mock.status_code = status
    mock.ok = status < 400
    mock.headers = {}
    mock.json.return_value = body
    mock.text = text
    mock.content = text.encode() if text else b"content"
    return mock


@pytest.fixture()
def mock_session() -> MagicMock:
    return MagicMock(spec=requests.Session)


@pytest.fixture()
def client(mock_session: MagicMock) -> GarminClient:
    return GarminClient(bearer_token="test-token", session=mock_session)


class TestGetActivities:
    def test_returns_list_on_success(self, client: GarminClient, mock_session: MagicMock) -> None:
        activities = [
            {"activityId": 1, "activityName": "Run", "startTimeLocal": "2024-01-01 08:00:00"}
        ]
        mock_session.get.return_value = _mock_response(200, activities)
        result = client.get_activities(start=0, limit=1)
        assert len(result) == 1
        assert result[0]["activityId"] == 1

    def test_raises_endpoint_changed_on_missing_keys(
        self, client: GarminClient, mock_session: MagicMock
    ) -> None:
        mock_session.get.return_value = _mock_response(200, [{"some_other_key": "value"}])
        with pytest.raises(GarminEndpointChangedError):
            client.get_activities()

    def test_accepts_activity_without_name(
        self, client: GarminClient, mock_session: MagicMock
    ) -> None:
        # Garmin omits activityName for untitled activities.
        untitled = {"activityId": 7, "beginTimestamp": 1700000000000}
        mock_session.get.return_value = _mock_response(200, [untitled])
        assert client.get_activities() == [untitled]

    def test_raises_when_any_activity_lacks_start_time(
        self, client: GarminClient, mock_session: MagicMock
    ) -> None:
        good = {"activityId": 1, "startTimeLocal": "2024-01-01 08:00:00"}
        bad = {"activityId": 2}
        mock_session.get.return_value = _mock_response(200, [good, bad])
        with pytest.raises(GarminEndpointChangedError, match="no start time"):
            client.get_activities()

    def test_raises_when_response_is_not_a_list(
        self, client: GarminClient, mock_session: MagicMock
    ) -> None:
        mock_session.get.return_value = _mock_response(200, {"activityList": []})
        with pytest.raises(GarminEndpointChangedError, match="activityList"):
            client.get_activities()

    def test_waits_for_retry_after_on_429(
        self, client: GarminClient, mock_session: MagicMock
    ) -> None:
        limited = _mock_response(429, {})
        limited.headers = {"Retry-After": "7"}
        ok = _mock_response(200, [])
        mock_session.get.side_effect = [limited, ok]
        client._min_interval = 0  # Keep the request throttle out of the sleep count.

        with patch("tenacity.nap.time.sleep") as fake_sleep:
            assert client.get_activities() == []

        fake_sleep.assert_called_once_with(8.0)  # Retry-After + 1 second.

    def test_does_not_retry_permanent_404(
        self, client: GarminClient, mock_session: MagicMock
    ) -> None:
        from garmin_analytics_common.exceptions import GarminApiError

        mock_session.get.return_value = _mock_response(404, {})
        with pytest.raises(GarminApiError):
            client.get_activities()
        assert mock_session.get.call_count == 1

    def test_returns_empty_list_on_empty_response(
        self, client: GarminClient, mock_session: MagicMock
    ) -> None:
        mock_session.get.return_value = _mock_response(200, [])
        result = client.get_activities()
        assert result == []

    def test_raises_auth_error_on_401(
        self, client: GarminClient, mock_session: MagicMock
    ) -> None:
        mock_session.get.return_value = _mock_response(401, {})
        with pytest.raises(GarminAuthError):
            client.get_activities()
