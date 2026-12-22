"""Unit tests for the common exceptions module."""
from __future__ import annotations

from garmin_analytics_common.exceptions import (
    GarminAnalyticsError,
    GarminApiError,
    GarminAuthError,
    GarminEndpointChangedError,
    IcebergMergeError,
    SchemaValidationError,
    SyncBookmarkError,
)


def test_base_exception_hierarchy() -> None:
    assert issubclass(GarminAuthError, GarminAnalyticsError)
    assert issubclass(GarminApiError, GarminAnalyticsError)
    assert issubclass(GarminEndpointChangedError, GarminApiError)
    assert issubclass(SchemaValidationError, GarminAnalyticsError)
    assert issubclass(IcebergMergeError, GarminAnalyticsError)
    assert issubclass(SyncBookmarkError, GarminAnalyticsError)


def test_garmin_api_error_carries_metadata() -> None:
    exc = GarminApiError("bad request", status_code=400, endpoint="/activities")
    assert exc.status_code == 400
    assert exc.endpoint == "/activities"
    assert str(exc) == "bad request"


def test_schema_validation_error_carries_activity_id() -> None:
    exc = SchemaValidationError("missing field", activity_id="12345", field="startTime")
    assert exc.activity_id == "12345"
    assert exc.field == "startTime"


def test_garmin_endpoint_changed_is_api_error() -> None:
    exc = GarminEndpointChangedError("keys missing", endpoint="get_activities")
    assert isinstance(exc, GarminApiError)
    assert isinstance(exc, GarminAnalyticsError)
