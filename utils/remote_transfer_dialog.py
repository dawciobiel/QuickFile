# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Copy dialog variant for transfers between a panel and a remote server.

It reuses the local copy dialog so overwrite, speed limit, progress, pause and
cancel behave the same way. The only differences are the task type and the
``direction`` option understood by ``RemoteTransferManager``.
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
        self.task_type = TaskType.REMOTE_TRANSFER
        self.action_name = f"remote_{direction}"
        self.plugin_id = None
        self.preserve_timestamp_checkbox.setChecked(False)
        self.preserve_timestamp_checkbox.setVisible(False)
        title = (
            translation_manager.translate("RemoteTransferDialog", "Download")
            if direction == "download"
            else translation_manager.translate("RemoteTransferDialog", "Upload")
        )
        self.setWindowTitle(title)

    def get_options(self):
        options = super().get_options()
        options["direction"] = self.direction
        # Remote providers do not expose a portable mtime yet.
        options["preserve_timestamp"] = False
        return options
