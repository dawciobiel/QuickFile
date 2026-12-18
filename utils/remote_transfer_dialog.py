# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Copy dialog variant for transfers between a panel and a remote server.

It reuses the local copy dialog so overwrite, speed limit, progress, pause and
cancel behave the same way. The only differences are the task type and the
``direction`` option understood by ``RemoteTransferManager``. The same dialog
also serves a move: the manager copies first and removes the source only after
every file arrived.
"""

from app.enums import TaskType
from app.translation_manager import translation_manager
from utils.copy_dialog import CopyDialog


class RemoteTransferDialog(CopyDialog):
    def __init__(
        self,
        parent,
        source_paths,
        destination_path,
        task_queue_manager,
        background_task_manager,
        theme_manager,
        direction,
        move=False,
    ):
        super().__init__(
            parent,
            source_paths,
            destination_path,
            task_queue_manager,
            background_task_manager,
            theme_manager,
        )
        self.direction = direction
        self.move = move
        self.task_type = TaskType.REMOTE_TRANSFER
        if move:
            self.action_name = "remote_move"
        elif direction == "remote":
            self.action_name = "remote_copy"
        else:
            self.action_name = f"remote_{direction}"
        self.plugin_id = None
        self.setWindowTitle(self._title())

    def _title(self):
        if self.move:
            return translation_manager.translate("RemoteTransferDialog", "Move")
        if self.direction == "download":
            return translation_manager.translate("RemoteTransferDialog", "Download")
        if self.direction == "upload":
            return translation_manager.translate("RemoteTransferDialog", "Upload")
        return translation_manager.translate(
            "RemoteTransferDialog", "Remote Copy"
        )

    def get_options(self):
        options = super().get_options()
        options["direction"] = self.direction
        if self.move:
            options["move"] = True
        return options
