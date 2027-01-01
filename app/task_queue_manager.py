# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import logging
import uuid

from PyQt6.QtCore import QObject, pyqtSignal, Qt

from app.enums import TaskStatus, TaskType
from app.plugin_ids import plugin_id_for_action
from app.remote.paths import is_remote_path, parse_remote_path


class Task(QObject):
    status_changed = pyqtSignal(TaskStatus)
    progress_changed = pyqtSignal(object)
    overall_progress_changed = pyqtSignal(int)
    details_changed = pyqtSignal(str)
    speed_changed = pyqtSignal(float)
    directory_changed = pyqtSignal(str)  # Restored signal
    finished = pyqtSignal()
    data_event_received = pyqtSignal(str, str, dict)

    def __init__(self, task_type: TaskType, source_paths, destination_path=None, options=None, task_id=None):
        super().__init__()
        self.id = str(task_id) if task_id else str(uuid.uuid4())
        self.type = task_type
        self.source_paths = source_paths
        self.destination_path = destination_path
        self.options = options or {}
        self.result = None
        self.context = None
        self.restored = False
        self._status = TaskStatus.PENDING
        self._progress = 0
        self._overall_progress = 0
        self._details = ""
        self._speed = 0.0

    @property
    def status(self):
        return self._status

    def set_status(self, status):
        if self._status != status:
            self._status = status
            if status == TaskStatus.FINISHED:
                self.set_progress(100)
            self.status_changed.emit(status)

    @property
    def progress(self):
        return self._progress

    def set_progress(self, progress):
        if isinstance(progress, tuple) and len(progress) == 3:
            self._progress = (progress[0], progress[1])
            self.set_speed(progress[2])
            self.progress_changed.emit(self._progress)
        else:
            self._progress = progress
            self.progress_changed.emit(progress)

    @property
    def overall_progress(self):
        return self._overall_progress

    def set_overall_progress(self, progress):
        self._overall_progress = progress
        self.overall_progress_changed.emit(progress)

    @property
    def details(self):
        return self._details

    def set_details(self, details):
        if self._details != details:
            self._details = details
            self.details_changed.emit(details)

    def emit_data_event(self, name, payload=None):
        self.data_event_received.emit(self.id, name, payload or {})

    @property
    def speed(self):
        return self._speed

    def set_speed(self, speed):
        self._speed = speed
        self.speed_changed.emit(speed)


