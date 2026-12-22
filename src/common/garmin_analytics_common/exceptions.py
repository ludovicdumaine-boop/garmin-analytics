"""Domain exception hierarchy for the Garmin Analytics platform.

All custom exceptions inherit from GarminAnalyticsError so callers can
catch platform-level errors with a single clause when needed, while still
allowing precise handling at a finer level.
"""


class GarminAnalyticsError(Exception):
    """Base class for all platform-specific exceptions."""


# ── Ingestion ────────────────────────────────────────────────────────────────


class GarminAuthError(GarminAnalyticsError):
    """Raised when authentication to Garmin Connect fails or the session expires."""


class GarminApiError(GarminAnalyticsError):
    """Raised when a Garmin Connect API call returns an unexpected response.

    Attributes:
        status_code: HTTP status code from the failed response, if available.
        endpoint:    The API endpoint that was called.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        endpoint: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.endpoint = endpoint
        self.retry_after = retry_after


class GarminEndpointChangedError(GarminApiError):
    """Raised when a Garmin endpoint returns unexpected structure, suggesting
    the unofficial API has changed (FR-1.4).  Triggers an alert rather than
    a silent empty sync.
    """


class PartialSyncError(GarminAnalyticsError):
    """Raised when an ingestion run would produce a partial result (e.g. some
    activities fetched, some failed) and the caller chooses to abort instead of
    writing a partial manifest.
    """


# ── Processing / parsing ─────────────────────────────────────────────────────


class SchemaValidationError(GarminAnalyticsError):
    """Raised when an activity fails Pydantic schema validation during Stage A.

    This is a *permanent* error — the activity is flagged in DynamoDB and
    skipped; it does not block other activities.

    Attributes:
        activity_id: Garmin activity identifier.
        field:       Name of the field that failed validation, if known.
    """

    def __init__(
        self,
        message: str,
        *,
        activity_id: str | None = None,
        field: str | None = None,
    ) -> None:
        super().__init__(message)
        self.activity_id = activity_id
        self.field = field


class FitParseError(GarminAnalyticsError):
    """Raised when a FIT file cannot be decoded."""


class IcebergMergeError(GarminAnalyticsError):
    """Raised when a pyiceberg MERGE operation fails."""


# ── State / configuration ────────────────────────────────────────────────────


class SyncBookmarkError(GarminAnalyticsError):
    """Raised when the sync bookmark cannot be read from or written to DynamoDB."""


class SettingsError(GarminAnalyticsError):
    """Raised when settings cannot be loaded or are invalid."""
