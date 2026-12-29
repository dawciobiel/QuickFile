# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Streaming comparison of remote and local files and directories.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import hashlib
import os
import posixpath

from app.plugin_system.api import RemoteOperationCancelled
from app.remote.checksum_operations import _ChecksumSink
from app.remote.operation_support import RemoteOperationError
from app.remote.paths import (
    RemotePathError,
    build_remote_path,
    is_remote_path,
    normalize_remote_path,
)
from app.translation_manager import translation_manager


class _CompareNode:
    """One side of a file or directory comparison.

    Remote nodes keep the POSIX path passed to the provider; local nodes keep
    the host path. The two are never mixed, so a remote URL never reaches
    ``os.path`` or ``open``.
    """

    def __init__(
        self,
        *,
        is_remote,
        path,
        url,
        kind,
        size=None,
        provider=None,
        scheme=None,
        profile=None,
    ):
        self.is_remote = is_remote
        self.path = path
        self.url = url
        self.kind = kind
        self.size = size
        self.provider = provider
        self.scheme = scheme
        self.profile = profile

    @property
    def identity(self):
        if self.is_remote:
            return (
                "remote",
                self.scheme,
                (self.profile or "").casefold(),
                self.path,
            )
        return ("local", os.path.normpath(self.path))

    @property
    def name(self):
        if self.is_remote:
            return posixpath.basename(self.path.rstrip("/")) or self.path
        return os.path.basename(self.path.rstrip("/\\")) or self.path


