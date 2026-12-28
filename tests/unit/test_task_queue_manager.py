# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""
Tests for resolving a task to a plugin in TaskQueueManager.

The regression these tests exist for: the copy/move/delete dialogs stored the
plugin *type* ("org.quickfile.standard_operations") in ``options["plugin_id"]``.
No loaded plugin has that id, so the queue reported
``Task ... failed: Plugin not found.`` and the operation never started.
"""

from unittest.mock import MagicMock

import pytest

from app.enums import TaskStatus, TaskType
from app.plugin_ids import COPY_PLUGIN_ID
from app.task_queue_manager import Task, TaskQueueManager


@pytest.fixture
def plugin_manager():
    manager = MagicMock()
    manager.get_plugin_by_id.return_value = None
    return manager


@pytest.fixture
def queue(qapp, plugin_manager):
    background_task_manager = MagicMock()
    background_task_manager.plugin_wrappers = {}
    return TaskQueueManager(
        file_manager=MagicMock(),
        directory_synchronizer=MagicMock(),
        plugin_manager=plugin_manager,
        background_task_manager=background_task_manager,
    )


def register_copy_plugin(plugin_manager):
    plugin = MagicMock()
    plugin.metadata = {"id": COPY_PLUGIN_ID}
    plugin_manager.get_plugin_by_id.side_effect = (
        lambda plugin_id: plugin if plugin_id == COPY_PLUGIN_ID else None
    )
    return plugin


def test_copy_task_with_correct_plugin_id_runs(queue, plugin_manager):
    plugin = register_copy_plugin(plugin_manager)
    task = Task(TaskType.COPY, ["/src/a"], "/dst", {"plugin_id": COPY_PLUGIN_ID})

    queue.add_task(task)

    plugin.execute_task.assert_called_once()
    assert task.status == TaskStatus.IN_PROGRESS


def test_copy_task_with_plugin_type_instead_of_id_still_runs(queue, plugin_manager):
    """Old dialogs passed the type; the queue must recover from it."""
    plugin = register_copy_plugin(plugin_manager)
    task = Task(
        TaskType.COPY,
        ["/src/a"],
        "/dst",
        {"plugin_id": "org.quickfile.standard_operations"},
    )

    queue.add_task(task)

    plugin.execute_task.assert_called_once_with(
        task_id=task.id,
        action_id=TaskType.COPY.value,
        options=task.options,
        source_paths=["/src/a"],
        destination_path="/dst",
    )
    assert task.status == TaskStatus.IN_PROGRESS


def test_copy_task_without_plugin_id_uses_task_type(queue, plugin_manager):
    plugin = register_copy_plugin(plugin_manager)
    task = Task(TaskType.COPY, ["/src/a"], "/dst", {})

    queue.add_task(task)

    plugin.execute_task.assert_called_once()
    assert task.status == TaskStatus.IN_PROGRESS


def test_extract_task_passes_the_plugin_contract_arguments(queue, plugin_manager):
    """Archive plugins take source_path/dest_dir, not only the generic keys."""
    plugin = MagicMock()
    plugin.metadata = {"id": "org.quickfile.zip_archiver"}
    plugin_manager.get_plugin_by_id.return_value = plugin
    task = Task(
        TaskType.EXTRACT_ARCHIVE,
        ["/tmp/archive.zip"],
        "/tmp/out",
        {"plugin_id": "org.quickfile.zip_archiver"},
    )

    queue.add_task(task)

    plugin.execute_task.assert_called_once_with(
        task_id=task.id,
        action_id=TaskType.EXTRACT_ARCHIVE.value,
        options=task.options,
        source_paths=["/tmp/archive.zip"],
        destination_path="/tmp/out",
        source_path="/tmp/archive.zip",
        dest_dir="/tmp/out",
    )


def test_task_fails_clearly_when_no_plugin_exists(queue, plugin_manager):
    task = Task(
        TaskType.COPY,
        ["/src/a"],
        "/dst",
        {"plugin_id": "org.quickfile.standard_operations"},
    )

    queue.add_task(task)

    assert task.status == TaskStatus.ERROR
    assert COPY_PLUGIN_ID in task.details
    assert task.id not in queue.active_tasks


def test_remote_operation_is_dispatched_to_the_remote_manager(queue):
    manager = MagicMock()
    queue.remote_operation_manager = manager
    task = Task(
        TaskType.REMOTE_OPERATION,
        ["ftp://Work/pub/old.txt"],
        "ftp://Work/pub/new.txt",
        {"action": "rename"},
    )

    queue.add_task(task)

    queue.background_task_manager.run_task.assert_called_once_with(
        task, target=manager.execute
    )
    assert task.status == TaskStatus.IN_PROGRESS


def test_remote_transfer_is_dispatched_to_the_remote_manager(queue):
    manager = MagicMock()
    queue.remote_transfer_manager = manager
    task = Task(
        TaskType.REMOTE_TRANSFER,
        ["ftp://Work/pub/old.txt"],
        "ftp://Work/pub/new.txt",
    )

    queue.add_task(task)

    queue.background_task_manager.run_task.assert_called_once_with(
        task, target=manager.transfer
    )
    assert task.status == TaskStatus.IN_PROGRESS


def test_remote_operation_fails_clearly_without_a_panel(queue):
    task = Task(
        TaskType.REMOTE_OPERATION,
        ["ftp://Work/pub/old.txt"],
        None,
        {"action": "delete"},
    )

    queue.add_task(task)

    assert task.status == TaskStatus.ERROR
    assert "not available" in task.details
    assert task.id not in queue.active_tasks


def test_remote_search_is_dispatched_to_the_remote_manager(queue):
    manager = MagicMock()
    queue.remote_operation_manager = manager
    task = Task(
        TaskType.SEARCH,
        ["ftp://Work/pub"],
        options={"file_name": "*.txt"},
    )

    queue.add_task(task)

    queue.background_task_manager.run_task.assert_called_once_with(
        task, target=manager.execute
    )
    assert task.options["action"] == "search"
    assert task.status == TaskStatus.IN_PROGRESS


def test_remote_search_fails_clearly_without_a_panel(queue):
    task = Task(
        TaskType.SEARCH,
        ["ftp://Work/pub"],
        options={"file_name": "*.txt"},
    )

    queue.add_task(task)

    assert task.status == TaskStatus.ERROR
    assert "not available" in task.details
    assert task.id not in queue.active_tasks


def test_task_data_events_are_relayed_by_the_queue(queue, qapp):
    events = []
    queue.task_data_event.connect(
        lambda task_id, name, payload: events.append(
            (task_id, name, payload)
        )
    )
    task = Task(
        TaskType.SEARCH,
        ["ftp://Work/pub"],
        options={"action": "search"},
    )
    manager = MagicMock()
    queue.remote_operation_manager = manager

    queue.add_task(task)
    task.emit_data_event("item_found", {"path": "ftp://Work/pub/a.txt"})
    qapp.processEvents()

    assert events == [
        (task.id, "item_found", {"path": "ftp://Work/pub/a.txt"})
    ]
