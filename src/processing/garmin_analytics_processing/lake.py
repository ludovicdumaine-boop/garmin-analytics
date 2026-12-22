"""Curated zone: Iceberg tables through pyiceberg (Glue catalog in AWS).

Per-activity tables are updated by deleting the activity's rows and appending
the new ones in one transaction, so a re-processed activity never appears
twice. Aggregate tables are overwritten in full.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pyarrow as pa
from pyiceberg.catalog import Catalog, load_catalog
from pyiceberg.expressions import In
from pyiceberg.table import Table

from garmin_analytics_common.logging import get_logger

from .schemas import TABLES

logger = get_logger(__name__)


class Lake:
    def __init__(self, catalog: Catalog, database: str, location_root: str | None = None) -> None:
        self._catalog = catalog
        self._database = database
        self._location_root = location_root
        self._tables: dict[str, Table] = {}

    @classmethod
    def glue(cls, bucket: str, database: str, region: str) -> Lake:
        catalog = load_catalog(
            "glue", **{"type": "glue", "glue.region": region, "s3.region": region}
        )
        return cls(catalog, database, location_root=f"s3://{bucket}/lake")

    def table(self, name: str) -> Table:
        if name in self._tables:
            return self._tables[name]
        identifier = (self._database, name)
        if self._catalog.table_exists(identifier):
            tbl = self._catalog.load_table(identifier)
        else:
            # Tables are deliberately unpartitioned: writing a partitioned table
            # needs pyiceberg-core (42 MB), which would push the Lambda package
            # over the 250 MB limit. See docs/04-p2-design.md section 9.
            location = f"{self._location_root}/{name}" if self._location_root else None
            tbl = self._catalog.create_table(identifier, schema=TABLES[name], location=location)
            logger.info("Iceberg table created", table=name)
        self._tables[name] = tbl
        return tbl

    def replace_activities(
        self, name: str, rows: Sequence[dict[str, Any]], activity_ids: Sequence[int]
    ) -> None:
        """Delete these activities' rows, then append the new rows (one commit)."""
        tbl = self.table(name)
        with tbl.transaction() as tx:
            if activity_ids:
                tx.delete(In("activity_id", list(activity_ids)))
            if rows:
                tx.append(pa.Table.from_pylist(list(rows), schema=TABLES[name]))

    def overwrite(self, name: str, rows: Sequence[dict[str, Any]]) -> None:
        self.table(name).overwrite(pa.Table.from_pylist(list(rows), schema=TABLES[name]))

    def read(self, name: str, columns: Sequence[str]) -> list[dict[str, Any]]:
        return self.table(name).scan(selected_fields=tuple(columns)).to_arrow().to_pylist()
