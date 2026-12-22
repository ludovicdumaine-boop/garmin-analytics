"""The Iceberg catalog (Glue), built with explicit temporary credentials.

pyiceberg reads data files through pyarrow, which may not understand an AWS
profile that assumes a role. So the credentials are resolved here with boto3
and handed to pyiceberg as plain keys. The catalog is rebuilt periodically,
before those keys expire.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from .config import ConfigError, DashboardConfig


def _default_loader(name: str, **properties: str) -> Any:
    from pyiceberg.catalog import load_catalog  # Imported late: heavy, and optional in tests.

    return load_catalog(name, **properties)


class CatalogProvider:
    def __init__(
        self,
        config: DashboardConfig,
        session: Any,
        loader: Callable[..., Any] = _default_loader,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._config = config
        self._session = session
        self._loader = loader
        self._clock = clock
        self._catalog: Any = None
        self._built_at = 0.0
        # Tables are read from several threads at once; build the catalog only once.
        self._lock = threading.Lock()

    def get(self) -> Any:
        """The current catalog, rebuilt when it is older than the configured TTL."""
        with self._lock:
            expired = self._clock() - self._built_at >= self._config.catalog_ttl_s
            if self._catalog is None or expired:
                self._build()
            return self._catalog

    def invalidate(self) -> None:
        """Force a rebuild on the next `get()` (for example after an expired token)."""
        with self._lock:
            self._catalog = None

    def _build(self) -> None:
        credentials = self._session.get_credentials()
        if credentials is None:
            raise ConfigError(
                f"No AWS credentials for profile '{self._config.profile}'. "
                "Check ~/.aws/config (see docs/05-p3-design.md section 2)."
            )
        frozen = credentials.get_frozen_credentials()
        region = self._config.region
        properties = {
            "type": "glue",
            "glue.region": region,
            "glue.access-key-id": frozen.access_key,
            "glue.secret-access-key": frozen.secret_key,
            "s3.region": region,
            "s3.access-key-id": frozen.access_key,
            "s3.secret-access-key": frozen.secret_key,
        }
        if frozen.token:
            properties["glue.session-token"] = frozen.token
            properties["s3.session-token"] = frozen.token
        self._catalog = self._loader("glue", **properties)
        self._built_at = self._clock()
