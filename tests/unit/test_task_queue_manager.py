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


class _SessionManager:
    def __init__(self, open_sessions=()):
        self.open_sessions = {
            (scheme, profile.casefold())
            for scheme, profile in open_sessions
        }
        self.listeners = []

    def add_session_listener(self, listener):
        self.listeners.append(listener)

    def has_session(self, scheme, profile):
        return (scheme, profile.casefold()) in self.open_sessions

    def notify(self, scheme, profile):
        self.open_sessions.add((scheme, profile.casefold()))
        for listener in list(self.listeners):
            listener(scheme, profile)


def _store_with_upload(tmp_path, **overrides):
    from app.plugin_system.api import RemoteUploadSession
    from app.remote.upload_state import RemoteUploadStateStore

    store = RemoteUploadStateStore(str(tmp_path / "uploads.json"))
    record = {
        "task_id": "restored-upload",
        "task_type": "remote_transfer",
        "source_paths": ["/tmp/report.txt"],
        "destination_path": "gdrive://Drive/",
        "options": {"direction": "upload", "overwrite": True},
    }
    record.update(overrides)
    store.save_task(record["task_id"] or "placeholder", record)
    store.set_upload(
        record["task_id"],
        "/report.txt",
        RemoteUploadSession(
            uri="https://upload.example/session/1",
            offset=4,
            metadata={"total": 10},
        ),
        source_path="/tmp/report.txt",
        remote_path="/report.txt.qfpart",
        size=10,
    )
    return store


def test_restore_remote_transfers_waits_for_required_session(
    queue, qapp, tmp_path
):
    store = _store_with_upload(tmp_path)
    sessions = _SessionManager()
    transfer = MagicMock()
    queue.remote_transfer_manager = MagicMock(
        transfer=transfer, _session_manager=sessions
    )
    added = []
    queue.task_added.connect(added.append)

    restored = queue.restore_remote_transfers(store)

    assert len(restored) == 1
    task = restored[0]
    assert task.id == "restored-upload"
    assert task.type == TaskType.REMOTE_TRANSFER
    assert task.source_paths == ["/tmp/report.txt"]
    assert task.destination_path == "gdrive://Drive/"
    assert task.options == {"direction": "upload", "overwrite": True}
    assert task.restored is True
    assert task.status == TaskStatus.PAUSED
    assert added == [task]
    assert queue.active_tasks[task.id] is task
    assert sessions.listeners == [queue._on_remote_session_opened]
    queue.background_task_manager.run_task.assert_not_called()

    sessions.notify("gdrive", "Drive")

    assert task.restored is False
    assert task.status == TaskStatus.IN_PROGRESS
    queue.background_task_manager.run_task.assert_called_once_with(
        task, target=transfer
    )


def test_restore_remote_transfers_resumes_immediately_for_an_open_session(
    queue, qapp, tmp_path
):
    store = _store_with_upload(tmp_path)
    sessions = _SessionManager([("gdrive", "Drive")])
    transfer = MagicMock()
    queue.remote_transfer_manager = MagicMock(
        transfer=transfer, _session_manager=sessions
    )

    restored = queue.restore_remote_transfers(store)

    assert len(restored) == 1
    assert restored[0].restored is False
    assert restored[0].status == TaskStatus.IN_PROGRESS
    queue.background_task_manager.run_task.assert_called_once_with(
        restored[0], target=transfer
    )


def test_restore_remote_transfers_skips_invalid_existing_and_foreign_records(
    queue, qapp, tmp_path
):
    from app.remote.upload_state import RemoteUploadStateStore

    store = RemoteUploadStateStore(str(tmp_path / "uploads.json"))
    store.save_task(
        "existing",
        {
            "source_paths": ["/tmp/a"],
            "destination_path": "gdrive://Drive/",
            "options": {"direction": "upload"},
        },
    )
    store.save_task(
        "download",
        {
            "source_paths": ["gdrive://Drive/a"],
            "destination_path": "/tmp",
            "options": {"direction": "download"},
        },
    )
    store.save_task(
        "no-sources",
        {
            "source_paths": [],
            "destination_path": "gdrive://Drive/",
            "options": {"direction": "upload"},
        },
    )
    store.save_task(
        "other-type",
        {
            "task_type": "copy",
            "source_paths": ["/tmp/a"],
            "destination_path": "/tmp",
            "options": {"direction": "upload"},
        },
    )
    queue.all_tasks.append(Task(TaskType.COPY, ["/tmp/a"], "/tmp", task_id="existing"))
    queue.remote_transfer_manager = MagicMock(
        transfer=MagicMock(), _session_manager=_SessionManager()
    )

    assert queue.restore_remote_transfers(store) == []
    queue.background_task_manager.run_task.assert_not_called()


