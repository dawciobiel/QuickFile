# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The move dialog's overwrite option must control what happens on a collision.

Without overwrite a top-level item whose destination already exists is left
alone: the source stays where it is and the destination is untouched. With
overwrite the destination file is replaced and a source directory is merged
into the existing one before the source directory is removed.
"""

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
