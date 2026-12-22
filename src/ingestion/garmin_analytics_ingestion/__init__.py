"""Garmin Analytics ingestion package.

Responsibility: authenticate to Garmin Connect, download raw activity files
and daily metrics, write them immutably to the S3 raw zone, update the sync
bookmark in DynamoDB, and write a sync manifest.

This package must NOT import from processing, datalake, analytics,
recommendations, or app (enforced by import-linter).
"""
