"""Dashboard configuration and the catalog provider (no AWS, no heavy libraries)."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from garmin_analytics_datalake.catalog import CatalogProvider
from garmin_analytics_datalake.config import ConfigError, DashboardConfig


class TestConfig:
    def test_requires_the_bucket(self) -> None:
        with pytest.raises(ConfigError, match="GARMIN_LAKE_BUCKET"):
            DashboardConfig.from_env({})

    def test_defaults(self) -> None:
        config = DashboardConfig.from_env({"GARMIN_LAKE_BUCKET": " my-bucket "})
        assert config.lake_bucket == "my-bucket"
        assert config.profile == "garmin-dashboard"
        assert config.region == "eu-central-1"

    def test_ignores_the_shells_default_aws_profile(self) -> None:
        # AWS_PROFILE may name an administrator profile; the dashboard must not use it.
        config = DashboardConfig.from_env(
            {"GARMIN_LAKE_BUCKET": "b", "AWS_PROFILE": "admin"}
        )
        assert config.profile == "garmin-dashboard"

    def test_profile_can_be_overridden(self) -> None:
        config = DashboardConfig.from_env(
            {"GARMIN_LAKE_BUCKET": "b", "GARMIN_AWS_PROFILE": "other"}
        )
        assert config.profile == "other"


def _session(token: str | None = "tok") -> Any:
    frozen = SimpleNamespace(access_key="AKIA", secret_key="secret", token=token)
    credentials = SimpleNamespace(get_frozen_credentials=lambda: frozen)
    return SimpleNamespace(get_credentials=lambda: credentials)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class TestCatalogProvider:
    def _provider(self, session: Any, built: list[dict[str, str]], clock: FakeClock) -> Any:
        def loader(name: str, **properties: str) -> object:
            built.append(properties)
            return object()

        config = DashboardConfig(lake_bucket="b", catalog_ttl_s=100.0)
        return CatalogProvider(config, session, loader=loader, clock=clock)

    def test_passes_temporary_credentials_to_glue_and_s3(self) -> None:
        built: list[dict[str, str]] = []
        self._provider(_session(), built, FakeClock()).get()
        props = built[0]
        assert props["type"] == "glue"
        assert props["glue.access-key-id"] == props["s3.access-key-id"] == "AKIA"
        assert props["glue.session-token"] == props["s3.session-token"] == "tok"
        assert props["s3.region"] == "eu-central-1"

    def test_reuses_the_catalog_until_the_ttl_then_rebuilds(self) -> None:
        built: list[dict[str, str]] = []
        clock = FakeClock()
        provider = self._provider(_session(), built, clock)
        first = provider.get()
        clock.now = 99.0
        assert provider.get() is first
        clock.now = 100.0
        assert provider.get() is not first
        assert len(built) == 2

    def test_concurrent_gets_build_the_catalog_only_once(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        built: list[dict[str, str]] = []
        provider = self._provider(_session(), built, FakeClock())
        with ThreadPoolExecutor(max_workers=8) as pool:
            catalogs = list(pool.map(lambda _: provider.get(), range(8)))
        assert len(built) == 1
        assert all(c is catalogs[0] for c in catalogs)

    def test_invalidate_forces_a_rebuild(self) -> None:
        built: list[dict[str, str]] = []
        provider = self._provider(_session(), built, FakeClock())
        provider.get()
        provider.invalidate()
        provider.get()
        assert len(built) == 2

    def test_no_session_token_is_omitted(self) -> None:
        built: list[dict[str, str]] = []
        self._provider(_session(token=None), built, FakeClock()).get()
        assert "glue.session-token" not in built[0]

    def test_missing_credentials_is_a_clear_error(self) -> None:
        session = SimpleNamespace(get_credentials=lambda: None)
        provider = self._provider(session, [], FakeClock())
        with pytest.raises(ConfigError, match="garmin-dashboard"):
            provider.get()
