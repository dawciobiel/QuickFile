# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The bundled 7z archiver creates and extracts archives without a backend.

``py7zr`` is a host dependency, so the plugin can be shipped with the
application instead of asking the user to install ``7z``. These tests exercise
the task classes directly, including cancellation and the zip-slip guard.

Specification: ``docs/architecture/plugins/sevenzip-archiver.md``.
"""

import py7zr
import pytest
from PyQt6.QtCore import QTimer

from app.enums import TaskType
from app.plugin_system.api import TaskCancelled
from app.task_queue_manager import Task
from tests.plugin_helpers import load_plugin_modules


class FakeContext:
    def __init__(self, cancelled=False):
        self.cancelled = cancelled
        self.progress_values = []

    def check_cancelled(self):
        if self.cancelled:
            raise TaskCancelled("Task was cancelled")

    def wait_if_paused(self):
        pass

    def progress(self, percentage):
        self.progress_values.append(percentage)


@pytest.fixture
def tasks_module():
    with load_plugin_modules("sevenzip_archiver") as module:
        yield module


def test_create_7z_writes_nested_files_and_reports_progress(tmp_path, tasks_module):
    source_dir = tmp_path / "source"
    (source_dir / "subdir").mkdir(parents=True)
    (source_dir / "file1.txt").write_text("Hello", encoding="utf-8")
    (source_dir / "subdir" / "file2.txt").write_text("World", encoding="utf-8")
    single_file = tmp_path / "single.txt"
    single_file.write_text("Single", encoding="utf-8")
    destination = tmp_path / "archive.7z"
    context = FakeContext()

    result = tasks_module.CreateSevenZipTask(
        [str(source_dir), str(single_file)], str(destination), {}
    ).run(context)

    assert result == {"archive_path": str(destination)}
    assert destination.is_file()
    with py7zr.SevenZipFile(destination) as archive:
        assert set(archive.getnames()) == {
            "source/file1.txt",
            "source/subdir/file2.txt",
            "single.txt",
        }
    assert context.progress_values[-1] == 100


def test_create_7z_supports_the_store_mode(tmp_path, tasks_module):
    source = tmp_path / "file.txt"
    source.write_text("Hello", encoding="utf-8")
    destination = tmp_path / "archive.7z"

    tasks_module.CreateSevenZipTask(
        [str(source)],
        str(destination),
        {"compression": "copy", "compresslevel": 9},
    ).run(FakeContext())

    with py7zr.SevenZipFile(destination) as archive:
        assert archive.getnames() == ["file.txt"]


def test_create_7z_refuses_an_unknown_compression(tmp_path, tasks_module):
    source = tmp_path / "file.txt"
    source.write_text("Hello", encoding="utf-8")

    with pytest.raises(ValueError, match="7z compression"):
        tasks_module.CreateSevenZipTask(
            [str(source)],
            str(tmp_path / "archive.7z"),
            {"compression": "brotli"},
        ).run(FakeContext())


def test_create_7z_stops_when_the_task_is_cancelled(tmp_path, tasks_module):
    source = tmp_path / "file.txt"
    source.write_text("Hello", encoding="utf-8")
    destination = tmp_path / "archive.7z"

    with pytest.raises(TaskCancelled):
        tasks_module.CreateSevenZipTask(
            [str(source)], str(destination), {}
        ).run(FakeContext(cancelled=True))

    assert not destination.exists()


def test_extract_7z_writes_nested_files_and_empty_directories(
    tmp_path, tasks_module
):
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    source = tmp_path / "archive.7z"
    with py7zr.SevenZipFile(source, "w") as archive:
        archive.writestr("hello", "file.txt")
        archive.writestr("world", "nested/inner.txt")
        archive.write(str(empty_dir), "empty")
    destination = tmp_path / "extracted"
    context = FakeContext()

    result = tasks_module.ExtractSevenZipTask(
        str(source), str(destination), {}
    ).run(context)

    assert result == {"extract_path": str(destination)}
    assert (destination / "file.txt").read_text(encoding="utf-8") == "hello"
    assert (
        destination / "nested" / "inner.txt"
    ).read_text(encoding="utf-8") == "world"
    assert (destination / "empty").is_dir()
    assert context.progress_values[-1] == 100


@pytest.mark.parametrize(
    "member_name",
    [
        "../escape.txt",
        "nested/../../escape.txt",
        "..\\escape.txt",
    ],
)
def test_extract_7z_refuses_members_that_escape_the_destination(
    tmp_path, tasks_module, member_name
):
    destination = tmp_path / "extracted"
    task = tasks_module.ExtractSevenZipTask(
        str(tmp_path / "archive.7z"), str(destination), {}
    )

    with pytest.raises(ValueError, match="escapes"):
        task._safe_target(member_name)


def test_extract_7z_refuses_an_absolute_member_path(tmp_path, tasks_module):
    destination = tmp_path / "extracted"
    task = tasks_module.ExtractSevenZipTask(
        str(tmp_path / "archive.7z"), str(destination), {}
    )
    outside = tmp_path / "outside.txt"

    with pytest.raises(ValueError, match="escapes"):
        task._safe_target(str(outside))


def test_extract_7z_stops_when_the_task_is_cancelled(tmp_path, tasks_module):
    source = tmp_path / "archive.7z"
    with py7zr.SevenZipFile(source, "w") as archive:
        archive.writestr("hello", "file.txt")
    destination = tmp_path / "extracted"

    with pytest.raises(TaskCancelled):
        tasks_module.ExtractSevenZipTask(
            str(source), str(destination), {}
        ).run(FakeContext(cancelled=True))

    assert not (destination / "file.txt").exists()


def test_create_7z_runs_through_the_sandboxed_plugin(
    tmp_path, async_plugin_test_env
):
    """The real plugin process must be able to import py7zr."""
    plugin_manager, background_task_manager, helper_factory = (
        async_plugin_test_env
    )
    helper = helper_factory("org.quickfile.sevenzip_archiver")

    source_dir = tmp_path / "source"
    source_dir.mkdir()
    (source_dir / "file.txt").write_text("Hello", encoding="utf-8")
    destination = tmp_path / "archive.7z"
    options = {"plugin_id": "org.quickfile.sevenzip_archiver"}
    task = Task(
        TaskType.CREATE_ARCHIVE,
        source_paths=[str(source_dir)],
        destination_path=str(destination),
        options=options,
    )
    background_task_manager.register_plugin_task(
        task, helper.plugin_wrapper
    )

    helper.plugin_wrapper.execute_task(
        task_id=task.id,
        action_id="create_archive",
        source_paths=[str(source_dir)],
        destination_path=str(destination),
        options=options,
    )

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(lambda: helper.task_finished_event.exit(3))
    timer.start(5000)
    exit_code = helper.task_finished_event.exec()
    timer.stop()

    if exit_code == 3:
        pytest.fail("Timeout waiting for 7z task")
    if exit_code != 0:
        pytest.fail(f"7z task failed: {helper.failed_error}")

    assert destination.is_file()
    with py7zr.SevenZipFile(destination) as archive:
        assert archive.getnames() == ["source/file.txt"]

