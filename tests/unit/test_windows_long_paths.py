# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Long-path integration tests that need a real Windows filesystem.

The pure string rules live in ``test_win_paths.py`` and run everywhere. These
tests create paths longer than ``MAX_PATH`` and exercise the real file
manager, copy/move/delete tasks and ZIP archiver. They are skipped on Linux
and macOS and run in the dedicated Windows CI job.
"""

import os
import platform
import zipfile

import pytest

from file_operations.file_manager import FileManager
from tests.plugin_helpers import load_plugin_modules
from utils.win_paths import extended_path

pytestmark = pytest.mark.skipif(
    platform.system() != "Windows",
    reason="Long path behaviour needs a real Windows filesystem",
)


class FakeContext:
    def __init__(self):
        self.progress_values = []
        self.logs = []

    def check_cancelled(self):
        pass

    def wait_if_paused(self):
        pass

    def progress(self, percentage):
        self.progress_values.append(percentage)

    def log(self, level, message):
        self.logs.append((level, message))


def make_long_directory(root, components=12, width=20):
    """Create a directory whose absolute path is longer than 260 characters."""
    path = str(root)
    for index in range(components):
        name = f"{index:02d}" + ("x" * (width - 2))
        path = os.path.join(path, name)
    os.makedirs(extended_path(path), exist_ok=True)
    assert len(path) > 260
    return path


def write_file(directory, name, content=b"data"):
    path = os.path.join(directory, name)
    with open(extended_path(path), "wb") as handle:
        handle.write(content)
    return path


def exists(path):
    return os.path.isfile(extended_path(path))


def test_the_file_manager_creates_and_renames_a_file_in_a_long_path(tmp_path):
    manager = FileManager()
    directory = make_long_directory(tmp_path / "files")

    message = manager.create_file(directory, "report.txt")
    original = os.path.join(directory, "report.txt")
    assert exists(original)
    assert not message.startswith("\\\\?\\")

    manager.rename_item(original, "renamed.txt")
    assert not exists(original)
    assert exists(os.path.join(directory, "renamed.txt"))


def test_the_file_manager_rejects_a_name_that_windows_cannot_store(tmp_path):
    manager = FileManager()
    directory = tmp_path / "files"
    directory.mkdir()

    with pytest.raises(ValueError, match="255"):
        manager.create_file(directory, "a" * 256)

    with pytest.raises(ValueError, match="reserved"):
        manager.create_directory(directory, "CON")

    with pytest.raises(ValueError, match="cannot end"):
        manager.create_file(directory, "report.")


def test_copy_preserves_a_long_path_and_the_original_name(tmp_path):
    with load_plugin_modules("copy_operation") as tasks:
        source_dir = make_long_directory(tmp_path / "source")
        source = write_file(source_dir, "payload.bin")
        destination_dir = make_long_directory(tmp_path / "destination")

        tasks.CopyTask([source], destination_dir, {}).run(FakeContext())

        copied = os.path.join(destination_dir, "payload.bin")
        assert exists(copied)
        assert os.path.getsize(extended_path(copied)) == 4


def test_move_preserves_a_long_path_and_the_original_name(tmp_path):
    with load_plugin_modules("move_operation") as tasks:
        source_dir = make_long_directory(tmp_path / "source")
        source = write_file(source_dir, "payload.bin")
        destination_dir = make_long_directory(tmp_path / "destination")

        tasks.MoveTask([source], destination_dir, {}).run(FakeContext())

        moved = os.path.join(destination_dir, "payload.bin")
        assert exists(moved)
        assert not exists(source)


def test_permanent_delete_removes_items_in_a_long_path(tmp_path):
    with load_plugin_modules("delete_operation") as tasks:
        source_dir = make_long_directory(tmp_path / "source")
        source = write_file(source_dir, "payload.bin")

        tasks.DeleteTask(
            [source], {"move_to_trash": False}
        ).run(FakeContext())

        assert not os.path.lexists(extended_path(source))


def test_zip_round_trip_keeps_long_paths_and_names(tmp_path):
    with load_plugin_modules("zip_archiver") as tasks:
        source_dir = make_long_directory(tmp_path / "source")
        source = write_file(source_dir, "payload.bin")
        archive_dir = make_long_directory(tmp_path / "archives")
        archive = os.path.join(archive_dir, "archive.zip")

        tasks.CreateZipTask([source], archive, {}).run(FakeContext())
        assert exists(archive)

        extracted_dir = make_long_directory(tmp_path / "extracted")
        tasks.ExtractZipTask(archive, extracted_dir, {}).run(FakeContext())
        assert exists(os.path.join(extracted_dir, "payload.bin"))


def test_extract_writes_a_long_member_name(tmp_path):
    with load_plugin_modules("zip_archiver") as tasks:
        archive_dir = make_long_directory(tmp_path / "archives")
        archive = os.path.join(archive_dir, "long-member.zip")
        member = "nested/" + ("n" * 120) + ".txt"
        with zipfile.ZipFile(extended_path(archive), "w") as zip_file:
            zip_file.writestr(member, "content")

        extracted_dir = make_long_directory(tmp_path / "extracted")
        tasks.ExtractZipTask(archive, extracted_dir, {}).run(FakeContext())

        target = os.path.join(extracted_dir, *member.split("/"))
        assert exists(target)
