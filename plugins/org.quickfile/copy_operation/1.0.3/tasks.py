# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import os
import shutil
import time
from app.plugin_system.api import PluginTask


def _speed_limit(value):
    """Return a usable bytes-per-second limit; anything invalid means no limit."""
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


class CopyTask(PluginTask):
    def __init__(self, source_paths, destination_path, options):
        self.source_paths = source_paths
        self.destination_path = destination_path
        self.options = options
        self.speed_limit = _speed_limit(
            options.get("speed_limit_bytes_per_second", 0)
        )
        self.overwrite = bool(options.get("overwrite", False))
        self.preserve_timestamp = bool(options.get("preserve_timestamp", True))

    def run(self, ctx):
        self.total_size = 0
        self.copied_size = 0
        self.processed_size = 0
        self.last_progress_update = 0
        self.last_pct = -1
        
        # Calculate total size
        for src in self.source_paths:
            if os.path.isfile(src):
                self.total_size += os.path.getsize(src)
            elif os.path.isdir(src):
                for root, _, files in os.walk(src):
                    for f in files:
                        self.total_size += os.path.getsize(os.path.join(root, f))

        # The limit measures actual copying, not the time spent scanning.
        self._throttle_start = time.monotonic()

        for src in self.source_paths:
            ctx.check_cancelled()
            
            basename = os.path.basename(src)
            dest = os.path.join(self.destination_path, basename)
            
            if os.path.isdir(src):
                self._copy_tree_recursive(ctx, src, dest)
            elif not self.overwrite and os.path.lexists(dest):
                self._skip_file(ctx, src)
            else:
                self._copy_file_chunked(ctx, src, dest)

        self._report_progress(ctx, force=True)

    def _copy_tree_recursive(self, ctx, src, dest):
        ctx.check_cancelled()
        
        os.makedirs(dest, exist_ok=True)
        if self.preserve_timestamp:
            shutil.copystat(src, dest)
        
        for entry in os.listdir(src):
            src_path = os.path.join(src, entry)
            dest_path = os.path.join(dest, entry)
            
            if os.path.isdir(src_path):
                self._copy_tree_recursive(ctx, src_path, dest_path)
            elif not self.overwrite and os.path.lexists(dest_path):
                self._skip_file(ctx, src_path)
            else:
                self._copy_file_chunked(ctx, src_path, dest_path)

    def _copy_file_chunked(self, ctx, src, dest):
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
                self.copied_size += len(chunk)
                self.processed_size += len(chunk)
                self._throttle(ctx)
                self._report_progress(ctx)
        
        if self.preserve_timestamp:
            shutil.copystat(src, dest)

    def _skip_file(self, ctx, src):
        """Count a file that is already in the destination as processed."""
        try:
            self.processed_size += os.path.getsize(src)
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

    def _throttle(self, ctx):
        """Sleep so the average rate stays at or below ``speed_limit``.

        The sleep is split into 50 ms slices: a very low limit means a single
        chunk may need a long pause, and cancellation and pause must still be
        honoured while it lasts.
        """
        if self.speed_limit <= 0:
            return

        while True:
            target = self._throttle_start + self.copied_size / self.speed_limit
            remaining = target - time.monotonic()
            if remaining <= 0:
                return
            ctx.check_cancelled()
            ctx.wait_if_paused()
            time.sleep(min(remaining, 0.05))
