"""Shared fixtures for the agent tests."""

from __future__ import annotations

import pytest


@pytest.fixture
def short_model_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Agent model calls time out after 50 ms instead of 20 s."""
    import app.agents.base as base

    monkeypatch.setattr(base, "MODEL_CALL_TIMEOUT_S", 0.05)
    monkeypatch.setattr(base, "MIN_MODEL_CALL_TIMEOUT_S", 0.01)
