"""Connect to AWS with the dashboard role and return the data and state clients."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import boto3
from botocore.exceptions import ProfileNotFound

from .catalog import CatalogProvider
from .config import ConfigError, DashboardConfig
from .data import DashboardData
from .state import StateClient


@dataclass(frozen=True)
class Backend:
    config: DashboardConfig
    session: Any
    data: DashboardData
    state: StateClient

    def identity_arn(self) -> str:
        """Who AWS thinks we are; should be the assumed dashboard role."""
        return str(self.session.client("sts").get_caller_identity()["Arn"])


def connect(config: DashboardConfig | None = None) -> Backend:
    config = config or DashboardConfig.from_env()
    try:
        session = boto3.Session(profile_name=config.profile, region_name=config.region)
    except ProfileNotFound as exc:
        raise ConfigError(
            f"AWS profile '{config.profile}' was not found in ~/.aws/config. "
            "Add it as described in docs/05-p3-design.md section 2."
        ) from exc
    catalogs = CatalogProvider(config, session)
    return Backend(
        config=config,
        session=session,
        data=DashboardData(config, catalogs, session.client("s3")),
        state=StateClient(config, session.resource("dynamodb"), session.client("events")),
    )
