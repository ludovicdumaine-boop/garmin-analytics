"""Shared pytest fixtures for unit tests."""
from __future__ import annotations

import pytest


@pytest.fixture()
def aws_region() -> str:
    return "eu-central-1"