def test_restore_remote_transfers_without_store_or_manager_is_inert(queue):
    assert queue.restore_remote_transfers() == []

    store = MagicMock()
    store.list_tasks.return_value = [
        {
            "task_id": "no-manager",
            "task_type": "remote_transfer",
            "source_paths": ["/tmp/a"],
            "destination_path": "gdrive://Drive/",
            "options": {"direction": "upload"},
        }
    ]
    assert queue.restore_remote_transfers(store) == []
    assert store.remove_task.called is False
    queue.background_task_manager.run_task.assert_not_called()


def test_resume_task_reports_missing_session_for_restored_upload(
    queue, qapp, tmp_path
):
    store = _store_with_upload(tmp_path)
    sessions = _SessionManager()
    transfer = MagicMock()
    queue.remote_transfer_manager = MagicMock(
        transfer=transfer, _session_manager=sessions
    )
    task = queue.restore_remote_transfers(store)[0]

    queue.resume_task(task.id)

    assert task.restored is True
    assert task.status == TaskStatus.PAUSED
    assert "gdrive://Drive".casefold() not in task.details.casefold()
    assert "Drive" in task.details
    assert "connection" in task.details.casefold()
    queue.background_task_manager.resume_task.assert_not_called()

    sessions.notify("gdrive", "Drive")
    assert task.restored is False
    assert task.status == TaskStatus.IN_PROGRESS
    queue.background_task_manager.run_task.assert_called_once_with(
        task, target=transfer
    )


def test_cancel_task_removes_restored_upload_and_its_persisted_state(
    queue, qapp, tmp_path
):
    store = _store_with_upload(tmp_path)
    sessions = _SessionManager()
    queue.remote_transfer_manager = MagicMock(
        transfer=MagicMock(), _session_manager=sessions
    )
    task = queue.restore_remote_transfers(store)[0]
    finished = []
    queue.task_finished.connect(finished.append)

    queue.cancel_task(task.id)

    assert task.status == TaskStatus.CANCELLED
    assert task.restored is False
    assert task.id not in queue.active_tasks
    assert finished == [task]
    assert store.get_task(task.id) is None
    queue.background_task_manager.cancel_task.assert_not_called()


def test_pause_task_on_restored_upload_is_a_noop(queue, qapp, tmp_path):
    store = _store_with_upload(tmp_path)
    sessions = _SessionManager()
    queue.remote_transfer_manager = MagicMock(
        transfer=MagicMock(), _session_manager=sessions
    )
    task = queue.restore_remote_transfers(store)[0]

    queue.pause_task(task.id)

    assert task.status == TaskStatus.PAUSED
    queue.background_task_manager.pause_task.assert_not_called()


def test_queue_cleanup_keeps_state_after_error_and_removes_after_success(
    queue, qapp, tmp_path
):
    store = _store_with_upload(tmp_path)
    sessions = _SessionManager([("gdrive", "Drive")])
    queue.remote_transfer_manager = MagicMock(
        transfer=MagicMock(), _session_manager=sessions
    )
    task = queue.restore_remote_transfers(store)[0]
    assert store.get_task(task.id) is not None

    task.set_status(TaskStatus.ERROR)
    queue._on_task_finished_cleanup(task.id)
    assert store.get_task(task.id) is not None

    queue.active_tasks[task.id] = task
    task.set_status(TaskStatus.FINISHED)
    queue._on_task_finished_cleanup(task.id)
    assert store.get_task(task.id) is None
