"""S3 raw-zone writer.

Responsibility: write raw files and manifests to the S3 raw zone.
All writes use SSE-KMS.  This module has no knowledge of Garmin or DynamoDB.

Path conventions (from architecture §3.2):
  Activities:     raw/garmin/activities/{yyyy}/{mm}/{activity_id}/
  Daily metrics:  raw/garmin/daily/{metric}/{window_start}.json  (28-day windows)
  Manifests:      raw/manifest/{run_id}.json
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Any

import boto3
from botocore.exceptions import ClientError

from garmin_analytics_common.logging import get_logger

logger = get_logger(__name__)


class S3RawWriter:
    """Writes raw Garmin data to the S3 raw zone.

    Args:
        bucket:    S3 bucket name.
        kms_key_id: KMS key ARN or alias to use for server-side encryption.
        region:    AWS region name.
    """

    def __init__(self, bucket: str, kms_key_id: str, region: str) -> None:
        self._bucket = bucket
        self._kms_key_id = kms_key_id
        self._client = boto3.client("s3", region_name=region)

    # ── Internal helpers ─────────────────────────────────────────────────────

    def _put(self, key: str, body: bytes, content_type: str) -> None:
        """PUT a single object to S3 with SSE-KMS.

        Args:
            key:          S3 object key.
            body:         Raw bytes to upload.
            content_type: MIME type of the content.

        Raises:
            ClientError: Propagated from boto3 on upload failure.
        """
        try:
            self._client.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=body,
                ContentType=content_type,
                ServerSideEncryption="aws:kms",
                SSEKMSKeyId=self._kms_key_id,
            )
            logger.debug("S3 object written", bucket=self._bucket, key=key, bytes=len(body))
        except ClientError as exc:
            logger.error(
                "S3 PutObject failed",
                bucket=self._bucket,
                key=key,
                error_code=exc.response["Error"]["Code"],
            )
            raise

    @staticmethod
    def _activity_prefix(activity_id: int | str, activity_date: date) -> str:
        return (
            f"raw/garmin/activities/"
            f"{activity_date.year:04d}/{activity_date.month:02d}/{activity_id}"
        )

    # ── Public interface ─────────────────────────────────────────────────────

    def write_activity_metadata(
        self,
        activity_id: int | str,
        activity_date: date,
        metadata: dict[str, Any],
    ) -> str:
        """Write the raw Garmin API JSON metadata for an activity.

        Args:
            activity_id:   Garmin numeric activity ID.
            activity_date: Date of the activity (used in the S3 key path).
            metadata:      Raw dict returned by the Garmin API.

        Returns:
            S3 key of the written object.
        """
        key = f"{self._activity_prefix(activity_id, activity_date)}/metadata.json"
        self._put(key, json.dumps(metadata).encode(), "application/json")
        return key

    def write_activity_file(
        self,
        activity_id: int | str,
        activity_date: date,
        file_format: str,
        data: bytes,
    ) -> str:
        """Write a raw FIT, TCX, or GPX file for an activity.

        Args:
            activity_id:   Garmin numeric activity ID.
            activity_date: Date of the activity.
            file_format:   One of "fit", "tcx", "gpx".
            data:          Raw file bytes.

        Returns:
            S3 key of the written object.
        """
        content_types = {
            "fit": "application/octet-stream",
            "tcx": "application/xml",
            "gpx": "application/gpx+xml",
        }
        key = (
            f"{self._activity_prefix(activity_id, activity_date)}"
            f"/activity.{file_format}"
        )
        self._put(key, data, content_types.get(file_format, "application/octet-stream"))
        return key

    @staticmethod
    def daily_range_key(metric: str, window_start: date) -> str:
        """S3 key for one metric over one 28-day window, named by its start date."""
        return f"raw/garmin/daily/{metric}/{window_start.isoformat()}.json"

    def write_daily_range(
        self,
        metric: str,
        window_start: date,
        fetched_end: date,
        data: Any,
    ) -> str:
        """Write one daily metric's raw API response for one window.

        Recent windows are rewritten on later runs; bucket versioning keeps
        the earlier copies.
        """
        key = self.daily_range_key(metric, window_start)
        body = {
            "metric": metric,
            "start": window_start.isoformat(),
            "end": fetched_end.isoformat(),
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "data": data,
        }
        self._put(key, json.dumps(body).encode(), "application/json")
        return key

    def write_profile(self, name: str, data: Any) -> str:
        """Write a profile response (e.g. HR zones), replacing the previous copy.

        Bucket versioning keeps earlier versions.
        """
        key = f"raw/garmin/profile/{name}.json"
        body = {"fetched_at": datetime.now(timezone.utc).isoformat(), "data": data}
        self._put(key, json.dumps(body).encode(), "application/json")
        return key

    def oldest_activity_date(self) -> date | None:
        """Return the first day of the oldest month with a stored activity."""
        root = "raw/garmin/activities/"
        years = self._child_prefixes(root)
        if not years:
            return None
        oldest_year = min(years)
        months = self._child_prefixes(f"{root}{oldest_year}/")
        if not months:
            return None
        return date(int(oldest_year), int(min(months)), 1)

    def _child_prefixes(self, prefix: str) -> list[str]:
        """List numeric 'folder' names directly under a prefix."""
        response = self._client.list_objects_v2(
            Bucket=self._bucket, Prefix=prefix, Delimiter="/"
        )
        names = [p["Prefix"][len(prefix) :].rstrip("/") for p in response.get("CommonPrefixes", [])]
        return [n for n in names if n.isdigit()]

    def write_manifest(
        self,
        run_id: str,
        manifest: dict[str, Any],
    ) -> str:
        """Write the sync manifest object that triggers the processing Lambda.

        The manifest is written last after all activity and daily-metric objects
        are safely in S3.  EventBridge fires on this object's creation
        (architecture §2, step 2).

        Args:
            run_id:   UUID for this sync run.
            manifest: Dict containing run metadata, activity counts, and S3 keys.

        Returns:
            S3 key of the manifest object.
        """
        manifest["written_at"] = datetime.now(timezone.utc).isoformat()
        key = f"raw/manifest/{run_id}.json"
        self._put(key, json.dumps(manifest).encode(), "application/json")
        logger.info("Sync manifest written", key=key, run_id=run_id)
        return key

    def read_json(self, key: str) -> Any | None:
        """A stored JSON object, or None if it does not exist."""
        try:
            body = self._client.get_object(Bucket=self._bucket, Key=key)["Body"].read()
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("NoSuchKey", "404"):
                return None
            raise
        return json.loads(body)

    def activities_without_file(self) -> list[tuple[int, date]]:
        """Activities with a summary but neither a file nor a 'no file' marker.

        These are downloads that failed (for example HTTP 500 from Garmin). The
        date is the first day of the activity's month, which is all the key needs.
        """
        found: dict[str, set[str]] = {}
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self._bucket, Prefix="raw/garmin/activities/"):
            for obj in page.get("Contents", []):
                prefix, _, name = obj["Key"].rpartition("/")
                found.setdefault(prefix, set()).add(name)
        missing = []
        for prefix, names in found.items():
            if "metadata.json" not in names or names & {"activity.zip", "activity.nofile"}:
                continue
            parts = prefix.split("/")  # raw/garmin/activities/yyyy/mm/<id>
            try:
                missing.append((int(parts[-1]), date(int(parts[-3]), int(parts[-2]), 1)))
            except (ValueError, IndexError):
                continue
        return sorted(missing)

    def object_exists(self, key: str) -> bool:
        """Return True if an S3 object already exists (idempotency check).

        Args:
            key: S3 object key to check.
        """
        try:
            self._client.head_object(Bucket=self._bucket, Key=key)
            return True
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "404":
                return False
            raise
