# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Long-path integration tests that need a real Windows filesystem.

The pure string rules live in ``test_win_paths.py`` and run everywhere. These
tests create paths longer than ``MAX_PATH`` and exercise the real file
manager, copy/move/delete tasks, ZIP archiver, 7z archiver, search, checksums,
file splitting, viewer and editor. They are skipped on Linux and macOS and run
in the dedicated Windows CI job.
"""

import hashlib
import importlib
import importlib.util
import os
import platform
import sys
import zipfile
from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
from PyQt6.QtGui import QColor, QImage

from file_operations.file_manager import FileManager
from tests.plugin_helpers import get_latest_plugin_path, load_plugin_modules
from utils.win_paths import extended_path

pytestmark = pytest.mark.skipif(
    platform.system() != "Windows",
    reason="Long path behaviour needs a real Windows filesystem",
)


class FakeContext:
    def __init__(self):
        self.progress_values = []
        self.logs = []
        self.events = []

    def check_cancelled(self):
        pass

    def wait_if_paused(self):
        pass

    def is_cancelled(self):
        return False

    def progress(self, percentage):
        self.progress_values.append(percentage)

    def log(self, level, message):
        self.logs.append((level, message))

    def event(self, name, payload):
        self.events.append((name, payload))


@pytest.fixture
def theme_manager():
    manager = MagicMock()
    manager.get_current_theme_data.return_value = {
        "foreground": "#000000",
        "code_highlighting": {},
    }
    return manager


@pytest.fixture
def editor_plugin_module():
    version_dir = get_latest_plugin_path("org.quickfile", "standard_editor")
    saved = {
        name: module
        for name, module in list(sys.modules.items())
        if name == "plugin" or name == "widgets" or name.startswith("widgets.")
    }
    for name in saved:
        sys.modules.pop(name, None)

    sys.path.insert(0, version_dir)
    try:
        yield importlib.import_module("plugin")
    finally:
        sys.path.remove(version_dir)
        for name in list(sys.modules):
            if name == "plugin" or name == "widgets" or name.startswith("widgets."):
                sys.modules.pop(name, None)
        sys.modules.update(saved)


def load_viewer_module():
    version_dir = get_latest_plugin_path("org.quickfile", "standard_viewer")
    spec = importlib.util.spec_from_file_location(
        "windows_long_path_viewer",
        os.path.join(version_dir, "file_viewer_dialog.py"),
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


def test_7z_round_trip_keeps_long_paths_and_names(tmp_path):
    with load_plugin_modules("sevenzip_archiver") as tasks:
        source_dir = make_long_directory(tmp_path / "source")
        source = write_file(source_dir, "payload.bin")
        archive_dir = make_long_directory(tmp_path / "archives")
        archive = os.path.join(archive_dir, "archive.7z")

        tasks.CreateSevenZipTask([source], archive, {}).run(FakeContext())
        assert exists(archive)

        extracted_dir = make_long_directory(tmp_path / "extracted")
        tasks.ExtractSevenZipTask(archive, extracted_dir, {}).run(FakeContext())
        assert exists(os.path.join(extracted_dir, "payload.bin"))


def test_search_finds_items_in_a_long_path(tmp_path):
    with load_plugin_modules("search_standard") as tasks:
        directory = make_long_directory(tmp_path / "search")
        target = write_file(directory, "report.txt", b"data")

        ctx = FakeContext()
        tasks.SearchTask(directory, {"file_name": "*.txt"}).run(ctx)

        paths = [
            payload["path"]
            for name, payload in ctx.events
            if name == "item_found"
        ]
        assert target in paths
        assert all(not path.startswith("\\\\?\\") for path in paths)


def test_checksum_reads_a_file_in_a_long_path(tmp_path):
    with load_plugin_modules("checksum_standard") as tasks:
        directory = make_long_directory(tmp_path / "checksum")
        target = write_file(directory, "payload.bin", b"data")

        results = tasks.ChecksumTask(target, ["sha256"]).run(FakeContext())

        assert results["sha256"] == hashlib.sha256(b"data").hexdigest()


def test_split_and_join_keep_long_paths(tmp_path):
    with load_plugin_modules("file_splitter") as tasks:
        source_dir = make_long_directory(tmp_path / "split-source")
        target = write_file(source_dir, "payload.bin", b"abcdef")
        parts_dir = make_long_directory(tmp_path / "split-parts")

        tasks.SplitFileTask(
            target,
            parts_dir,
            {"chunk_size": 2, "generate_checksum": True},
        ).run(FakeContext())

        assert exists(os.path.join(parts_dir, "payload.bin.001"))
        assert exists(os.path.join(parts_dir, "payload.bin.crc32"))

        joined_dir = make_long_directory(tmp_path / "split-joined")
        tasks.JoinFilesTask(
            os.path.join(parts_dir, "payload.bin.001"),
            joined_dir,
            {"output_filename": "joined.bin"},
        ).run(FakeContext())

        joined = os.path.join(joined_dir, "joined.bin")
        assert exists(joined)
        with open(extended_path(joined), "rb") as handle:
            assert handle.read() == b"abcdef"


def test_viewer_reads_text_and_images_from_a_long_path(
    qapp, theme_manager, tmp_path
):
    module = load_viewer_module()
    directory = make_long_directory(tmp_path / "viewer")

    text_path = write_file(directory, "note.txt", b"hello")
    viewer = module.FileViewerWindow(text_path, theme_manager)
    try:
        assert viewer.text_edit.toPlainText() == "hello"
    finally:
        viewer.deleteLater()

    image = QImage(2, 2, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    buffer.close()

    image_path = os.path.join(directory, "image.png")
    with open(extended_path(image_path), "wb") as handle:
        handle.write(bytes(data))

    viewer = module.FileViewerWindow(image_path, theme_manager)
    try:
        assert viewer.current_view_mode == "picture"
        assert viewer.original_pixmap is not None
        assert not viewer.original_pixmap.isNull()
    finally:
        viewer.deleteLater()


def test_editor_reads_and_saves_a_file_in_a_long_path(
    qapp, theme_manager, editor_plugin_module, tmp_path
):
    directory = make_long_directory(tmp_path / "editor")
    target = write_file(directory, "note.txt", b"original")

    plugin = editor_plugin_module.StandardEditorPlugin()
    window = plugin.open_editor(target, theme_manager, None)
    try:
        editor = window.editor_widget.editor
        assert editor.toPlainText() == "original"

        editor.setPlainText("updated")
        assert window.editor_widget.save_file()

        with open(extended_path(target), "r", encoding="utf-8") as handle:
            assert handle.read() == "updated"
    finally:
        window.editor_widget.editor.document().setModified(False)
        window.close()

