"""Processing: raw zone -> validated Parquet -> curated Iceberg tables -> aggregates.

Never talks to Garmin. pyarrow and pyiceberg are imported only by schemas.py,
lake.py and raw_store.py, so parsing and per-activity calculations can be
tested without them.
"""
