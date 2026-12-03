# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The copy dialog options must describe what the plugin really does.

``overwrite`` defaults to off: existing destination files are left alone while
new ones are copied. ``preserve_timestamp`` defaults to on and controls whether
``shutil.copystat`` runs after a file is written.
"""

import os

import pytest

from tests.plugin_helpers import load_plugin_modules


class FakeContext:
    def __init__(self):
        self.progress_values = []

    def check_cancelled(self):
        pass

    def wait_if_paused(self):
        pass

    def progress(self, percentage):
        self.progress_values.append(percentage)


class FakeTime:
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


def run_copy(tasks, sources, destination, options):
    task = tasks.CopyTask([str(path) for path in sources], str(destination), options)
    task.run(FakeContext())
    return task


def test_existing_file_is_skipped_without_overwrite(tmp_path):
    with load_plugin_modules("copy_operation") as tasks:
        source = tmp_path / "source.txt"
        source.write_text("new")
        destination = tmp_path / "destination"
        destination.mkdir()
        (destination / "source.txt").write_text("old")

        run_copy(tasks, [source], destination, {"overwrite": False})

        assert (destination / "source.txt").read_text() == "old"


def test_missing_overwrite_option_means_do_not_overwrite(tmp_path):
    with load_plugin_modules("copy_operation") as tasks:
        source = tmp_path / "source.txt"
        source.write_text("new")
        destination = tmp_path / "destination"
        destination.mkdir()
        (destination / "source.txt").write_text("old")

        run_copy(tasks, [source], destination, {})

        assert (destination / "source.txt").read_text() == "old"


def test_existing_file_is_replaced_with_overwrite(tmp_path):
    with load_plugin_modules("copy_operation") as tasks:
        source = tmp_path / "source.txt"
        source.write_text("new")
        destination = tmp_path / "destination"
        destination.mkdir()
        (destination / "source.txt").write_text("old")

        run_copy(tasks, [source], destination, {"overwrite": True})

        assert (destination / "source.txt").read_text() == "new"


def test_directory_copy_merges_and_keeps_existing_files(tmp_path):
    with load_plugin_modules("copy_operation") as tasks:
        source = tmp_path / "source"
        source.mkdir()
        (source / "existing.txt").write_text("new")
        (source / "new.txt").write_text("new")

        destination = tmp_path / "destination"
        copied_root = destination / "source"
        copied_root.mkdir(parents=True)
        (copied_root / "existing.txt").write_text("old")

        run_copy(tasks, [source], destination, {"overwrite": False})

        assert (copied_root / "existing.txt").read_text() == "old"
        assert (copied_root / "new.txt").read_text() == "new"


def test_preserve_timestamp_copies_the_modification_date(tmp_path):
    with load_plugin_modules("copy_operation") as tasks:
        source = tmp_path / "source.txt"
        source.write_text("data")
        os.utime(source, (1_000_000, 1_000_000))
        destination = tmp_path / "destination"

        run_copy(
            tasks,
            [source],
            destination,
            {"overwrite": False, "preserve_timestamp": True},
        )

        copied = destination / "source.txt"
        assert copied.stat().st_mtime == pytest.approx(1_000_000, abs=1)


def test_without_preserve_timestamp_uses_the_current_date(tmp_path):
    with load_plugin_modules("copy_operation") as tasks:
        source = tmp_path / "source.txt"
        source.write_text("data")
        os.utime(source, (1_000_000, 1_000_000))
        destination = tmp_path / "destination"

        run_copy(
            tasks,
            [source],
            destination,
            {"overwrite": False, "preserve_timestamp": False},
        )

        copied = destination / "source.txt"
        assert copied.stat().st_mtime > 1_500_000_000


def test_skipped_files_do_not_consume_the_speed_limit(tmp_path, monkeypatch):
    with load_plugin_modules("copy_operation") as tasks:
        fake_time = FakeTime()
        monkeypatch.setattr(tasks, "time", fake_time)

        source = tmp_path / "source.bin"
        source.write_bytes(b"x" * (64 * 1024))
        destination = tmp_path / "destination"
        destination.mkdir()
        (destination / "source.bin").write_bytes(b"old")

        run_copy(
            tasks,
            [source],
            destination,
            {
                "overwrite": False,
                "speed_limit_bytes_per_second": 1024,
            },
        )

        assert (destination / "source.bin").read_bytes() == b"old"
        assert fake_time.sleeps == []
