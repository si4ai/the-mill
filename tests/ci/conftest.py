"""Keep unit tests from writing into the CI job summary."""

from __future__ import annotations

import os
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def outer_github_step_summary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A stand-in for the CI summary, set on the env before test fixtures."""
    path = tmp_path_factory.mktemp("ci") / "github_step_summary.md"
    path.write_text("OUTER\n", encoding="utf-8")
    previous = os.environ.get("GITHUB_STEP_SUMMARY")
    os.environ["GITHUB_STEP_SUMMARY"] = str(path)
    try:
        yield path
    finally:
        if previous is None:
            os.environ.pop("GITHUB_STEP_SUMMARY", None)
        else:
            os.environ["GITHUB_STEP_SUMMARY"] = previous


@pytest.fixture(autouse=True)
def isolate_github_step_summary(
    monkeypatch: pytest.MonkeyPatch, outer_github_step_summary: Path
) -> None:
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)


@pytest.fixture(autouse=True)
def isolate_ci_event_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """A pull request into main sets these on the runner; the gate tests pick their own."""
    for name in ("EVENT_NAME", "PR_BASE_REF", "MQ_BASE_REF", "GITHUB_BASE_REF"):
        monkeypatch.delenv(name, raising=False)
