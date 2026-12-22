"""Unit tests for the S3 raw-zone writer."""
from __future__ import annotations

import json
from datetime import date
from unittest.mock import MagicMock, call, patch

import pytest
from botocore.exceptions import ClientError

from garmin_analytics_ingestion.s3_writer import S3RawWriter


@pytest.fixture()
def mock_s3() -> MagicMock:
    return MagicMock()


@pytest.fixture()
def writer(mock_s3: MagicMock) -> S3RawWriter:
    with patch("garmin_analytics_ingestion.s3_writer.boto3") as mock_boto:
        mock_boto.client.return_value = mock_s3
        w = S3RawWriter("test-bucket", "alias/test-key", "eu-central-1")
        w._client = mock_s3  # type: ignore[assignment]
        return w


class TestWriteActivityMetadata:
    def test_key_format(self, writer: S3RawWriter, mock_s3: MagicMock) -> None:
        mock_s3.put_object.return_value = {}
        key = writer.write_activity_metadata(
            activity_id=12345,
            activity_date=date(2024, 3, 15),
            metadata={"activityId": 12345},
        )
        assert key == "raw/garmin/activities/2024/03/12345/metadata.json"

    def test_put_uses_kms(self, writer: S3RawWriter, mock_s3: MagicMock) -> None:
        mock_s3.put_object.return_value = {}
        writer.write_activity_metadata(12345, date(2024, 3, 15), {"k": "v"})
        call_kwargs = mock_s3.put_object.call_args[1]
        assert call_kwargs["ServerSideEncryption"] == "aws:kms"
        assert call_kwargs["SSEKMSKeyId"] == "alias/test-key"

    def test_metadata_serialised_as_json(self, writer: S3RawWriter, mock_s3: MagicMock) -> None:
        mock_s3.put_object.return_value = {}
        metadata = {"activityId": 99, "name": "Morning run"}
        writer.write_activity_metadata(99, date(2024, 1, 1), metadata)
        body = mock_s3.put_object.call_args[1]["Body"]
        assert json.loads(body) == metadata


class TestWriteActivityFile:
    @pytest.mark.parametrize(
        "fmt,expected_content_type",
        [
            ("fit", "application/octet-stream"),
            ("tcx", "application/xml"),
            ("gpx", "application/gpx+xml"),
        ],
    )
    def test_content_type_per_format(
        self,
        writer: S3RawWriter,
        mock_s3: MagicMock,
        fmt: str,
        expected_content_type: str,
    ) -> None:
        mock_s3.put_object.return_value = {}
        writer.write_activity_file(1, date(2024, 6, 1), fmt, b"bytes")
        ct = mock_s3.put_object.call_args[1]["ContentType"]
        assert ct == expected_content_type

    def test_key_contains_format_extension(self, writer: S3RawWriter, mock_s3: MagicMock) -> None:
        mock_s3.put_object.return_value = {}
        key = writer.write_activity_file(42, date(2024, 6, 1), "fit", b"data")
        assert key.endswith("/activity.fit")


class TestWriteManifest:
    def test_manifest_key_contains_run_id(self, writer: S3RawWriter, mock_s3: MagicMock) -> None:
        mock_s3.put_object.return_value = {}
        key = writer.write_manifest("run-abc-123", {"activities_fetched": 5})
        assert key == "raw/manifest/run-abc-123.json"

    def test_manifest_includes_written_at(self, writer: S3RawWriter, mock_s3: MagicMock) -> None:
        mock_s3.put_object.return_value = {}
        writer.write_manifest("run-xyz", {})
        body = json.loads(mock_s3.put_object.call_args[1]["Body"])
        assert "written_at" in body


class TestOldestActivityDate:
    def test_returns_first_day_of_oldest_month(
        self, writer: S3RawWriter, mock_s3: MagicMock
    ) -> None:
        root = "raw/garmin/activities/"
        mock_s3.list_objects_v2.side_effect = [
            {"CommonPrefixes": [{"Prefix": f"{root}2014/"}, {"Prefix": f"{root}2012/"}]},
            {"CommonPrefixes": [{"Prefix": f"{root}2012/07/"}, {"Prefix": f"{root}2012/03/"}]},
        ]
        assert writer.oldest_activity_date() == date(2012, 3, 1)

    def test_returns_none_when_no_activities(
        self, writer: S3RawWriter, mock_s3: MagicMock
    ) -> None:
        mock_s3.list_objects_v2.return_value = {}
        assert writer.oldest_activity_date() is None


class TestObjectExists:
    def test_returns_true_when_object_found(
        self, writer: S3RawWriter, mock_s3: MagicMock
    ) -> None:
        mock_s3.head_object.return_value = {"ContentLength": 100}
        assert writer.object_exists("some/key") is True

    def test_returns_false_on_404(self, writer: S3RawWriter, mock_s3: MagicMock) -> None:
        mock_s3.head_object.side_effect = ClientError(
            {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject"
        )
        assert writer.object_exists("missing/key") is False

    def test_propagates_non_404_errors(self, writer: S3RawWriter, mock_s3: MagicMock) -> None:
        mock_s3.head_object.side_effect = ClientError(
            {"Error": {"Code": "403", "Message": "Forbidden"}}, "HeadObject"
        )
        with pytest.raises(ClientError):
            writer.object_exists("forbidden/key")
