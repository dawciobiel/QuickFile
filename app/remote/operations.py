# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Remote directory and entry mutations requested by the browser panels.

The host owns the dialogs, confirmation and task queue; this module owns the
protocol work. A remote delete walks the tree first, then removes files before
their directories so a folder is empty when ``RMD`` reaches it. All calls go
through the provider lock shared with listings and transfers.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import fnmatch
import hashlib
import io
import os
import posixpath
import threading
import zlib

from app.checksum_files import format_checksum_content
from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteFileSystemError,
    RemoteOperationCancelled,
)
from app.remote.paths import (
    RemotePathError,
    build_remote_path,
    is_remote_path,
    normalize_remote_path,
    parse_remote_path,
)
from app.translation_manager import translation_manager

_CHECKSUM_ALGORITHMS = ("crc32", "md5", "sha1", "sha256")


class _ChecksumSink:
    """Receives streamed chunks and updates every requested checksum."""

    def __init__(self, algorithms):
        self._algorithms = tuple(algorithms)
        self._hashers = {
            algorithm: hashlib.new(algorithm)
            for algorithm in self._algorithms
            if algorithm != "crc32"
        }
        self._crc32 = 0 if "crc32" in self._algorithms else None

    def write(self, chunk):
        if not chunk:
            return 0
        if self._crc32 is not None:
            self._crc32 = zlib.crc32(chunk, self._crc32)
        for hasher in self._hashers.values():
            hasher.update(chunk)
        return len(chunk)

    def hexdigests(self):
        results = {}
        for algorithm in self._algorithms:
            if algorithm == "crc32":
                results[algorithm] = f"{self._crc32 & 0xFFFFFFFF:08x}"
            else:
                results[algorithm] = self._hashers[algorithm].hexdigest()
        return results


class RemoteOperationError(RuntimeError):
    """A remote mutation cannot be planned or completed."""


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


