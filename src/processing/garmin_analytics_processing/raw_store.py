"""S3 access for processing: read the raw zone, write the validated zone and index.

The index (validated/_index.json) records a fingerprint of the raw files of
every processed activity (S3 ETags of metadata.json and the original file).
An activity is processed again only when its fingerprint changes.
"""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from typing import Any

import boto3
import pyarrow as pa
import pyarrow.parquet as pq
from botocore.exceptions import ClientError

from .schemas import ACTIVITY_STREAMS

ACTIVITIES_PREFIX = "raw/garmin/activities/"
DAILY_PREFIX = "raw/garmin/daily/"
ZONES_KEY = "raw/garmin/profile/heart_rate_zones.json"
INDEX_KEY = "validated/_index.json"


@dataclass
class RawActivity:
    activity_id: int
    prefix: str
    metadata_etag: str | None = None
    file_etag: str | None = None  # activity.zip
    no_file: bool = False  # activity.nofile marker

    @property
    def fingerprint(self) -> str:
        file_part = self.file_etag or ("nofile" if self.no_file else "missing")
        return f"{self.metadata_etag}|{file_part}"


class RawStore:
    def __init__(self, bucket: str, region: str, kms_key_id: str) -> None:
        self._bucket = bucket
        self._kms_key_id = kms_key_id
        self._s3 = boto3.client("s3", region_name=region)

    def _objects(self, prefix: str) -> Iterator[dict[str, Any]]:
        paginator = self._s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self._bucket, Prefix=prefix):
            yield from page.get("Contents", [])

    def list_activities(self) -> dict[int, RawActivity]:
        activities: dict[int, RawActivity] = {}
        for obj in self._objects(ACTIVITIES_PREFIX):
            prefix, _, filename = obj["Key"].rpartition("/")
            try:
                activity_id = int(prefix.rsplit("/", 1)[-1])
            except ValueError:
                continue
            activity = activities.setdefault(activity_id, RawActivity(activity_id, prefix))
            etag = obj["ETag"].strip('"')
            if filename == "metadata.json":
                activity.metadata_etag = etag
            elif filename == "activity.zip":
                activity.file_etag = etag
            elif filename == "activity.nofile":
                activity.no_file = True
        return {k: v for k, v in activities.items() if v.metadata_etag}

    def read_bytes(self, key: str) -> bytes:
        return self._s3.get_object(Bucket=self._bucket, Key=key)["Body"].read()

    def read_json(self, key: str) -> Any:
        return json.loads(self.read_bytes(key))

    def read_activity(self, activity: RawActivity) -> tuple[dict[str, Any], bytes | None]:
        metadata = self.read_json(f"{activity.prefix}/metadata.json")
        data = self.read_bytes(f"{activity.prefix}/activity.zip") if activity.file_etag else None
        return metadata, data

    def daily_keys(self) -> tuple[list[str], str]:
        """Keys of all daily windows and the latest modification time (ISO)."""
        keys, latest = [], ""
        for obj in self._objects(DAILY_PREFIX):
            keys.append(obj["Key"])
            latest = max(latest, obj["LastModified"].isoformat())
        return keys, latest

    def read_zones(self) -> Any:
        """Garmin's HR zone response, or None if ingestion has not stored it yet."""
        try:
            return self.read_json(ZONES_KEY).get("data")
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("NoSuchKey", "404"):
                return None
            raise

    # ── Validated zone ──────────────────────────────────────────────────────

    def _put(self, key: str, body: bytes, content_type: str) -> None:
        self._s3.put_object(
            Bucket=self._bucket, Key=key, Body=body, ContentType=content_type,
            ServerSideEncryption="aws:kms", SSEKMSKeyId=self._kms_key_id,
        )

    def write_validated(
        self, start_date_local: date, activity_id: int, summary: dict[str, Any],
        samples: list[dict[str, Any]],
    ) -> None:
        prefix = (
            f"validated/activities/{start_date_local.year:04d}/{start_date_local.month:02d}"
            f"/{activity_id}"
        )
        self._put(f"{prefix}/summary.parquet", _parquet(pa.Table.from_pylist([summary])),
                  "application/octet-stream")
        if samples:
            table = pa.Table.from_pylist(samples, schema=ACTIVITY_STREAMS)
            self._put(f"{prefix}/streams.parquet", _parquet(table), "application/octet-stream")

    def load_index(self) -> dict[str, Any]:
        try:
            return self.read_json(INDEX_KEY)
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("NoSuchKey", "404"):
                return {"version": 1, "activities": {}, "daily_last_modified": ""}
            raise

    def save_index(self, index: dict[str, Any]) -> None:
        self._put(INDEX_KEY, json.dumps(index).encode(), "application/json")


def _parquet(table: pa.Table) -> bytes:
    buffer = io.BytesIO()
    pq.write_table(table, buffer, compression="zstd")
    return buffer.getvalue()
