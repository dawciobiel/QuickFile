# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Rate limiting for the bundled copy plugin.

The limit is expressed in bytes per second; ``0`` means unlimited. The copy
loop writes 64 KiB chunks and then sleeps just enough to keep the average rate
at or below the limit. Sleeps are split into short slices so cancellation and
pause stay responsive even for a very low limit.
"""

import importlib
import sys
from contextlib import contextmanager

import pytest

from app.plugin_system.api import TaskCancelled
from tests.plugin_helpers import get_latest_plugin_path


@contextmanager
def load_copy_tasks():
    """Import the latest copy plugin modules the way the sandbox runtime does."""
    version_dir = get_latest_plugin_path("org.quickfile", "copy_operation")
    saved = {name: sys.modules.pop(name, None) for name in ("plugin", "tasks")}
    sys.path.insert(0, version_dir)
    try:
        yield importlib.import_module("tasks")
    finally:
        sys.path.remove(version_dir)
        sys.modules.pop("plugin", None)
        sys.modules.pop("tasks", None)
        for name, module in saved.items():
            if module is not None:
                sys.modules[name] = module


class FakeTime:
    """Deterministic replacement for the ``time`` module used by ``tasks``."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FakeContext:
    def __init__(self, cancel_after=None):
        self.checks = 0
        self.waits = 0
        self.progress_values = []
        self.cancel_after = cancel_after

    def check_cancelled(self):
        self.checks += 1
        if self.cancel_after is not None and self.checks >= self.cancel_after:
            raise TaskCancelled("Task was cancelled")

    def wait_if_paused(self):
        self.waits += 1

    def progress(self, percentage):
        self.progress_values.append(percentage)


def test_copy_task_sleeps_to_keep_the_average_rate(tmp_path, monkeypatch):
    with load_copy_tasks() as tasks:
        fake_time = FakeTime()
        monkeypatch.setattr(tasks, "time", fake_time)

        source = tmp_path / "source.bin"
        source.write_bytes(b"x" * (256 * 1024))
        destination = tmp_path / "destination"

        task = tasks.CopyTask(
            [str(source)],
            str(destination),
            {"speed_limit_bytes_per_second": 256 * 1024},
        )
        context = FakeContext()

        task.run(context)

        assert (destination / "source.bin").read_bytes() == source.read_bytes()
        assert fake_time.now >= 1.0
        assert fake_time.sleeps
        assert all(0 < seconds <= 0.05 for seconds in fake_time.sleeps)
        assert context.checks > 1


def test_copy_task_without_a_limit_never_sleeps(tmp_path, monkeypatch):
    with load_copy_tasks() as tasks:
        fake_time = FakeTime()
        monkeypatch.setattr(tasks, "time", fake_time)

        source = tmp_path / "source.bin"
        source.write_bytes(b"x" * (256 * 1024))
        destination = tmp_path / "destination"

        task = tasks.CopyTask(
            [str(source)],
            str(destination),
            {"speed_limit_bytes_per_second": 0},
        )

        task.run(FakeContext())

        assert (destination / "source.bin").exists()
        assert fake_time.sleeps == []


def test_throttle_stops_immediately_when_cancelled(monkeypatch):
    with load_copy_tasks() as tasks:
        fake_time = FakeTime()
        monkeypatch.setattr(tasks, "time", fake_time)
        task = tasks.CopyTask([], ".", {"speed_limit_bytes_per_second": 1024})
        task._throttle_start = 0.0
        task.copied_size = 1024 * 1024
        context = FakeContext(cancel_after=2)

        with pytest.raises(TaskCancelled):
            task._throttle(context)

        assert fake_time.now < 1.0


@pytest.mark.parametrize(
    "raw, expected",
    [
        (None, 0),
        (0, 0),
        (-5, 0),
        (1024, 1024),
        ("2048", 2048),
        ("not-a-number", 0),
    ],
)
def test_speed_limit_option_is_normalised(raw, expected):
    with load_copy_tasks() as tasks:
        options = {} if raw is None else {"speed_limit_bytes_per_second": raw}

        task = tasks.CopyTask([], ".", options)

        assert task.speed_limit == expected
