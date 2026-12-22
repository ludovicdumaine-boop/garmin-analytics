"""Read access to the prepared data for the local dashboard.

The only dashboard code that touches AWS. Pages receive Polars DataFrames and
plain dicts and never see boto3 or pyiceberg. Import the pieces you need
(`backend.connect`, `config.ConfigError`) directly: this package's __init__ is
empty so that tests of the light modules do not need Polars or pyarrow.
"""
