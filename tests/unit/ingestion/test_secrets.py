"""Unit tests for the secrets helper module."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

from garmin_analytics_common.exceptions import GarminAuthError
from garmin_analytics_ingestion.secrets import (
    get_api_key,
    get_cached_bearer_token,
    put_bearer_token,
)


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, "GetSecretValue")


@pytest.fixture(autouse=True)
def clear_cache() -> None:
    """Clear the module-level secrets cache before each test."""
    import garmin_analytics_ingestion.secrets as s
    s._cache.clear()


class TestGetApiKey:
    def test_returns_raw_string(self) -> None:
        with patch("garmin_analytics_ingestion.secrets._client") as mock_client_fn:
            mock_client_fn.return_value.get_secret_value.return_value = {
                "SecretString": "my-api-key-abc123"
            }
            result = get_api_key("arn:aws:secretsmanager:eu-central-1:123:secret:GarminLD", "eu-central-1")
        assert result == "my-api-key-abc123"

    def test_strips_whitespace(self) -> None:
        with patch("garmin_analytics_ingestion.secrets._client") as mock_client_fn:
            mock_client_fn.return_value.get_secret_value.return_value = {
                "SecretString": "  my-api-key  \n"
            }
            result = get_api_key("arn:test", "eu-central-1")
        assert result == "my-api-key"

    def test_unwraps_single_value_json_secret(self) -> None:
        with patch("garmin_analytics_ingestion.secrets._client") as mock_client_fn:
            mock_client_fn.return_value.get_secret_value.return_value = {
                "SecretString": '{"GarminLD": "the-real-key"}'
            }
            result = get_api_key("arn:test", "eu-central-1")
        assert result == "the-real-key"

    def test_raises_on_empty_key(self) -> None:
        with patch("garmin_analytics_ingestion.secrets._client") as mock_client_fn:
            mock_client_fn.return_value.get_secret_value.return_value = {
                "SecretString": ""
            }
            with pytest.raises(GarminAuthError, match="empty"):
                get_api_key("arn:test", "eu-central-1")

    def test_raises_on_client_error(self) -> None:
        with patch("garmin_analytics_ingestion.secrets._client") as mock_client_fn:
            mock_client_fn.return_value.get_secret_value.side_effect = _client_error("AccessDeniedException")
            with pytest.raises(GarminAuthError):
                get_api_key("arn:test", "eu-central-1")

    def test_caches_on_second_call(self) -> None:
        with patch("garmin_analytics_ingestion.secrets._client") as mock_client_fn:
            mock_client_fn.return_value.get_secret_value.return_value = {
                "SecretString": "cached-key"
            }
            get_api_key("arn:test", "eu-central-1")
            get_api_key("arn:test", "eu-central-1")
        # Should only have called get_secret_value once.
        assert mock_client_fn.return_value.get_secret_value.call_count == 1


class TestGetCachedBearerToken:
    def test_returns_parsed_dict(self) -> None:
        with patch("garmin_analytics_ingestion.secrets._client") as mock_client_fn:
            mock_client_fn.return_value.get_secret_value.return_value = {
                "SecretString": '{"token": "jwt123", "expires_at": "2024-01-01T12:00:00+00:00"}'
            }
            result = get_cached_bearer_token("arn:test", "eu-central-1")
        assert result["token"] == "jwt123"

    def test_returns_empty_dict_on_error(self) -> None:
        with patch("garmin_analytics_ingestion.secrets._client") as mock_client_fn:
            mock_client_fn.return_value.get_secret_value.side_effect = _client_error("ResourceNotFoundException")
            result = get_cached_bearer_token("arn:test", "eu-central-1")
        assert result == {}

    def test_returns_empty_dict_on_empty_json(self) -> None:
        with patch("garmin_analytics_ingestion.secrets._client") as mock_client_fn:
            mock_client_fn.return_value.get_secret_value.return_value = {
                "SecretString": "{}"
            }
            result = get_cached_bearer_token("arn:test", "eu-central-1")
        assert result == {}


class TestPutBearerToken:
    def test_writes_json_to_secret(self) -> None:
        with patch("garmin_analytics_ingestion.secrets._client") as mock_client_fn:
            put_bearer_token("arn:test", "jwt456", "2024-06-01T00:00:00+00:00", "eu-central-1")
            call_kwargs = mock_client_fn.return_value.put_secret_value.call_args[1]
        import json
        value = json.loads(call_kwargs["SecretString"])
        assert value["token"] == "jwt456"
        assert value["expires_at"] == "2024-06-01T00:00:00+00:00"

    def test_does_not_raise_on_client_error(self) -> None:
        with patch("garmin_analytics_ingestion.secrets._client") as mock_client_fn:
            mock_client_fn.return_value.put_secret_value.side_effect = _client_error("AccessDeniedException")
            # Should log a warning but not raise.
            put_bearer_token("arn:test", "jwt", "2024-01-01T00:00:00+00:00", "eu-central-1")
