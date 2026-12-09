# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import os
import fnmatch
from app.plugin_system.api import PluginTask
from utils.win_paths import display_path, extended_path


def _comparison_key(path):
    """Normalise a path so Windows compares it case-insensitively."""
    return os.path.normcase(os.path.abspath(display_path(path)))


class SearchTask(PluginTask):
    def __init__(self, start_path, options):
        self.start_path = start_path
        self.options = options
        self.file_name_pattern = options.get("file_name", "*")
        self.case_sensitive = options.get("case_sensitive", False)
        self.include_hidden = options.get("include_hidden", True)
        self.exclude_paths = options.get("exclude_paths", [])

    def run(self, ctx):
        ctx.event("log", {"message": "Search task started."})
        
        if not self.case_sensitive:
            self.file_name_pattern = self.file_name_pattern.lower()

        native_start = extended_path(self.start_path)
        excluded = {_comparison_key(path) for path in self.exclude_paths}

        for root, dirs, files in os.walk(native_start, topdown=True):
            if ctx.is_cancelled():
                ctx.event("log", {"message": "Search cancelled during directory walk."})
            ctx.check_cancelled()
            ctx.wait_if_paused()

            # Filter directories
            if not self.include_hidden:
                dirs[:] = [d for d in dirs if not d.startswith('.')]
            
            # Filter out excluded paths
            dirs[:] = [
                d
                for d in dirs
                if _comparison_key(os.path.join(root, d)) not in excluded
            ]

            # Process files
            for file in files:
                if ctx.is_cancelled():
                    ctx.event("log", {"message": "Search cancelled during file walk."})
                ctx.check_cancelled()
                
                file_to_match = file if self.case_sensitive else file.lower()
                
                if fnmatch.fnmatch(file_to_match, self.file_name_pattern):
                    full_path = os.path.join(root, file)
                    ctx.event("item_found", {"path": display_path(full_path)})
        
        ctx.event("log", {"message": "Search task finished."})
        return "Search complete" # Jawny return
