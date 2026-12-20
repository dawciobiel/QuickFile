# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import pytest
from PyQt6.QtCore import QTimer

from app.enums import TaskType
from app.task_queue_manager import Task

def test_move_file_success(tmp_path, async_plugin_test_env):
    """Tests successful file move using the new plugin architecture."""
    plugin_manager, background_task_manager, async_test_helper_factory = async_plugin_test_env
    async_helper = async_test_helper_factory("org.quickfile.move_operation")

    source_file = tmp_path / "source.txt"
    source_file.write_text("Hello World")
    dest_dir = tmp_path / "dest"
    dest_dir.mkdir()

    options = {"plugin_id": "org.quickfile.move_operation"}
    task = Task(TaskType.MOVE, source_paths=[str(source_file)], destination_path=str(dest_dir), options=options)

    background_task_manager.register_plugin_task(task, async_helper.plugin_wrapper)

    async_helper.plugin_wrapper.execute_task(
        task_id=task.id,
        action_id="move_items",
        source_paths=[str(source_file)],
        destination_path=str(dest_dir),
        options=options
    )

    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(lambda: async_helper.task_finished_event.exit(3))
    timer.start(5000)
    
    exit_code = async_helper.task_finished_event.exec()
    timer.stop()

    if exit_code == 3:
        pytest.fail("Timeout waiting for move task")
    elif exit_code != 0:
        pytest.fail(f"Move task failed: {async_helper.failed_error}")

    assert not source_file.exists()
    assert (dest_dir / "source.txt").exists()
    assert (dest_dir / "source.txt").read_text() == "Hello World"
