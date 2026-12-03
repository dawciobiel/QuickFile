# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import os
import shutil
import time
from app.plugin_system.api import PluginTask

class MoveTask(PluginTask):
    def __init__(self, source_paths, destination_path, options):
        self.source_paths = source_paths
        self.destination_path = destination_path
        self.options = options
        self.overwrite = bool(options.get("overwrite", False))
        self.total_size = 0
        self.processed_size = 0
        self.last_progress_update = 0
        self.last_pct = -1

    def run(self, ctx):
        # Calculate total size for progress reporting (needed for cross-device moves)
        for src in self.source_paths:
            if os.path.isfile(src):
                self.total_size += os.path.getsize(src)
            elif os.path.isdir(src):
                for root, _, files in os.walk(src):
                    for f in files:
                        self.total_size += os.path.getsize(os.path.join(root, f))

        for src in self.source_paths:
            ctx.check_cancelled()
            ctx.wait_if_paused()

            basename = os.path.basename(src)
            dest = os.path.join(self.destination_path, basename)

            if not self.overwrite and os.path.lexists(dest):
                self._skip_path(ctx, src)
                continue

            try:
                # Try atomic rename first (fastest, same filesystem)
                os.rename(src, dest)
                # The source path no longer exists; count the moved destination.
                self._update_progress_after_rename(ctx, dest)
            except OSError:
                # Fallback to copy + delete (cross-filesystem)
                if os.path.isdir(src):
                    self._move_tree_recursive(ctx, src, dest)
                else:
                    self._move_file_chunked(ctx, src, dest)

        self._report_progress(ctx, force=True)

    def _update_progress_after_rename(self, ctx, path):
        """Updates progress counter after a fast rename operation."""
        if os.path.isfile(path):
            self.processed_size += os.path.getsize(path)
        elif os.path.isdir(path):
            for root, _, files in os.walk(path):
                for f in files:
                    self.processed_size += os.path.getsize(os.path.join(root, f))
        
        self._report_progress(ctx)

    def _move_tree_recursive(self, ctx, src, dest):
        ctx.check_cancelled()
        
        os.makedirs(dest, exist_ok=True)
        shutil.copystat(src, dest)
        
        for entry in os.listdir(src):
            src_path = os.path.join(src, entry)
            dest_path = os.path.join(dest, entry)
            
            if os.path.isdir(src_path):
                self._move_tree_recursive(ctx, src_path, dest_path)
            else:
                self._move_file_chunked(ctx, src_path, dest_path)
        
        # Remove source directory after contents are moved
        os.rmdir(src)

    def _move_file_chunked(self, ctx, src, dest):
        ctx.check_cancelled()
        ctx.wait_if_paused()

        os.makedirs(os.path.dirname(dest), exist_ok=True)
        
        chunk_size = 64 * 1024
        with open(src, 'rb') as fsrc, open(dest, 'wb') as fdest:
            while True:
                ctx.check_cancelled()
                ctx.wait_if_paused()
                
                chunk = fsrc.read(chunk_size)
                if not chunk:
                    break
                
                fdest.write(chunk)
                self.processed_size += len(chunk)
                self._report_progress(ctx)
        
        shutil.copystat(src, dest)
        os.remove(src)

    def _skip_path(self, ctx, path):
        """Count a destination that already exists without moving anything."""
        try:
            if os.path.isfile(path):
                self.processed_size += os.path.getsize(path)
            elif os.path.isdir(path):
                for root, _, files in os.walk(path):
                    for name in files:
                        try:
                            self.processed_size += os.path.getsize(
                                os.path.join(root, name)
                            )
                        except OSError:
                            pass
        except OSError:
            pass
        self._report_progress(ctx)

    def _report_progress(self, ctx, force=False):
        if self.total_size <= 0:
            return

        pct = int(self.processed_size * 100 / self.total_size)
        if pct != self.last_pct and (
            force or time.time() - self.last_progress_update > 0.1
        ):
            ctx.progress(pct)
            self.last_pct = pct
            self.last_progress_update = time.time()
