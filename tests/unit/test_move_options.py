# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The move dialog's overwrite option must control what happens on a collision.

Without overwrite a top-level item whose destination already exists is left
alone: the source stays where it is and the destination is untouched. With
overwrite the destination file is replaced and a source directory is merged
into the existing one before the source directory is removed.
"""

import pytest

from app.plugin_system.api import TaskCancelled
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


class CancellingContext(FakeContext):
    def __init__(self, cancel_after):
        super().__init__()
        self.checks = 0
        self.cancel_after = cancel_after

    def check_cancelled(self):
        self.checks += 1
        if self.checks >= self.cancel_after:
            raise TaskCancelled("Task was cancelled")


def run_move(tasks, sources, destination, options):
    context = FakeContext()
    task = tasks.MoveTask(
        [str(path) for path in sources], str(destination), options
    )
    task.run(context)
    return context


def test_existing_file_is_skipped_without_overwrite(tmp_path):
    with load_plugin_modules("move_operation") as tasks:
        source = tmp_path / "source.txt"
        source.write_text("new")
        destination = tmp_path / "destination"
        destination.mkdir()
        (destination / "source.txt").write_text("old")

        context = run_move(tasks, [source], destination, {"overwrite": False})

        assert source.read_text() == "new"
        assert (destination / "source.txt").read_text() == "old"
        assert context.progress_values[-1] == 100


def test_missing_overwrite_option_means_do_not_overwrite(tmp_path):
    with load_plugin_modules("move_operation") as tasks:
        source = tmp_path / "source.txt"
        source.write_text("new")
        destination = tmp_path / "destination"
        destination.mkdir()
        (destination / "source.txt").write_text("old")

        run_move(tasks, [source], destination, {})

        assert source.exists()
        assert (destination / "source.txt").read_text() == "old"


def test_existing_file_is_replaced_with_overwrite(tmp_path):
    with load_plugin_modules("move_operation") as tasks:
        source = tmp_path / "source.txt"
        source.write_text("new")
        destination = tmp_path / "destination"
        destination.mkdir()
        (destination / "source.txt").write_text("old")

        context = run_move(tasks, [source], destination, {"overwrite": True})

        assert not source.exists()
        assert (destination / "source.txt").read_text() == "new"
        assert context.progress_values[-1] == 100


def test_existing_directory_is_skipped_without_overwrite(tmp_path):
    with load_plugin_modules("move_operation") as tasks:
        source = tmp_path / "source"
        source.mkdir()
        (source / "new.txt").write_text("new")

        destination = tmp_path / "destination"
        copied_root = destination / "source"
        copied_root.mkdir(parents=True)
        (copied_root / "old.txt").write_text("old")

        run_move(tasks, [source], destination, {"overwrite": False})

        assert (source / "new.txt").read_text() == "new"
        assert (copied_root / "old.txt").read_text() == "old"
        assert not (copied_root / "new.txt").exists()


def test_existing_directory_is_merged_with_overwrite(tmp_path):
    with load_plugin_modules("move_operation") as tasks:
        source = tmp_path / "source"
        source.mkdir()
        (source / "existing.txt").write_text("new")
        (source / "new.txt").write_text("new")

        destination = tmp_path / "destination"
        copied_root = destination / "source"
        copied_root.mkdir(parents=True)
        (copied_root / "existing.txt").write_text("old")

        run_move(tasks, [source], destination, {"overwrite": True})

        assert not source.exists()
        assert (copied_root / "existing.txt").read_text() == "new"
        assert (copied_root / "new.txt").read_text() == "new"


def test_cross_device_move_can_be_cancelled(tmp_path, monkeypatch):
    """The copy+delete fallback checks cancellation between chunks."""
    with load_plugin_modules("move_operation") as tasks:
        source = tmp_path / "large.bin"
        source.write_bytes(b"x" * (512 * 1024))
        destination = tmp_path / "destination"
        destination.mkdir()

        def cross_device(_src, _dst):
            raise OSError(18, "Invalid cross-device link")

        monkeypatch.setattr(tasks.os, "rename", cross_device)
        context = CancellingContext(cancel_after=3)

        task = tasks.MoveTask(
            [str(source)], str(destination), {"overwrite": True}
        )
        with pytest.raises(TaskCancelled):
            task.run(context)

        assert context.checks == 3
        assert source.read_bytes() == b"x" * (512 * 1024)
