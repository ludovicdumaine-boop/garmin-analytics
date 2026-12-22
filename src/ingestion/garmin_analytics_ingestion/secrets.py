"""Secrets Manager helpers for the ingestion Lambda.

Secrets are fetched once at cold-start and cached at module level.
Values are never logged.

Secret formats
--------------
GarminLD (garmin_api_key_secret_arn):
    Raw API key string — not JSON-wrapped.

garmin-analytics/garmin-bearer-token (garmin_bearer_token_secret_arn):
    JSON: {"token": "<jwt>", "expires_at": "<iso-datetime>"}
    Empty JSON "{}" on first use.
"""

from __future__ import annotations

import json
from typing import Any

import boto3
from botocore.exceptions import ClientError

from garmin_analytics_common.exceptions import GarminAuthError
from garmin_analytics_common.logging import get_logger

logger = get_logger(__name__)

_cache: dict[str, Any] = {}


def _client(region: str) -> Any:
    return boto3.client("secretsmanager", region_name=region)


def get_api_key(secret_arn: str, region: str) -> str:
    """Return the raw Garmin personal API key string.

    The GarminLD secret stores the key as a plain string (not JSON),
    so this returns SecretString directly.

    Args:
        secret_arn: ARN of the GarminLD secret.
        region:     AWS region name.

    Returns:
        API key string.

    Raises:
        GarminAuthError: If the secret cannot be retrieved or is empty.
    """
    cache_key = f"apikey:{secret_arn}"
    if cache_key in _cache:
        return _cache[cache_key]  # type: ignore[return-value]

    try:
        response = _client(region).get_secret_value(SecretId=secret_arn)
    except ClientError as exc:
        logger.error(
            "Failed to retrieve API key secret",
            secret_arn=secret_arn,
            error_code=exc.response["Error"]["Code"],
        )
        raise GarminAuthError(
            f"Could not retrieve API key: {exc.response['Error']['Code']}"
        ) from exc

    key: str = response.get("SecretString", "").strip()

    # Secrets created as key/value pairs in the AWS console are stored as JSON,
    # e.g. {"GarminLD": "<key>"}. Accept that form as well as a raw string.
    if key.startswith("{"):
        try:
            parsed = json.loads(key)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict) and len(parsed) == 1:
            only_value = next(iter(parsed.values()))
            key = only_value.strip() if isinstance(only_value, str) else ""
        elif isinstance(parsed, dict):
            candidate = parsed.get("api_key") or parsed.get("GarminLD") or ""
            key = candidate.strip() if isinstance(candidate, str) else ""

    if not key:
        raise GarminAuthError(
            "API key secret is empty. Populate the GarminLD secret before running."
        )

    _cache[cache_key] = key
    logger.info("API key retrieved", secret_arn=secret_arn)
    return key


def get_cached_bearer_token(secret_arn: str, region: str) -> dict[str, Any]:
    """Return the cached bearer token dict, or {} if not yet set.

    Args:
        secret_arn: ARN of the bearer token cache secret.
        region:     AWS region name.

    Returns:
        Dict with keys "token" and "expires_at", or empty dict.
    """
    try:
        response = _client(region).get_secret_value(SecretId=secret_arn)
        raw = response.get("SecretString", "{}")
        result: dict[str, Any] = json.loads(raw)
        return result
    except (ClientError, json.JSONDecodeError) as exc:
        logger.warning(
            "Could not read bearer token cache — will exchange API key",
            error=str(exc),
        )
        return {}


def put_bearer_token(
    secret_arn: str,
    token: str,
    expires_at: str,
    region: str,
) -> None:
    """Persist a fresh bearer token to the cache secret.

    Args:
        secret_arn:  ARN of the bearer token cache secret.
        token:       The JWT bearer token string.
        expires_at:  ISO-8601 UTC expiry datetime.
        region:      AWS region name.
    """
    value = json.dumps({"token": token, "expires_at": expires_at})
    try:
        _client(region).put_secret_value(
            SecretId=secret_arn,
            SecretString=value,
        )
        logger.info("Bearer token cached", secret_arn=secret_arn, expires_at=expires_at)
    except ClientError as exc:
        # Non-fatal — the Lambda will just re-exchange on the next run.
        logger.warning(
            "Failed to cache bearer token",
            secret_arn=secret_arn,
            error_code=exc.response["Error"]["Code"],
        )
