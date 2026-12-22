"""The number of worker processes is a setting, not the number of CPU cores."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest


@pytest.mark.parametrize(("value", "expected"), [(None, "4"), ("", "4"), ("6", "6")])
def test_worker_concurrency(value, expected):
    # A new process, because the Celery app reads its settings on import.
    env = {k: v for k, v in os.environ.items() if k != "WORKER_CONCURRENCY"}
    if value is not None:
        env["WORKER_CONCURRENCY"] = value
    code = (
        "from workers.celery_app import celery_app;"
        "print(celery_app.conf.worker_concurrency)"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True
    )
    assert out.stdout.strip().splitlines()[-1] == expected
