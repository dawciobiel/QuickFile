# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import os

import py7zr

from app.plugin_system.api import PluginTask
from utils.win_paths import display_path, extended_path


COMPRESSION_METHODS = {
    "lzma2": py7zr.FILTER_LZMA2,
    "copy": py7zr.FILTER_COPY,
}


class CreateSevenZipTask(PluginTask):
    def __init__(self, source_paths, destination_path, options):
        self.source_paths = source_paths
        self.destination_path = destination_path
        self.options = options
        self.total_files = 0
        self.processed_files = 0
        self.last_pct = -1

    def run(self, ctx):
        filters = self._filters()

        # Count files first so progress reflects the whole selection.
        for src_path in self.source_paths:
            ctx.check_cancelled()
            native_src = extended_path(src_path)
            if os.path.isdir(native_src):
                for _root, _dirs, files in os.walk(native_src):
                    self.total_files += len(files)
            else:
                self.total_files += 1

        ctx.check_cancelled()
        with py7zr.SevenZipFile(
            extended_path(self.destination_path), "w", filters=filters
        ) as archive:
            for src_path in self.source_paths:
                ctx.check_cancelled()
                native_src = extended_path(src_path)

                if os.path.isdir(native_src):
                    base_dir = os.path.dirname(native_src)
                    for root, _dirs, files in os.walk(native_src):
                        for name in files:
                            ctx.check_cancelled()
                            ctx.wait_if_paused()

                            file_path = os.path.join(root, name)
                            arcname = self._arcname(
                                os.path.relpath(file_path, base_dir)
                            )
                            archive.write(file_path, arcname)
                            self._update_progress(ctx)
                else:
                    ctx.check_cancelled()
                    ctx.wait_if_paused()

                    archive.write(native_src, os.path.basename(native_src))
                    self._update_progress(ctx)

        return {"archive_path": self.destination_path}

    def _filters(self):
        method = self.options.get("compression", "lzma2")
        if not isinstance(method, str) or method.lower() not in COMPRESSION_METHODS:
            raise ValueError(
                f"Unknown 7z compression method: {method!r}; "
                f"expected one of {sorted(COMPRESSION_METHODS)}"
            )

        method = method.lower()
        if method == "copy":
            return [{"id": COMPRESSION_METHODS[method]}]

        level = int(self.options.get("compresslevel", 5))
        if not 0 <= level <= 9:
            raise ValueError(
                f"7z compression level must be between 0 and 9, got {level}"
            )
        return [{"id": COMPRESSION_METHODS[method], "preset": level}]

    @staticmethod
    def _arcname(relative_path):
        """Store archive names with forward slashes on every platform."""
        return display_path(relative_path).replace("\\", "/")

    def _update_progress(self, ctx):
        self.processed_files += 1
        if self.total_files > 0:
            pct = int(self.processed_files * 100 / self.total_files)
            if pct != self.last_pct:
                ctx.progress(pct)
                self.last_pct = pct


class ExtractSevenZipTask(PluginTask):
    def __init__(self, source_path, dest_dir, options):
        self.source_path = source_path
        self.dest_dir = dest_dir
        self.options = options
        self.total_files = 0
        self.processed_files = 0
        self.last_pct = -1

    def run(self, ctx):
        os.makedirs(extended_path(self.dest_dir), exist_ok=True)

        with py7zr.SevenZipFile(extended_path(self.source_path)) as archive:
            members = archive.list()
            self.total_files = len(members)

            for member in members:
                ctx.check_cancelled()
                ctx.wait_if_paused()

                target = self._safe_target(member.filename)
                if member.is_directory:
                    os.makedirs(target, exist_ok=True)
                else:
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    # py7zr keeps decoder state between extract() calls; reset
                    # before extracting a single target so solid archives do
                    # not fail the CRC check on the second member.
                    archive.reset()
                    archive.extract(
                        path=extended_path(self.dest_dir),
                        targets=[member.filename],
                    )

                self._update_progress(ctx)

        return {"extract_path": self.dest_dir}

    def _safe_target(self, member_name):
        """Resolve an archive member inside ``dest_dir``.

        7z entry names come from an untrusted file. Without this check a name
        like ``../evil`` or an absolute path would write outside the directory
        the user selected (the "zip slip" bug).
        """
        root = display_path(os.path.realpath(extended_path(self.dest_dir)))
        relative = member_name.replace("\\", "/")
        target = display_path(
            os.path.realpath(extended_path(os.path.join(root, relative)))
        )

        root_comparison = os.path.normcase(root)
        target_comparison = os.path.normcase(target)
        try:
            inside = (
                os.path.commonpath([root_comparison, target_comparison])
                == root_comparison
            )
        except ValueError:
            inside = False

        if not inside:
            raise ValueError(
                f"Archive member {member_name!r} escapes the destination directory"
            )
        return extended_path(target)

    def _update_progress(self, ctx):
        self.processed_files += 1
        if self.total_files > 0:
            pct = int(self.processed_files * 100 / self.total_files)
            if pct != self.last_pct:
                ctx.progress(pct)
                self.last_pct = pct