class TaskQueueManager(QObject):
    task_added = pyqtSignal(Task)
    task_completed = pyqtSignal(Task)
    task_finished = pyqtSignal(Task)
    task_data_event = pyqtSignal(str, str, dict)
    queue_cleared = pyqtSignal()

    def __init__(self, file_manager, directory_synchronizer, plugin_manager, background_task_manager, upload_state_store=None):
        super().__init__()
        self.file_manager = file_manager
        self.directory_synchronizer = directory_synchronizer
        self.plugin_manager = plugin_manager
        self.background_task_manager = background_task_manager
        self.remote_transfer_manager = None
        self.remote_operation_manager = None
        self.upload_state_store = upload_state_store
        self._restored_session_manager = None
        self.active_tasks = {}
        self.all_tasks = []

        # Connect to signals from BackgroundTaskManager
        self.background_task_manager.task_progress_updated.connect(self._on_task_progress)
        self.background_task_manager.task_succeeded.connect(self._on_task_succeeded)
        self.background_task_manager.task_failed.connect(self._on_task_failed)
        self.background_task_manager.task_finished.connect(self._on_task_finished_cleanup)

    def add_task(self, task: Task):
        self.all_tasks.append(task)
        self.task_added.emit(task)
        self.active_tasks[task.id] = task
        self.process_task(task)

    def restore_remote_transfers(self, state_store=None):
        """Restores interrupted uploads from persistent state.

        Restored tasks are shown as paused and start automatically once every
        remote connection they need is open. No credential is read here and
        sessions are never opened interactively from the queue.
        """
        from app.translation_manager import translation_manager

        if state_store is not None:
            self.upload_state_store = state_store
        store = self.upload_state_store
        if store is None or self.remote_transfer_manager is None:
            return []
        self._install_restored_session_listener()
        known_ids = {task.id for task in self.all_tasks}
        restored = []
        for record in store.list_tasks():
            task_id = str(record.get("task_id") or "")
            if not task_id or task_id in known_ids:
                continue
            task_type = str(record.get("task_type") or "")
            if task_type and task_type != TaskType.REMOTE_TRANSFER.value:
                continue
            options = dict(record.get("options") or {})
            if options.get("direction") not in (None, "upload"):
                continue
            destination = str(record.get("destination_path") or "")
            sources = list(record.get("source_paths") or [])
            if not sources or not destination:
                continue
            task = Task(
                TaskType.REMOTE_TRANSFER,
                sources,
                destination,
                options,
                task_id=task_id,
            )
            task.restored = True
            task.set_status(TaskStatus.PAUSED)
            task.set_details(
                translation_manager.translate(
                    "TaskQueueManager", "Waiting to resume upload."
                )
            )
            self.all_tasks.append(task)
            self.active_tasks[task.id] = task
            known_ids.add(task.id)
            self.task_added.emit(task)
            restored.append(task)
            self._maybe_resume_restored_task(task)
        return restored

    def _upload_session_manager(self):
        manager = self.remote_transfer_manager
        if manager is None:
            return None
        return getattr(manager, "_session_manager", None)

    def _install_restored_session_listener(self):
        session_manager = self._upload_session_manager()
        if session_manager is None:
            return
        if session_manager is self._restored_session_manager:
            return
        add_listener = getattr(session_manager, "add_session_listener", None)
        if callable(add_listener):
            add_listener(self._on_remote_session_opened)
            self._restored_session_manager = session_manager

    @staticmethod
    def _required_sessions(task):
        parsed_paths = []
        if task.destination_path:
            parsed_paths.append(task.destination_path)
        for path in task.source_paths or []:
            if is_remote_path(path):
                parsed_paths.append(path)
        required = set()
        for path in parsed_paths:
            parsed = parse_remote_path(path)
            if parsed is not None:
                required.add((parsed.scheme, parsed.profile))
        return required

    def _all_required_sessions_open(self, task):
        session_manager = self._upload_session_manager()
        if session_manager is None:
            return True
        checker = getattr(session_manager, "has_session", None)
        if not callable(checker):
            return True
        for scheme, profile in self._required_sessions(task):
            if not checker(scheme, profile):
                return False
        return True

    def _missing_session_profile(self, task):
        session_manager = self._upload_session_manager()
        checker = getattr(session_manager, "has_session", None)
        for scheme, profile in self._required_sessions(task):
            if callable(checker) and checker(scheme, profile):
                continue
            return profile
        return ""

    def _maybe_resume_restored_task(self, task):
        if not getattr(task, "restored", False):
            return False
        if task.status != TaskStatus.PAUSED:
            return False
        if not self._all_required_sessions_open(task):
            return False
        task.restored = False
        self.process_task(task)
        return True

    def _on_remote_session_opened(self, scheme, profile_name):
        for task in list(self.all_tasks):
            if getattr(task, "restored", False):
                self._maybe_resume_restored_task(task)

    def _on_task_data_event(self, task_id, event_name, payload):
        """Relays provider events from a worker to the main thread."""
        self.task_data_event.emit(task_id, event_name, payload)

    def _run_remote_operation(self, task):
        if hasattr(task, "data_event_received"):
            task.data_event_received.connect(
                self._on_task_data_event, Qt.ConnectionType.QueuedConnection
            )
        self.background_task_manager.run_task(
            task, target=self.remote_operation_manager.execute
        )

    def _fail_remote_operation_unavailable(self, task):
        from app.translation_manager import translation_manager

        task.set_status(TaskStatus.ERROR)
        task.set_details(
            translation_manager.translate(
                "TaskQueueManager",
                "Remote operations are not available in this window.",
            )
        )
        self._on_task_finished_cleanup(task.id)

    def process_task(self, task: Task):
        task.set_status(TaskStatus.IN_PROGRESS)

        # Local import: translation_manager -> settings_manager ->
        # task_queue_manager would close an import cycle.
        from app.translation_manager import translation_manager

        if task.type == TaskType.SYNC:
            self.background_task_manager.run_task(
                task,
                target=self.directory_synchronizer.synchronize,
                dir1=task.source_paths[0],
                dir2=task.destination_path,
                options=task.options
            )
            return

        if (
            task.type == TaskType.SEARCH
            and task.source_paths
            and is_remote_path(task.source_paths[0])
        ):
            task.options.setdefault("action", "search")
            if self.remote_operation_manager is None:
                self._fail_remote_operation_unavailable(task)
                return
            self._run_remote_operation(task)
            return

        if task.type == TaskType.REMOTE_TRANSFER:
            if self.remote_transfer_manager is None:
                task.set_status(TaskStatus.ERROR)
                task.set_details(
                    translation_manager.translate(
                        "TaskQueueManager",
                        "Remote transfers are not available in this window.",
                    )
                )
                self._on_task_finished_cleanup(task.id)
                return
            self.background_task_manager.run_task(
                task,
                target=self.remote_transfer_manager.transfer,
            )
            return

        if task.type == TaskType.REMOTE_OPERATION:
            if self.remote_operation_manager is None:
                self._fail_remote_operation_unavailable(task)
                return
            self._run_remote_operation(task)
            return

        plugin_id = task.options.get("plugin_id")
        plugin = self.plugin_manager.get_plugin_by_id(plugin_id) if plugin_id else None

        # A plugin id is not the same as a plugin type. Older dialogs put the
        # type ("org.quickfile.standard_operations") into the options, which
        # never matches a loaded plugin. Fall back to the bundled plugin that
        # implements this action instead of failing the task.
        if plugin is None:
            fallback_id = plugin_id_for_action(task.type.value)
            if fallback_id and fallback_id != plugin_id:
                if plugin_id:
                    logging.warning(
                        "Task %s references unknown plugin '%s'; using '%s' for action '%s'.",
                        task.id,
                        plugin_id,
                        fallback_id,
                        task.type.value,
                    )
                plugin_id = fallback_id
                plugin = self.plugin_manager.get_plugin_by_id(plugin_id)

        if plugin is None:
            task.set_status(TaskStatus.ERROR)
            if plugin_id:
                task.set_details(
                    translation_manager.translate(
                        "TaskQueueManager", "Plugin '{plugin}' not found."
                    ).format(plugin=plugin_id)
                )
                logging.error(
                    "Task %s failed: plugin '%s' not found.", task.id, plugin_id
                )
            else:
                task_name = translation_manager.translate(
                    "TaskType", task.type.name.replace("_", " ").title()
                )
                task.set_details(
                    translation_manager.translate(
                        "TaskQueueManager",
                        "Task type '{task}' requires a 'plugin_id' in options.",
                    ).format(task=task_name)
                )
                logging.error("Task %s failed: missing plugin_id.", task.id)
            self._on_task_finished_cleanup(task.id)
            return

        # Connect signals if this is the first time we see this wrapper
        if plugin not in self.background_task_manager.plugin_wrappers:
            plugin.progress_updated.connect(self.background_task_manager._on_plugin_progress, Qt.ConnectionType.QueuedConnection)
            plugin.method_finished.connect(self.background_task_manager._on_plugin_success, Qt.ConnectionType.QueuedConnection)
            plugin.method_failed.connect(self.background_task_manager._on_plugin_failure, Qt.ConnectionType.QueuedConnection)
            self.background_task_manager.plugin_wrappers[plugin] = True
            logging.debug(f"Connected signals for plugin wrapper: {plugin.metadata['id']}")

        # Register the task with BackgroundTaskManager to track its context
        self.background_task_manager.register_plugin_task(task, plugin)

        # Prepare serializable kwargs for the plugin
        plugin_kwargs = {"options": task.options}
        if task.source_paths:
            plugin_kwargs["source_paths"] = task.source_paths
        if task.destination_path:
            plugin_kwargs["destination_path"] = task.destination_path
        
        # Specific keys for certain tasks
        if task.type == TaskType.DELETE:
            plugin_kwargs["item_paths"] = task.source_paths
        elif task.type == TaskType.SEARCH:
            plugin_kwargs["start_path"] = task.source_paths[0]
        elif task.type == TaskType.CHECKSUM:
            plugin_kwargs["file_path"] = task.source_paths[0]
            plugin_kwargs["algorithms"] = task.options.get("algorithms", [])
        elif task.type == TaskType.EXTRACT_ARCHIVE:
            # Archive plugins use the singular contract while the queue works
            # with lists; keep both so external plugins can use either.
            plugin_kwargs["source_path"] = task.source_paths[0]
            plugin_kwargs["dest_dir"] = task.destination_path

        # Execute task using the new architecture
        plugin.execute_task(
            task_id=task.id,
            action_id=task.type.value,
            **plugin_kwargs
        )

    def _on_task_progress(self, task_id, percentage):
        if task_id in self.active_tasks:
            task = self.active_tasks[task_id]
            task.set_progress(percentage)

    def _on_task_succeeded(self, task_id, result):
        if task_id in self.active_tasks:
            task = self.active_tasks[task_id]
            task.result = result
            task.set_status(TaskStatus.FINISHED)
            self.task_completed.emit(task)
            if task.destination_path:
                task.directory_changed.emit(task.destination_path)

    def _on_task_failed(self, task_id, error_message):
        if task_id in self.active_tasks:
            task = self.active_tasks[task_id]
            if task.context and task.context.is_cancelled:
                task.set_status(TaskStatus.CANCELLED)
                # Local import: translation_manager -> settings_manager ->
                # task_queue_manager would close an import cycle.
                from app.translation_manager import translation_manager

                task.set_details(
                    translation_manager.translate(
                        "FileManager", "Operation cancelled by user."
                    )
                )
            else:
                task.set_status(TaskStatus.ERROR)
                task.set_details(error_message)

    def _on_task_finished_cleanup(self, task_id):
        if task_id in self.active_tasks:
            task = self.active_tasks[task_id]
            if (
                task.type == TaskType.REMOTE_TRANSFER
                and self.upload_state_store is not None
                and task.status in (TaskStatus.FINISHED, TaskStatus.CANCELLED)
            ):
                self.upload_state_store.remove_task(task.id)
            task.finished.emit()
            self.task_finished.emit(task)
            del self.active_tasks[task_id]

    def cancel_task(self, task_id):
        if task_id in self.active_tasks:
            task = self.active_tasks[task_id]
            if getattr(task, "restored", False):
                from app.translation_manager import translation_manager

                task.restored = False
                task.set_status(TaskStatus.CANCELLED)
                task.set_details(
                    translation_manager.translate(
                        "FileManager", "Operation cancelled by user."
                    )
                )
                self._on_task_finished_cleanup(task_id)
                return
            self.background_task_manager.cancel_task(task_id)

    def pause_task(self, task_id):
        if task_id in self.active_tasks:
            task = self.active_tasks[task_id]
            if getattr(task, "restored", False):
                return
            self.background_task_manager.pause_task(task_id)
            task.set_status(TaskStatus.PAUSED)

    def resume_task(self, task_id):
        from app.translation_manager import translation_manager

        if task_id in self.active_tasks:
            task = self.active_tasks[task_id]
            if getattr(task, "restored", False):
                if self._maybe_resume_restored_task(task):
                    return
                profile = self._missing_session_profile(task)
                task.set_details(
                    translation_manager.translate(
                        "TaskQueueManager",
                        "Open the remote connection '{profile}' to resume the upload.",
                    ).format(profile=profile)
                )
                return
            self.background_task_manager.resume_task(task_id)
            task.set_status(TaskStatus.IN_PROGRESS)

    def clear_completed_tasks(self):
        self.all_tasks = [task for task in self.all_tasks if task.status != TaskStatus.FINISHED]
        self.queue_cleared.emit()

    def clear_error_tasks(self):
        self.all_tasks = [task for task in self.all_tasks if task.status != TaskStatus.ERROR]
        self.queue_cleared.emit()

    def clear_all_tasks(self):
        self.all_tasks = [task for task in self.all_tasks if task.status not in [TaskStatus.FINISHED, TaskStatus.ERROR, TaskStatus.CANCELLED]]
        self.queue_cleared.emit()
