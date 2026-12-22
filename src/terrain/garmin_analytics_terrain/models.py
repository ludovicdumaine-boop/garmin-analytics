"""Small shared types (no AWS or pyarrow imports, so they are cheap to import in tests)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StreamObject:
    """An activity's stream file in the validated zone."""

    activity_id: int
    key: str
    etag: str
