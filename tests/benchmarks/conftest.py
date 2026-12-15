"""Pytest configuration for benchmark integration tests."""
from __future__ import annotations


def pytest_configure(config) -> None:
    config.addinivalue_line("markers", "docker: requires Docker Linux daemon and socialexec-ci:py312 image")
