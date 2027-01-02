# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Local and remote folder synchronization.

``DirectorySynchronizer`` is the task-facing wrapper. The shared engine in
:mod:`app.remote.sync` owns scanning, filters, conflict resolution, deletion
detection and remote provider calls; this class keeps the public
``synchronize`` contract expected by :class:`TaskQueueManager`.
"""

import logging

from app.remote.sync import SyncEngine
from app.remote.sync_state import SyncStateStore
from app.translation_manager import translation_manager


class DirectorySynchronizerError(Exception):
    """Custom exception for DirectorySynchronizer errors."""
    pass


class DirectorySynchronizer:
    def __init__(self, session_manager=None, state_store=None):
        self.session_manager = session_manager
        self.state_store = (
            state_store if state_store is not None else SyncStateStore()
        )
        self.total_items = 0
        self.processed_items = 0

    def set_session_manager(self, session_manager):
        """Installs the session manager used for remote synchronization."""
        self.session_manager = session_manager

    def synchronize(
        self,
        dir1,
        dir2,
        options,
        progress_callback=None,
        task_context=None,
        task=None,
    ):
        try:
            self.processed_items = 0
            engine = SyncEngine(
                session_manager=self.session_manager,
                state_store=self.state_store,
            )
            result = engine.synchronize(
                dir1,
                dir2,
                options,
                progress_callback=progress_callback,
                task_context=task_context,
                task=task,
            )
            self.total_items = (
                result.get("copied", 0)
                + result.get("deleted", 0)
                + result.get("created_directories", 0)
                + result.get("deleted_directories", 0)
            )
            self.processed_items = self.total_items
            return "Synchronization completed successfully."
        except Exception as e:
            logging.exception(
                "Error during synchronization between %s and %s: %s",
                dir1,
                dir2,
                e,
            )
            raise DirectorySynchronizerError(
                translation_manager.translate(
                    "DirectorySynchronizer",
                    "Error during synchronization: {error}",
                ).format(error=e)
            ) from e