class CompareOperationsMixin:
    """Implements the ``compare`` remote operation."""

    @staticmethod
    def _local_compare_kind(path):
        if os.path.islink(path):
            return "other"
        if os.path.isdir(path):
            return "dir"
        if os.path.isfile(path):
            return "file"
        if os.path.exists(path):
            return "other"
        return None

    @staticmethod
    def _remote_compare_kind(entry):
        if getattr(entry, "is_symlink", False):
            # Never follow a link while walking a remote tree.
            return "other"
        if entry.is_dir:
            return "dir"
        return "file"

    @staticmethod
    def _entry_size(entry):
        try:
            return max(0, int(entry.size or 0))
        except (AttributeError, TypeError, ValueError):
            return 0

    def _compare_source_paths(self, task):
        sources = [
            path
            for path in (task.source_paths or [])
            if isinstance(path, str) and path
        ]
        if len(sources) == 2:
            return sources[0], sources[1]
        destination = getattr(task, "destination_path", None)
        if len(sources) == 1 and isinstance(destination, str) and destination:
            return sources[0], destination
        paths = task.options.get("paths")
        if isinstance(paths, (list, tuple)) and len(paths) == 2:
            if all(isinstance(path, str) and path for path in paths):
                return paths[0], paths[1]
        raise RemoteOperationError(
            translation_manager.translate(
                "RemoteOperation",
                "Two paths are required for comparison.",
            )
        )

    def _describe_compare_path(self, path, task_context):
        self._checkpoint(task_context)
        if is_remote_path(path):
            try:
                parsed = self._parsed(path)
            except RemotePathError as error:
                raise RemoteOperationError(str(error)) from error
            provider = self._provider_for(parsed)
            self._checkpoint(task_context)
            if parsed.path == "/":
                kind = "dir"
                size = None
            else:
                parent, name = posixpath.split(parsed.path)
                entry = self._entry(provider, parent or "/", name)
                if entry is None:
                    raise self._missing_error(str(parsed))
                kind = self._remote_compare_kind(entry)
                size = (
                    self._entry_size(entry) if kind == "file" else None
                )
            return _CompareNode(
                is_remote=True,
                path=parsed.path,
                url=str(parsed),
                kind=kind,
                size=size,
                provider=provider,
                scheme=parsed.scheme,
                profile=parsed.profile,
            )

        kind = self._local_compare_kind(path)
        if kind is None:
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation",
                    "Local entry not found: {path}",
                ).format(path=path)
            )
        size = None
        if kind == "file":
            try:
                size = max(0, int(os.path.getsize(path)))
            except OSError:
                size = None
        return _CompareNode(
            is_remote=False,
            path=path,
            url=path,
            kind=kind,
            size=size,
        )

    @staticmethod
    def _empty_compare_report():
        return {
            "left_only": [],
            "right_only": [],
            "diff_files": [],
            "same_files": [],
            "common_dirs": [],
            "common_files": [],
            "common_funny": [],
            "subdirs": {},
        }

    def _compare_file_digest(self, node, on_chunk, task_context):
        self._checkpoint(task_context)
        if node.is_remote:
            sink = _ChecksumSink(["sha256"])
            try:
                node.provider.download_stream(
                    node.path,
                    sink,
                    progress=on_chunk,
                    checkpoint=lambda: self._checkpoint(task_context),
                )
            except RemoteOperationCancelled:
                # An interrupted stream can leave the control connection busy;
                # drop the session so the next operation starts cleanly.
                self._close_targets()
                raise
            return sink.hexdigests()["sha256"]

        hasher = hashlib.sha256()
        try:
            with open(node.path, "rb") as handle:
                while True:
                    self._checkpoint(task_context)
                    chunk = handle.read(64 * 1024)
                    if not chunk:
                        break
                    hasher.update(chunk)
                    if on_chunk is not None:
                        on_chunk(len(chunk))
        except OSError as error:
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation",
                    "Could not read local file '{path}': {error}",
                ).format(path=node.path, error=error)
            ) from error
        return hasher.hexdigest()

    def _compare_file_nodes(
        self, left, right, task_context, progress_callback
    ):
        total_size = (left.size or 0) + (right.size or 0)
        processed = 0
        last_percent = -1

        def on_chunk(count):
            nonlocal processed, last_percent
            if progress_callback is None or total_size <= 0:
                return
            processed += max(0, int(count or 0))
            percent = min(99, int(processed * 100 / total_size))
            if percent != last_percent:
                last_percent = percent
                progress_callback(percent)

        callback = on_chunk if progress_callback is not None else None
        left_digest = self._compare_file_digest(left, callback, task_context)
        self._checkpoint(task_context)
        right_digest = self._compare_file_digest(
            right, callback, task_context
        )
        self._checkpoint(task_context)
        return left_digest == right_digest

    def _list_compare_directory(self, node, task_context):
        entries = {}
        if node.is_remote:
            self._checkpoint(task_context)
            for entry in node.provider.listdir(node.path):
                self._checkpoint(task_context)
                name = getattr(entry, "name", None)
                if (
                    not isinstance(name, str)
                    or not name
                    or name in (".", "..")
                    or "/" in name
                    or "\\" in name
                ):
                    continue
                child_path = normalize_remote_path(
                    posixpath.join(node.path, name)
                )
                kind = self._remote_compare_kind(entry)
                entries[name] = _CompareNode(
                    is_remote=True,
                    path=child_path,
                    url=build_remote_path(
                        node.scheme, node.profile, child_path
                    ),
                    kind=kind,
                    size=(
                        self._entry_size(entry)
                        if kind == "file"
                        else None
                    ),
                    provider=node.provider,
                    scheme=node.scheme,
                    profile=node.profile,
                )
            return entries

        try:
            with os.scandir(node.path) as iterator:
                for child in iterator:
                    self._checkpoint(task_context)
                    name = child.name
                    if (
                        not isinstance(name, str)
                        or not name
                        or name in (".", "..")
                    ):
                        continue
                    child_path = os.path.join(node.path, name)
                    kind = "other"
                    size = None
                    try:
                        if child.is_symlink():
                            kind = "other"
                        elif child.is_dir(follow_symlinks=False):
                            kind = "dir"
                        elif child.is_file(follow_symlinks=False):
                            kind = "file"
                        if kind == "file":
                            size = max(
                                0,
                                int(
                                    child.stat(
                                        follow_symlinks=False
                                    ).st_size
                                ),
                            )
                    except OSError:
                        kind = "other"
                    entries[name] = _CompareNode(
                        is_remote=False,
                        path=child_path,
                        url=child_path,
                        kind=kind,
                        size=size,
                    )
        except OSError as error:
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation",
                    "Could not read local directory '{path}': {error}",
                ).format(path=node.path, error=error)
            ) from error
        return entries

    def _compare_directory_nodes(self, task, left, right, task_context):
        report = self._empty_compare_report()
        visited = set()
        stack = [(left, right, report)]
        while stack:
            self._checkpoint(task_context)
            left_node, right_node, current = stack.pop()
            pair = (left_node.identity, right_node.identity)
            if pair in visited:
                continue
            visited.add(pair)
            task.set_details(f"{left_node.name} <-> {right_node.name}")

            left_entries = self._list_compare_directory(
                left_node, task_context
            )
            right_entries = self._list_compare_directory(
                right_node, task_context
            )
            left_names = set(left_entries)
            right_names = set(right_entries)
            current["left_only"] = sorted(left_names - right_names)
            current["right_only"] = sorted(right_names - left_names)

            common_files = []
            same_files = []
            diff_files = []
            common_dirs = []
            common_funny = []
            for name in sorted(left_names & right_names):
                self._checkpoint(task_context)
                left_entry = left_entries[name]
                right_entry = right_entries[name]
                if (
                    left_entry.kind == "dir"
                    and right_entry.kind == "dir"
                ):
                    common_dirs.append(name)
                    child_pair = (
                        left_entry.identity,
                        right_entry.identity,
                    )
                    if child_pair in visited:
                        continue
                    child_report = self._empty_compare_report()
                    current["subdirs"][name] = child_report
                    stack.append((left_entry, right_entry, child_report))
                elif (
                    left_entry.kind == "file"
                    and right_entry.kind == "file"
                ):
                    common_files.append(name)
                    if self._compare_file_nodes(
                        left_entry, right_entry, task_context, None
                    ):
                        same_files.append(name)
                    else:
                        diff_files.append(name)
                else:
                    common_funny.append(name)

            current["common_dirs"] = common_dirs
            current["common_files"] = common_files
            current["same_files"] = same_files
            current["diff_files"] = diff_files
            current["common_funny"] = common_funny
        return report

    def _compare(self, task, progress_callback, task_context):
        self._checkpoint(task_context)
        left_url, right_url = self._compare_source_paths(task)
        left = self._describe_compare_path(left_url, task_context)
        right = self._describe_compare_path(right_url, task_context)

        if left.kind != right.kind:
            if {left.kind, right.kind} == {"file", "dir"}:
                raise RemoteOperationError(
                    translation_manager.translate(
                        "RemoteOperation",
                        "Cannot compare a file with a directory.",
                    )
                )
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation",
                    "Cannot compare these items.",
                )
            )
        if left.kind not in ("file", "dir"):
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation",
                    "Cannot compare these items.",
                )
            )

        if left.kind == "file":
            task.set_details(f"{left.name} <-> {right.name}")
            identical = self._compare_file_nodes(
                left, right, task_context, progress_callback
            )
            if progress_callback is not None:
                progress_callback(100)
            return {
                "action": "compare",
                "kind": "file",
                "left": left.url,
                "right": right.url,
                "identical": identical,
            }

        report = self._compare_directory_nodes(
            task, left, right, task_context
        )
        if progress_callback is not None:
            progress_callback(100)
        return {
            "action": "compare",
            "kind": "directory",
            "left": left.url,
            "right": right.url,
            "report": report,
        }
