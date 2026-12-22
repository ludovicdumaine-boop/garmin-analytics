"""Mint a Garmin bearer token on this PC and store it where the ingestion Lambda reads it.

The Lambda reuses a cached token while it has more than an hour left, and only
asks Garmin for a new one after that. If Garmin refuses the Lambda's token
requests (as it did from 17 December 2026) but accepts them from this PC, a token
minted here keeps the sync running for about 23 hours.

Usage: python scripts/refresh_bearer_token.py
Uses your normal AWS credentials. Prints no secrets.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src" / "common"), str(ROOT / "src" / "ingestion")]

from garmin_analytics_ingestion.garmin_client import GarminClient  # noqa: E402
from garmin_analytics_ingestion.secrets import get_api_key  # noqa: E402

REGION = "eu-central-1"
API_KEY_SECRET = "GarminLD"
TOKEN_CACHE_SECRET = "garmin-analytics/garmin-bearer-token"


def main() -> None:
    api_key = get_api_key(API_KEY_SECRET, REGION)
    token, expires_at = GarminClient._exchange_token(api_key)
    boto3.client("secretsmanager", region_name=REGION).put_secret_value(
        SecretId=TOKEN_CACHE_SECRET,
        SecretString=json.dumps({"token": token, "expires_at": expires_at}),
    )
    print(f"Stored a bearer token valid until {expires_at}")


if __name__ == "__main__":
    main()