class RemoteOperationManager:
    def __init__(self, session_manager):
        self._session_manager = session_manager
        self._providers = {}
        self._lock = threading.Lock()

    def execute(self, task, progress_callback=None, task_context=None):
        """Runs one queued mutation; called from the background thread pool."""
        with self._lock:
            return self._execute_locked(
                task, progress_callback, task_context
            )

    def _execute_locked(self, task, progress_callback, task_context):
        action = task.options.get("action")
        try:
            if action == "create_directory":
                result = self._create_directory(task)
            elif action == "create_file":
                result = self._create_file(task)
            elif action == "create_symlink":
                result = self._create_symlink(task)
            elif action == "rename":
                result = self._rename(task)
            elif action == "set_permissions":
                result = self._set_permissions(task)
            elif action == "set_ownership":
                result = self._set_ownership(task)
            elif action == "directory_size":
                result = self._directory_size(
                    task, progress_callback, task_context
                )
            elif action == "calculate_checksum":
                result = self._calculate_checksum(
                    task, progress_callback, task_context
                )
            elif action == "search":
                result = self._search(task, progress_callback, task_context)
            elif action == "compare":
                result = self._compare(task, progress_callback, task_context)
            elif action == "delete":
                result = self._delete(task, progress_callback, task_context)
            else:
                raise RemoteOperationError(
                    translation_manager.translate(
                        "RemoteOperation",
                        "Unknown remote operation: {action}",
                    ).format(action=action)
                )
        except RemoteAuthenticationError:
            self._close_targets()
            raise
        except RemoteOperationCancelled:
            raise
        except RemoteFileSystemError as error:
            # A permission or protocol error does not invalidate the session;
            # the provider keeps the password and reconnects when needed.
            raise RemoteOperationError(str(error)) from error
        finally:
            self._providers.clear()
        return result

    def _create_directory(self, task):
        parsed = self._parsed(task.source_paths[0])
        if parsed.path == "/":
            raise self._root_error()
        provider = self._provider_for(parsed)
        parent, name = posixpath.split(parsed.path)
        if self._entry(provider, parent, name) is not None:
            raise self._exists_error(name)
        provider.mkdir(parsed.path)
        task.set_details(name)
        return {"action": "create_directory", "path": str(parsed)}

    def _create_file(self, task):
        parsed = self._parsed(task.source_paths[0])
        if parsed.path == "/":
            raise self._root_error()
        provider = self._provider_for(parsed)
        parent, name = posixpath.split(parsed.path)
        if self._entry(provider, parent or "/", name) is not None:
            raise self._exists_error(name)
        provider.create_file(parsed.path)
        task.set_details(name)
        return {"action": "create_file", "path": str(parsed)}

    def _create_symlink(self, task):
        link = self._parsed(task.source_paths[0])
        target = self._parsed(task.destination_path)
        if link.path == "/":
            raise self._root_error()
        if (
            link.scheme != target.scheme
            or link.profile.casefold() != target.profile.casefold()
        ):
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation",
                    "A remote symbolic link must stay on the same connection.",
                )
            )

        provider = self._provider_for(link)
        parent, name = posixpath.split(link.path)
        if parent != "/":
            grandparent, parent_name = posixpath.split(parent)
            parent_entry = self._entry(provider, grandparent, parent_name)
            if parent_entry is None or not parent_entry.is_dir:
                raise self._missing_error(str(link))
        if self._entry(provider, parent or "/", name) is not None:
            raise self._exists_error(name)

        if target.path == "/":
            target_exists = True
        else:
            target_parent, target_name = posixpath.split(target.path)
            target_exists = (
                self._entry(provider, target_parent or "/", target_name)
                is not None
            )
        if not target_exists:
            raise self._missing_error(str(target))

        # Relative targets keep the link valid inside a chrooted server root.
        link_target = posixpath.relpath(target.path, parent or "/")
        provider.create_symlink(link.path, link_target)
        task.set_details(name)
        return {"action": "create_symlink", "path": link.path}

    def _rename(self, task):
        old = self._parsed(task.source_paths[0])
        new = self._parsed(task.destination_path)
        if old.path == "/" or new.path == "/":
            raise self._root_error()
        if old.scheme != new.scheme or old.profile.casefold() != new.profile.casefold():
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation",
                    "A remote rename must stay on the same connection.",
                )
            )
        old_parent = posixpath.dirname(old.path)
        new_parent = posixpath.dirname(new.path)
        if old_parent != new_parent:
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation",
                    "A remote rename must stay in the same folder.",
                )
            )
        if old.path == new.path:
            return {"action": "rename", "path": new.path}

        provider = self._provider_for(old)
        new_name = posixpath.basename(new.path)
        if self._entry(provider, new_parent, new_name) is not None:
            raise self._exists_error(new_name)
        if self._entry(provider, old_parent, posixpath.basename(old.path)) is None:
            raise self._missing_error(str(old))
        provider.rename(old.path, new.path)
        task.set_details(new_name)
        return {"action": "rename", "path": new.path}

    def _set_permissions(self, task):
        parsed = self._parsed(task.source_paths[0])
        if parsed.path == "/":
            raise self._root_error()
        mode = self._permission_mode(task.options.get("mode"))
        provider = self._provider_for(parsed)
        parent, name = posixpath.split(parsed.path)
        if self._entry(provider, parent or "/", name) is None:
            raise self._missing_error(str(parsed))
        provider.set_permissions(parsed.path, mode)
        task.set_details(name)
        return {
            "action": "set_permissions",
            "path": parsed.path,
            "mode": mode,
        }

    @staticmethod
    def _permission_mode(value):
        if isinstance(value, bool) or value is None:
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation", "Invalid permission mode: {mode}"
                ).format(mode=value)
            )
        if isinstance(value, str):
            text = value.strip().lower()
            if text.startswith("0o"):
                text = text[2:]
            try:
                parsed = int(text, 8)
            except (TypeError, ValueError) as error:
                raise RemoteOperationError(
                    translation_manager.translate(
                        "RemoteOperation", "Invalid permission mode: {mode}"
                    ).format(mode=value)
                ) from error
        else:
            try:
                parsed = int(value)
            except (TypeError, ValueError) as error:
                raise RemoteOperationError(
                    translation_manager.translate(
                        "RemoteOperation", "Invalid permission mode: {mode}"
                    ).format(mode=value)
                ) from error
        if parsed < 0 or parsed > 0o7777:
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation", "Invalid permission mode: {mode}"
                ).format(mode=value)
            )
        return parsed

    @staticmethod
    def _ownership_value(value):
        if value is None:
            return ""
        if not isinstance(value, str):
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation", "Invalid owner or group: {value}"
                ).format(value=value)
            )
        text = value.strip()
        if len(text) > 255 or any(
            ord(character) < 32 or ord(character) == 127
            for character in text
        ):
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation", "Invalid owner or group: {value}"
                ).format(value=value)
            )
        return text

    def _set_ownership(self, task):
        parsed = self._parsed(task.source_paths[0])
        if parsed.path == "/":
            raise self._root_error()
        owner = self._ownership_value(task.options.get("owner"))
        group = self._ownership_value(task.options.get("group"))
        if not owner and not group:
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation",
                    "Owner and group cannot both be empty.",
                )
            )
        provider = self._provider_for(parsed)
        parent, name = posixpath.split(parsed.path)
        if self._entry(provider, parent or "/", name) is None:
            raise self._missing_error(str(parsed))
        provider.set_ownership(parsed.path, owner=owner, group=group)
        task.set_details(name)
        return {
            "action": "set_ownership",
            "path": parsed.path,
            "owner": owner,
            "group": group,
        }

    def _directory_size(self, task, progress_callback, task_context):
        parsed = self._parsed(task.source_paths[0])
        provider = self._provider_for(parsed)
        if parsed.path != "/":
            parent, name = posixpath.split(parsed.path)
            entry = self._entry(provider, parent or "/", name)
            if entry is None:
                raise self._missing_error(str(parsed))
            if not entry.is_dir:
                raise RemoteOperationError(
                    translation_manager.translate(
                        "RemoteOperation",
                        "Remote entry is not a directory: {path}",
                    ).format(path=parsed.path)
                )

        total_size = 0
        pending = [parsed.path]
        while pending:
            self._checkpoint(task_context)
            directory = pending.pop()
            task.set_details(directory)
            for entry in provider.listdir(directory):
                self._checkpoint(task_context)
                if entry.is_symlink:
                    continue
                if entry.is_dir:
                    pending.append(entry.path)
                else:
                    total_size += entry.size or 0
        if progress_callback is not None:
            progress_callback(100)
        return {
            "action": "directory_size",
            "path": str(parsed),
            "size": total_size,
        }

    @staticmethod
    def _checksum_algorithms(options):
        raw = options.get("algorithms")
        if not raw:
            raw = options.get("algorithm")
        if isinstance(raw, str):
            values = [raw]
        elif isinstance(raw, (list, tuple)):
            values = list(raw)
        elif raw is None:
            values = []
        else:
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation",
                    "Unsupported checksum algorithm: {algorithm}",
                ).format(algorithm=raw)
            )

        algorithms = []
        for value in values:
            if not isinstance(value, str):
                raise RemoteOperationError(
                    translation_manager.translate(
                        "RemoteOperation",
                        "Unsupported checksum algorithm: {algorithm}",
                    ).format(algorithm=value)
                )
            name = value.strip().lower().replace("-", "")
            if name not in _CHECKSUM_ALGORITHMS:
                raise RemoteOperationError(
                    translation_manager.translate(
                        "RemoteOperation",
                        "Unsupported checksum algorithm: {algorithm}",
                    ).format(algorithm=value)
                )
            if name not in algorithms:
                algorithms.append(name)
        if not algorithms:
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation", "No checksum algorithm selected."
                )
            )
        return algorithms

    def _calculate_checksum(self, task, progress_callback, task_context):
        if not task.source_paths:
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation",
                    "No remote files selected for checksum calculation.",
                )
            )
        algorithms = self._checksum_algorithms(task.options)
        save_to_file = bool(task.options.get("save_to_file", False))

        plan = []
        total_size = 0
        for remote_url in task.source_paths:
            self._checkpoint(task_context)
            parsed = self._parsed(remote_url)
            provider = self._provider_for(parsed)
            if parsed.path == "/":
                raise RemoteOperationError(
                    translation_manager.translate(
                        "RemoteOperation",
                        "Remote entry is not a file: {path}",
                    ).format(path=parsed.path)
                )
            parent, name = posixpath.split(parsed.path)
            if not name:
                raise RemoteOperationError(
                    translation_manager.translate(
                        "RemoteOperation",
                        "Remote entry is not a file: {path}",
                    ).format(path=parsed.path)
                )
            entry = self._entry(provider, parent or "/", name)
            if entry is None:
                raise self._missing_error(str(parsed))
            if entry.is_dir:
                raise RemoteOperationError(
                    translation_manager.translate(
                        "RemoteOperation",
                        "Remote entry is not a file: {path}",
                    ).format(path=parsed.path)
                )
            size = max(0, int(entry.size or 0))
            plan.append((parsed, provider, name, size))
            total_size += size

        results = {}
        processed = 0
        last_percent = -1
        try:
            for index, (parsed, provider, name, _size) in enumerate(
                plan, start=1
            ):
                self._checkpoint(task_context)
                task.set_details(f"{index}/{len(plan)} {name}")
                parent, _ = posixpath.split(parsed.path)
                sink = _ChecksumSink(algorithms)

                def on_chunk(count):
                    nonlocal processed, last_percent
                    processed += max(0, int(count or 0))
                    if progress_callback is None or total_size <= 0:
                        return
                    percent = min(99, int(processed * 100 / total_size))
                    if percent != last_percent:
                        last_percent = percent
                        progress_callback(percent)

                provider.download_stream(
                    parsed.path,
                    sink,
                    progress=on_chunk if progress_callback is not None else None,
                    checkpoint=lambda: self._checkpoint(task_context),
                )
                self._checkpoint(task_context)
                digests = sink.hexdigests()
                results[str(parsed)] = digests
                if save_to_file:
                    self._write_remote_checksum(
                        provider,
                        parsed,
                        parent,
                        name,
                        digests,
                        task_context,
                    )
        except RemoteOperationCancelled:
            # An interrupted stream can leave the control connection busy or
            # the data channel open; drop the session so the next use opens
            # a clean connection.
            self._close_targets()
            raise

        if progress_callback is not None:
            progress_callback(100)
        return {
            "action": "calculate_checksum",
            "results": results,
        }

    def _search(self, task, progress_callback, task_context):
        self._checkpoint(task_context)
        if len(task.source_paths) != 1:
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation",
                    "No remote directory selected for search.",
                )
            )
        parsed = self._parsed(task.source_paths[0])
        provider = self._provider_for(parsed)
        if parsed.path != "/":
            parent, name = posixpath.split(parsed.path)
            entry = self._entry(provider, parent or "/", name)
            if entry is None:
                raise self._missing_error(str(parsed))
            if not entry.is_dir:
                raise RemoteOperationError(
                    translation_manager.translate(
                        "RemoteOperation",
                        "Remote entry is not a directory: {path}",
                    ).format(path=parsed.path)
                )

        pattern = self._search_pattern(task.options.get("file_name"))
        case_sensitive = bool(
            task.options.get(
                "file_name_case_sensitive",
                task.options.get("case_sensitive", False),
            )
        )
        if not case_sensitive:
            pattern = pattern.casefold()
        extensions = self._search_extensions(
            task.options.get("extension")
        )
        extension_case_sensitive = bool(
            task.options.get("extension_case_sensitive", False)
        )
        include_hidden = bool(task.options.get("include_hidden", True))
        excluded = self._search_exclusions(
            parsed, task.options.get("exclude_paths")
        )

        pending = [parsed.path]
        visited = {parsed.path}
        found = 0
        while pending:
            self._checkpoint(task_context)
            directory = pending.pop()
            task.set_details(
                build_remote_path(parsed.scheme, parsed.profile, directory)
            )
            entries = provider.listdir(directory)
            for entry in entries:
                self._checkpoint(task_context)
                name = entry.name
                if not isinstance(name, str) or not name:
                    continue
                if not include_hidden and name.startswith("."):
                    continue
                path = normalize_remote_path(entry.path)
                if self._search_path_excluded(path, excluded):
                    continue
                if entry.is_dir:
                    if not entry.is_symlink and path not in visited:
                        visited.add(path)
                        pending.append(path)
                    continue
                if not self._search_name_matches(
                    name, pattern, case_sensitive
                ):
                    continue
                if not self._search_extension_matches(
                    name, extensions, extension_case_sensitive
                ):
                    continue
                url = build_remote_path(
                    parsed.scheme, parsed.profile, path
                )
                found += 1
                emit = getattr(task, "emit_data_event", None)
                if callable(emit):
                    emit("item_found", {"path": url})

        if progress_callback is not None:
            progress_callback(100)
        return {
            "action": "search",
            "path": str(parsed),
            "count": found,
        }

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

    @staticmethod
    def _search_pattern(value):
        if value is None:
            return "*"
        if not isinstance(value, str):
            value = str(value)
        return value.strip() or "*"

    @staticmethod
    def _search_extensions(value):
        if value is None:
            return ()
        if isinstance(value, str):
            tokens = value.replace(";", ",").replace(",", " ").split()
        elif isinstance(value, (list, tuple)):
            tokens = [str(item) for item in value]
        else:
            tokens = [str(value)]
        extensions = []
        for token in tokens:
            extension = token.strip().lstrip("*").lstrip(".")
            if extension and extension not in extensions:
                extensions.append(extension)
        return tuple(extensions)

    @staticmethod
    def _search_name_matches(name, pattern, case_sensitive):
        candidate = name if case_sensitive else name.casefold()
        return fnmatch.fnmatchcase(candidate, pattern)

    @staticmethod
    def _search_extension_matches(name, extensions, case_sensitive):
        if not extensions:
            return True
        candidate = name if case_sensitive else name.casefold()
        for extension in extensions:
            suffix = extension if case_sensitive else extension.casefold()
            if candidate.endswith("." + suffix):
                return True
        return False

    def _search_exclusions(self, parsed, raw_paths):
        if raw_paths is None:
            return set()
        if isinstance(raw_paths, str):
            lines = raw_paths.splitlines()
        elif isinstance(raw_paths, (list, tuple)):
            lines = raw_paths
        else:
            lines = [raw_paths]

        excluded = set()
        for item in lines:
            if not isinstance(item, str):
                continue
            text = item.strip()
            if not text:
                continue
            if is_remote_path(text):
                try:
                    remote = parse_remote_path(text)
                except RemotePathError as error:
                    raise RemoteOperationError(
                        translation_manager.translate(
                            "RemoteOperation",
                            "Invalid remote location: {path}",
                        ).format(path=text)
                    ) from error
                if (
                    remote.scheme != parsed.scheme
                    or remote.profile.casefold()
                    != parsed.profile.casefold()
                ):
                    continue
                excluded.add(remote.path)
            elif text.startswith("/"):
                excluded.add(normalize_remote_path(text))
            else:
                excluded.add(
                    normalize_remote_path(
                        posixpath.join(parsed.path, text)
                    )
                )
        return excluded

    @staticmethod
    def _search_path_excluded(path, excluded):
        if not excluded:
            return False
        if path in excluded or "/" in excluded:
            return True
        for item in excluded:
            if item != "/" and path.startswith(item + "/"):
                return True
        return False

    def _write_remote_checksum(
        self, provider, parsed, parent, name, digests, task_context
    ):
        self._checkpoint(task_context)
        checksum_name = f"{name}.checksum"
        checksum_path = posixpath.join(parent or "/", checksum_name)
        checksum_url = build_remote_path(
            parsed.scheme, parsed.profile, checksum_path
        )
        existing = self._entry(provider, parent or "/", checksum_name)
        if existing is not None and (
            existing.is_dir or existing.is_symlink
        ):
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation",
                    "Cannot write the checksum file because the target is not a regular file: {path}",
                ).format(path=checksum_url)
            )
        content = format_checksum_content(digests, name).encode("utf-8")
        provider.upload_stream(
            io.BytesIO(content),
            checksum_path,
            checkpoint=lambda: self._checkpoint(task_context),
        )

    def _delete(self, task, progress_callback, task_context):
        plan = []
        seen = set()
        for remote_url in task.source_paths:
            parsed = self._parsed(remote_url)
            if parsed.path == "/":
                raise self._root_error()
            provider = self._provider_for(parsed)
            parent, name = posixpath.split(parsed.path)
            entry = self._entry(provider, parent, name)
            if entry is None:
                raise self._missing_error(str(parsed))
            self._collect(
                provider,
                parsed.path,
                entry.is_dir,
                plan,
                seen,
                entry.is_symlink,
            )

        total = len(plan)
        for index, (provider, path, is_dir) in enumerate(plan, start=1):
            self._checkpoint(task_context)
            task.set_details(f"{index}/{total} {posixpath.basename(path)}")
            provider.remove(path, is_dir=is_dir)
            if progress_callback is not None:
                progress_callback(int(index * 100 / total))
        return {"action": "delete", "entries": total}

    def _collect(
        self, provider, path, is_dir, plan, seen, is_symlink=False
    ):
        if path in seen:
            return
        seen.add(path)
        if is_symlink:
            # A symlink is removed as a leaf: its target's contents must
            # never be walked or deleted through the link.
            plan.append((provider, path, False))
            return
        if is_dir:
            parent, name = posixpath.split(path)
            entry = self._entry(provider, parent, name)
            if entry is not None and entry.is_dir:
                for child in provider.listdir(path):
                    self._collect(
                        provider,
                        child.path,
                        child.is_dir,
                        plan,
                        seen,
                        child.is_symlink,
                    )
        plan.append((provider, path, is_dir))

    def _entry(self, provider, parent, name):
        for entry in provider.listdir(parent or "/"):
            if entry.name == name:
                return entry
        return None

    def _provider_for(self, parsed):
        key = (parsed.scheme, parsed.profile.casefold())
        provider = self._providers.get(key)
        if provider is None:
            provider = self._session_manager.get(parsed.scheme, parsed.profile)
            if provider is None:
                raise RemoteOperationError(
                    translation_manager.translate(
                        "RemoteOperation",
                        "Connection '{profile}' is not open.",
                    ).format(profile=parsed.profile)
                )
            self._providers[key] = provider
        return provider

    @staticmethod
    def _parsed(remote_url):
        parsed = parse_remote_path(remote_url)
        if parsed is None:
            raise RemoteOperationError(
                translation_manager.translate(
                    "RemoteOperation", "Invalid remote location: {path}"
                ).format(path=remote_url)
            )
        return parsed

    @staticmethod
    def _checkpoint(task_context):
        if task_context is None:
            return
        if task_context.is_cancelled:
            raise RemoteOperationCancelled(
                translation_manager.translate(
                    "RemoteOperation", "Operation cancelled."
                )
            )
        task_context.wait_if_paused()
        if task_context.is_cancelled:
            raise RemoteOperationCancelled(
                translation_manager.translate(
                    "RemoteOperation", "Operation cancelled."
                )
            )

    @staticmethod
    def _root_error():
        return RemoteOperationError(
            translation_manager.translate(
                "RemoteOperation", "The remote root cannot be changed."
            )
        )

    @staticmethod
    def _exists_error(name):
        return RemoteOperationError(
            translation_manager.translate(
                "RemoteOperation",
                "A remote entry named '{name}' already exists.",
            ).format(name=name)
        )

    @staticmethod
    def _missing_error(path):
        return RemoteOperationError(
            translation_manager.translate(
                "RemoteOperation", "Remote entry not found: {path}"
            ).format(path=path)
        )

    def _close_targets(self):
        for scheme, profile in list(self._providers):
            self._session_manager.close(scheme, profile)
        self._providers.clear()
