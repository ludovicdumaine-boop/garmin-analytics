"""S3 access for the terrain step.

Reads each activity's stream (validated/activities/yyyy/mm/<id>/streams.parquet)
and writes next to it terrain.parquet (one terrain height per stream row).
The per-activity results (gain, loss, status) are collected in one small JSON file,
lake/terrain/summary.json, which the dashboard reads in a single request.
"""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from typing import Any

import boto3
import pyarrow as pa
import pyarrow.parquet as pq
from botocore.exceptions import ClientError

from .models import StreamObject

STREAMS_PREFIX = "validated/activities/"
SUMMARY_KEY = "lake/terrain/summary.json"
STREAM_COLUMNS = ("t_offset_s", "lat", "lon", "altitude_m")

TERRAIN_SCHEMA = pa.schema([("t_offset_s", pa.float64()), ("terrain_altitude_m", pa.float64())])


class TerrainStore:
    def __init__(self, bucket: str, region: str, kms_key_id: str = "alias/garmin-analytics-data") -> None:
        self._bucket = bucket
        self._kms_key_id = kms_key_id
        self._s3 = boto3.client("s3", region_name=region)

    def _objects(self, prefix: str) -> Iterator[dict[str, Any]]:
        for page in self._s3.get_paginator("list_objects_v2").paginate(Bucket=self._bucket, Prefix=prefix):
            yield from page.get("Contents", [])

    def list_streams(self) -> dict[int, StreamObject]:
        streams: dict[int, StreamObject] = {}
        for obj in self._objects(STREAMS_PREFIX):
            parts = obj["Key"].split("/")
            if parts[-1] != "streams.parquet" or len(parts) < 2:
                continue
            try:
                activity_id = int(parts[-2])
            except ValueError:
                continue
            streams[activity_id] = StreamObject(activity_id, obj["Key"], obj["ETag"].strip('"'))
        return streams

    def read_stream(self, key: str) -> dict[str, list[Any]]:
        """The columns the terrain step needs. A missing column comes back as all None."""
        body = self._s3.get_object(Bucket=self._bucket, Key=key)["Body"].read()
        parquet = pq.ParquetFile(io.BytesIO(body))
        present = [c for c in STREAM_COLUMNS if c in parquet.schema_arrow.names]
        data = parquet.read(columns=present).to_pydict()
        rows = parquet.metadata.num_rows
        return {c: data.get(c, [None] * rows) for c in STREAM_COLUMNS}

    def write_terrain(self, stream_key: str, t_offsets: list[float | None],
                      heights: list[float | None]) -> None:
        table = pa.Table.from_pydict(
            {"t_offset_s": t_offsets, "terrain_altitude_m": heights}, schema=TERRAIN_SCHEMA
        )
        buffer = io.BytesIO()
        pq.write_table(table, buffer, compression="zstd")
        self._put(stream_key.removesuffix("streams.parquet") + "terrain.parquet",
                  buffer.getvalue(), "application/octet-stream")

    def load_summary(self) -> dict[str, Any] | None:
        try:
            body = self._s3.get_object(Bucket=self._bucket, Key=SUMMARY_KEY)["Body"].read()
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("NoSuchKey", "404"):
                return None
            raise
        return json.loads(body)  # type: ignore[no-any-return]

    def save_summary(self, summary: dict[str, Any]) -> None:
        self._put(SUMMARY_KEY, json.dumps(summary, separators=(",", ":")).encode(), "application/json")

    def _put(self, key: str, body: bytes, content_type: str) -> None:
        self._s3.put_object(
            Bucket=self._bucket, Key=key, Body=body, ContentType=content_type,
            ServerSideEncryption="aws:kms", SSEKMSKeyId=self._kms_key_id,
        )
