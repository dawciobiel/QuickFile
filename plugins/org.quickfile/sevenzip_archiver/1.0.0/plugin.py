# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

from app.plugin_system.api import PluginTask, TaskPlugin
from tasks import CreateSevenZipTask, ExtractSevenZipTask


class SevenZipArchiverPlugin(TaskPlugin):
    def get_name(self):
        return "7z Archiver"

    def get_description(self):
        return "Creates and extracts 7z archives."

    def get_supported_extensions(self):
        return ["7z"]

    def create_task(self, action_id: str, **kwargs) -> PluginTask:
        if action_id == "create_archive":
            return CreateSevenZipTask(
                kwargs["source_paths"],
                kwargs["destination_path"],
                kwargs["options"],
            )
        if action_id == "extract_archive":
            return ExtractSevenZipTask(
                kwargs["source_path"],
                kwargs["dest_dir"],
                kwargs["options"],
            )
        raise ValueError(f"Unknown action_id: {action_id}")
