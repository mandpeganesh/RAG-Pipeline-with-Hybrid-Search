"""Smoke tests: every top-level package imports cleanly."""

from __future__ import annotations

import importlib

import pytest

_PACKAGES = (
    "app",
    "core",
    "ingestion",
    "retrieval",
    "generation",
    "workers",
    "eval",
)


@pytest.mark.unit
@pytest.mark.parametrize("module", _PACKAGES)
def test_top_level_package_importable(module: str) -> None:
    importlib.import_module(module)
