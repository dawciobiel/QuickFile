# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""One-way and two-way folder synchronization for local and remote paths.

The engine scans both trees into a flat relative-path map, applies optional
filters, plans copies and deletions, resolves conflicts and executes the plan
through the provider contract for remote sides and through ``os``/``shutil``
only for local sides. Remote locations are parsed and kept apart from local
paths, so a remote URL never reaches ``os.path``, ``shutil`` or local plugins.
Symbolic links are skipped instead of being followed or copied.

Two-way deletion detection compares both trees with the snapshot of the last
successful synchronization stored in :mod:`app.remote.sync_state`. Without a
previous snapshot a one-sided entry is treated as new and copied to the other
side; with a snapshot an unchanged entry missing on one side is treated as a
deletion and propagated when ``delete`` is enabled.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import errno
import fnmatch
import hashlib
import json
import logging
import os
import posixpath
import shutil
from dataclasses import dataclass, field

from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteFileSystemError,
    RemoteOperationCancelled,
    RemoteTransferCancelled,
)
from app.remote.checksum_operations import _ChecksumSink
from app.remote.paths import (
    RemotePathError,
    is_remote_path,
    normalize_remote_path,
    parse_remote_path,
)
from app.remote.streaming import copy_remote_stream
from app.translation_manager import translation_manager

CONFLICT_POLICIES = ("newer", "left", "right", "skip")


class RemoteSyncError(RuntimeError):
    """A synchronization cannot be planned or completed."""


@dataclass(frozen=True)
class _SyncOptions:
    two_way: bool = False
    direction: str = "ltr"
    include_subdirs: bool = True
    delete: bool = False
    by_content: bool = False
    include_patterns: tuple = ()
    exclude_patterns: tuple = ()
    exclude_hidden: bool = False
    min_size: int | None = None
    max_size: int | None = None
    conflict_policy: str = "newer"


@dataclass(frozen=True)
class _EntryInfo:
    kind: str
    size: int = 0
    mtime: float = 0.0


@dataclass
class _CopyAction:
    source_side: str
    destination_side: str
    rel_path: str
    overwrite: bool
    size: int = 0
    mtime: float = 0.0


@dataclass
class _Plan:
    create_dirs: list = field(default_factory=list)
    copy_files: list = field(default_factory=list)
    delete_files: list = field(default_factory=list)
    delete_dirs: list = field(default_factory=list)
    conflicts: int = 0
    skipped: int = 0
    left_after: dict = field(default_factory=dict)
    right_after: dict = field(default_factory=dict)


def _parse_patterns(value):
    if value is None:
        return ()
    if isinstance(value, str):
        parts = value.replace(";", ",").replace("\n", ",").split(",")
        return tuple(part.strip() for part in parts if part.strip())
    if isinstance(value, (list, tuple, set)):
        patterns = []
        for item in value:
            if isinstance(item, str) and item.strip():
                patterns.append(item.strip())
        return tuple(patterns)
    return ()


def _parse_size_limit(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise RemoteSyncError(
            translation_manager.translate(
                "RemoteSync", "Invalid size limit: {value}"
            ).format(value=value)
        )
    try:
        parsed = int(value)
    except (TypeError, ValueError) as error:
        raise RemoteSyncError(
            translation_manager.translate(
                "RemoteSync", "Invalid size limit: {value}"
            ).format(value=value)
        ) from error
    if parsed < 0:
        raise RemoteSyncError(
            translation_manager.translate(
                "RemoteSync", "Invalid size limit: {value}"
            ).format(value=value)
        )
    return parsed


def _parse_options(options):
    values = options if isinstance(options, dict) else {}
    two_way = bool(values.get("two_way", False))
    if two_way:
        direction = "two_way"
    else:
        chosen = str(values.get("direction") or "").strip().lower()
        if chosen in ("rtl", "right_to_left"):
            direction = "rtl"
        elif chosen in ("ltr", "left_to_right"):
            direction = "ltr"
        elif values.get("right_to_left") and not values.get("left_to_right"):
            direction = "rtl"
        else:
            direction = "ltr"
    conflict_policy = str(
        values.get("conflict_policy") or "newer"
    ).strip().lower()
    if conflict_policy not in CONFLICT_POLICIES:
        raise RemoteSyncError(
            translation_manager.translate(
                "RemoteSync", "Unknown conflict policy: {policy}"
            ).format(policy=conflict_policy)
        )
    include_patterns = _parse_patterns(
        values.get("include_patterns", values.get("filters"))
    )
    exclude_patterns = _parse_patterns(values.get("exclude_patterns"))
    min_size = _parse_size_limit(values.get("min_size"))
    max_size = _parse_size_limit(values.get("max_size"))
    if (
        min_size is not None
        and max_size is not None
        and min_size > max_size
    ):
        raise RemoteSyncError(
            translation_manager.translate(
                "RemoteSync",
                "The minimum size cannot be larger than the maximum size.",
            )
        )
    return _SyncOptions(
        two_way=two_way,
        direction=direction,
        include_subdirs=bool(values.get("include_subdirs", True)),
        delete=bool(values.get("delete", False)),
        by_content=bool(values.get("by_content", False)),
        include_patterns=include_patterns,
        exclude_patterns=exclude_patterns,
        exclude_hidden=bool(values.get("exclude_hidden", False)),
        min_size=min_size,
        max_size=max_size,
        conflict_policy=conflict_policy,
    )


def _local_partial_path(destination):
    return os.path.join(
        os.path.dirname(destination),
        f".{os.path.basename(destination)}.qfpart",
    )


def _remote_partial_path(destination):
    return f"{destination}.qfpart"


def _depth(rel_path):
    return rel_path.count("/")


def _fingerprint(entry):
    if entry.kind == "dir":
        return ("dir", 0, 0)
    return ("file", entry.size, int(entry.mtime))


def _snapshot_tree(entries):
    result = {}
    for rel_path, entry in entries.items():
        if entry.kind == "dir":
            result[rel_path] = ("dir", 0, 0)
        else:
            result[rel_path] = (
                "file",
                entry.size,
                int(entry.mtime),
            )
    return result


class _Endpoint:
    """One side of a synchronization: either a local folder or a remote URL."""

    def __init__(self, side, raw_path, session_manager, providers):
        self.side = side
        self.raw_path = str(raw_path or "")
        self.is_remote = is_remote_path(self.raw_path)
        self._session_manager = session_manager
        self._providers = providers
        self.scheme = ""
        self.profile = ""
        self.remote_path = "/"
        self.local_root = ""
        if self.is_remote:
            try:
                parsed = parse_remote_path(self.raw_path)
            except RemotePathError as error:
                raise RemoteSyncError(str(error)) from error
            if parsed is None or not parsed.profile:
                raise RemoteSyncError(
                    translation_manager.translate(
                        "RemoteSync", "Invalid remote location: {path}"
                    ).format(path=self.raw_path)
                )
            self.scheme = parsed.scheme
            self.profile = parsed.profile
            self.remote_path = parsed.path
            self.canonical = str(parsed)
        else:
            self.local_root = os.path.abspath(self.raw_path)
            self.canonical = self.local_root

    def provider(self):
        if not self.is_remote:
            raise RemoteSyncError(
                translation_manager.translate(
                    "RemoteSync", "Invalid remote location: {path}"
                ).format(path=self.raw_path)
            )
        if self._session_manager is None:
            raise RemoteSyncError(
                translation_manager.translate(
                    "RemoteSync",
                    "Remote connections are not available for synchronization.",
                )
            )
        key = (self.scheme, self.profile.casefold())
        provider = self._providers.get(key)
        if provider is None:
            provider = self._session_manager.get(self.scheme, self.profile)
            if provider is None:
                raise RemoteSyncError(
                    translation_manager.translate(
                        "RemoteSync", "Connection '{profile}' is not open."
                    ).format(profile=self.profile)
                )
            self._providers[key] = provider
        return provider

    def local_child(self, rel_path):
        return os.path.join(self.local_root, *rel_path.split("/"))

    def remote_child(self, rel_path):
        return normalize_remote_path(
            posixpath.join(self.remote_path or "/", rel_path)
        )


class SyncEngine:
    """Plans and executes one synchronization between two folder roots."""

    def __init__(self, session_manager=None, state_store=None):
        self._session_manager = session_manager
        self._state_store = state_store
        self._providers = {}
        self._digests = {}

    def synchronize(
        self,
        dir1,
        dir2,
        options,
        progress_callback=None,
        task_context=None,
        task=None,
    ):
        parsed_options = _parse_options(options)
        self._providers = {}
        self._digests = {}
        try:
            return self._run(
                dir1,
                dir2,
                parsed_options,
                progress_callback,
                task_context,
                task,
            )
        except (RemoteTransferCancelled, RemoteOperationCancelled):
            raise
        except RemoteAuthenticationError:
            self._close_targets()
            raise
        except RemoteFileSystemError as error:
            self._close_targets()
            raise RemoteSyncError(
                translation_manager.translate(
                    "RemoteSync", "Remote synchronization failed: {error}"
                ).format(error=error)
            ) from error
        except OSError as error:
            raise RemoteSyncError(
                translation_manager.translate(
                    "RemoteSync", "Local file operation failed: {error}"
                ).format(error=error)
            ) from error
        finally:
            self._providers.clear()

    def _run(
        self,
        dir1,
        dir2,
        options,
        progress_callback,
        task_context,
        task,
    ):
        left = _Endpoint(
            "left", dir1, self._session_manager, self._providers
        )
        right = _Endpoint(
            "right", dir2, self._session_manager, self._providers
        )
        self._validate_roots(left, right)
        if task is not None:
            task.set_details("Scanning folders...")
        left_entries = self._scan(left, options, task_context)
        right_entries = self._scan(right, options, task_context)
        plan = self._plan(
            left,
            right,
            left_entries,
            right_entries,
            options,
            task_context,
        )
        self._execute_plan(
            plan,
            {"left": left, "right": right},
            progress_callback,
            task_context,
            task,
        )
        if options.two_way and self._state_store is not None:
            self._state_store.save_pair(
                self._pair_key(left, right),
                _snapshot_tree(plan.left_after),
                _snapshot_tree(plan.right_after),
            )
        return {
            "copied": len(plan.copy_files),
            "deleted": len(plan.delete_files),
            "created_directories": len(plan.create_dirs),
            "deleted_directories": len(plan.delete_dirs),
            "conflicts": plan.conflicts,
            "skipped": plan.skipped,
        }

    @staticmethod
    def _pair_key(left, right):
        payload = json.dumps(
            [left.canonical, right.canonical],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _validate_roots(left, right):
        if not left.is_remote and not right.is_remote:
            left_path = os.path.realpath(left.local_root)
            right_path = os.path.realpath(right.local_root)
            if (
                left_path == right_path
                or left_path.startswith(right_path + os.sep)
                or right_path.startswith(left_path + os.sep)
            ):
                raise RemoteSyncError(
                    translation_manager.translate(
                        "RemoteSync",
                        "Cannot synchronize a folder with itself or its subfolder.",
                    )
                )
            return
        if (
            left.is_remote
            and right.is_remote
            and left.scheme == right.scheme
            and left.profile.casefold() == right.profile.casefold()
        ):
            left_path = left.remote_path
            right_path = right.remote_path
            if (
                left_path == right_path
                or right_path.startswith(left_path.rstrip("/") + "/")
                or left_path.startswith(right_path.rstrip("/") + "/")
            ):
                raise RemoteSyncError(
                    translation_manager.translate(
                        "RemoteSync",
                        "Cannot synchronize a folder with itself or its subfolder.",
                    )
                )

    def _validate_root(self, endpoint, task_context):
        self._checkpoint(task_context)
        if endpoint.is_remote:
            provider = endpoint.provider()
            if endpoint.remote_path == "/":
                return
            parent, name = posixpath.split(endpoint.remote_path)
            entries = provider.listdir(parent or "/")
            for entry in entries:
                self._checkpoint(task_context)
                if getattr(entry, "name", None) != name:
                    continue
                if (
                    getattr(entry, "is_dir", False)
                    and not getattr(entry, "is_symlink", False)
                ):
                    return
                break
            raise RemoteSyncError(
                translation_manager.translate(
                    "RemoteSync", "Remote folder not found: {path}"
                ).format(path=endpoint.canonical)
            )
        if not os.path.isdir(endpoint.local_root):
            raise RemoteSyncError(
                translation_manager.translate(
                    "RemoteSync", "Local folder not found: {path}"
                ).format(path=endpoint.local_root)
            )

    def _scan(self, endpoint, options, task_context):
        self._validate_root(endpoint, task_context)
        entries = {}
        if endpoint.is_remote:
            root_path = endpoint.remote_path
        else:
            root_path = endpoint.local_root
        stack = [("", root_path)]
        while stack:
            rel_dir, current_path = stack.pop()
            self._checkpoint(task_context)
            listing = self._list_directory(
                endpoint, current_path, task_context
            )
            for name, kind, size, mtime in listing:
                self._checkpoint(task_context)
                rel_path = f"{rel_dir}/{name}" if rel_dir else name
                if kind == "dir":
                    if not options.include_subdirs:
                        continue
                    if options.exclude_hidden and name.startswith("."):
                        continue
                    if self._matches(
                        options.exclude_patterns, name, rel_path
                    ):
                        continue
                    entries[rel_path] = _EntryInfo("dir")
                    stack.append(
                        (
                            rel_path,
                            self._child_path(endpoint, rel_path),
                        )
                    )
                    continue
                if kind != "file":
                    continue
                if options.exclude_hidden and name.startswith("."):
                    continue
                if self._matches(
                    options.exclude_patterns, name, rel_path
                ):
                    continue
                if options.include_patterns and not self._matches(
                    options.include_patterns, name, rel_path
                ):
                    continue
                if (
                    options.min_size is not None
                    and size < options.min_size
                ):
                    continue
                if (
                    options.max_size is not None
                    and size > options.max_size
                ):
                    continue
                entries[rel_path] = _EntryInfo("file", size, mtime)
        if (
            options.include_patterns
            or options.min_size is not None
            or options.max_size is not None
        ):
            keep_dirs = set()
            for rel_path, entry in entries.items():
                if entry.kind != "file":
                    continue
                parts = rel_path.split("/")
                for index in range(1, len(parts)):
                    keep_dirs.add("/".join(parts[:index]))
            for rel_path in list(entries):
                entry = entries[rel_path]
                if entry.kind == "dir" and rel_path not in keep_dirs:
                    del entries[rel_path]
        return entries

    @staticmethod
    def _child_path(endpoint, rel_path):
        if endpoint.is_remote:
            return endpoint.remote_child(rel_path)
        return endpoint.local_child(rel_path)

    def _list_directory(self, endpoint, path, task_context):
        if endpoint.is_remote:
            provider = endpoint.provider()
            raw_entries = provider.listdir(path)
            result = []
            for entry in raw_entries:
                self._checkpoint(task_context)
                name = getattr(entry, "name", None)
                if (
                    not isinstance(name, str)
                    or not name
                    or name in (".", "..")
                    or "/" in name
                    or "\\" in name
                ):
                    logging.warning(
                        "Skipping unsafe remote name: %r", name
                    )
                    continue
                if getattr(entry, "is_symlink", False):
                    logging.debug(
                        "Skipping remote symbolic link during synchronization: %s",
                        name,
                    )
                    continue
                if getattr(entry, "is_dir", False):
                    result.append((name, "dir", 0, 0.0))
                    continue
                try:
                    size = max(0, int(getattr(entry, "size", 0) or 0))
                except (TypeError, ValueError):
                    size = 0
                try:
                    mtime = max(
                        0.0,
                        float(getattr(entry, "modified_epoch", 0) or 0),
                    )
                except (TypeError, ValueError):
                    mtime = 0.0
                result.append((name, "file", size, mtime))
            return result

        try:
            with os.scandir(path) as iterator:
                children = list(iterator)
        except OSError as error:
            raise RemoteSyncError(
                translation_manager.translate(
                    "RemoteSync",
                    "Could not read local folder '{path}': {error}",
                ).format(path=path, error=error)
            ) from error
        result = []
        for child in children:
            self._checkpoint(task_context)
            name = child.name
            if (
                not isinstance(name, str)
                or not name
                or name in (".", "..")
                or "/" in name
            ):
                continue
            try:
                if child.is_symlink():
                    logging.debug(
                        "Skipping local symbolic link during synchronization: %s",
                        child.path,
                    )
                    continue
                if child.is_dir(follow_symlinks=False):
                    result.append((name, "dir", 0, 0.0))
                    continue
                if not child.is_file(follow_symlinks=False):
                    continue
                info = child.stat(follow_symlinks=False)
            except OSError as error:
                logging.warning(
                    "Skipping local entry %s: %s", child.path, error
                )
                continue
            result.append(
                (
                    name,
                    "file",
                    max(0, int(info.st_size)),
                    max(0.0, float(info.st_mtime)),
                )
            )
        return result

    @staticmethod
    def _matches(patterns, name, rel_path):
        for pattern in patterns:
            candidate = pattern
            while candidate.startswith("./"):
                candidate = candidate[2:]
            candidate = candidate.lstrip("/") or pattern
            if fnmatch.fnmatchcase(
                name, candidate
            ) or fnmatch.fnmatchcase(rel_path, candidate):
                return True
        return False

    def _plan(
        self,
        left,
        right,
        left_entries,
        right_entries,
        options,
        task_context,
    ):
        plan = _Plan(
            left_after=dict(left_entries),
            right_after=dict(right_entries),
        )
        create_dir_set = set()
        delete_file_set = set()
        delete_dir_set = set()

        def add_dir(side, rel_path):
            if not rel_path:
                return
            target = plan.right_after if side == "right" else plan.left_after
            parts = rel_path.split("/")
            for index in range(1, len(parts) + 1):
                ancestor = "/".join(parts[:index])
                existing = target.get(ancestor)
                if existing is not None:
                    if existing.kind != "dir":
                        return
                    continue
                target[ancestor] = _EntryInfo("dir")
                key = (side, ancestor)
                if key not in create_dir_set:
                    create_dir_set.add(key)
                    plan.create_dirs.append(key)

        def copy_file(
            source_side, destination_side, rel_path, entry, overwrite
        ):
            plan.copy_files.append(
                _CopyAction(
                    source_side,
                    destination_side,
                    rel_path,
                    overwrite,
                    entry.size,
                    entry.mtime,
                )
            )
            parts = rel_path.split("/")
            if len(parts) > 1:
                add_dir(destination_side, "/".join(parts[:-1]))
            target = (
                plan.right_after
                if destination_side == "right"
                else plan.left_after
            )
            target[rel_path] = entry

        def delete_file(side, rel_path):
            key = (side, rel_path)
            if key in delete_file_set:
                return
            delete_file_set.add(key)
            plan.delete_files.append(key)
            target = plan.right_after if side == "right" else plan.left_after
            target.pop(rel_path, None)

        def delete_dir(side, rel_path):
            key = (side, rel_path)
            if key in delete_dir_set:
                return
            target = plan.right_after if side == "right" else plan.left_after
            prefix = rel_path + "/"
            if any(path.startswith(prefix) for path in target):
                return
            delete_dir_set.add(key)
            plan.delete_dirs.append(key)
            target.pop(rel_path, None)

        suppressed = set()
        common = sorted(set(left_entries) & set(right_entries))
        for rel_path in common:
            left_entry = left_entries[rel_path]
            right_entry = right_entries[rel_path]
            if left_entry.kind == right_entry.kind:
                continue
            plan.conflicts += 1
            plan.skipped += 1
            suppressed.add(rel_path)
            prefix = rel_path + "/"
            for candidate in set(left_entries) | set(right_entries):
                if candidate.startswith(prefix):
                    suppressed.add(candidate)

        if not options.two_way:
            if options.direction == "rtl":
                source_side, destination_side = "right", "left"
                source_endpoint, destination_endpoint = right, left
                source_entries = right_entries
                destination_entries = left_entries
            else:
                source_side, destination_side = "left", "right"
                source_endpoint, destination_endpoint = left, right
                source_entries = left_entries
                destination_entries = right_entries

            for rel_path in sorted(
                source_entries, key=lambda value: (_depth(value), value)
            ):
                if rel_path in suppressed:
                    continue
                self._checkpoint(task_context)
                entry = source_entries[rel_path]
                destination_entry = destination_entries.get(rel_path)
                if destination_entry is None:
                    if entry.kind == "dir":
                        add_dir(destination_side, rel_path)
                    else:
                        copy_file(
                            source_side,
                            destination_side,
                            rel_path,
                            entry,
                            False,
                        )
                    continue
                if entry.kind != destination_entry.kind:
                    continue
                if entry.kind == "dir":
                    continue
                if self._files_equal(
                    source_endpoint,
                    destination_endpoint,
                    entry,
                    destination_entry,
                    rel_path,
                    options,
                    task_context,
                ):
                    continue
                plan.conflicts += 1
                if options.conflict_policy == "skip":
                    plan.skipped += 1
                    continue
                copy_file(
                    source_side,
                    destination_side,
                    rel_path,
                    entry,
                    True,
                )

            if options.delete:
                for rel_path in sorted(
                    destination_entries,
                    key=lambda value: (_depth(value), value),
                    reverse=True,
                ):
                    if rel_path in suppressed:
                        continue
                    if rel_path in source_entries:
                        continue
                    entry = destination_entries[rel_path]
                    if entry.kind == "dir":
                        delete_dir(destination_side, rel_path)
                    else:
                        delete_file(destination_side, rel_path)
            plan.create_dirs.sort(
                key=lambda item: (_depth(item[1]), item[1])
            )
            return plan

        previous = None
        if options.delete and self._state_store is not None:
            previous = self._state_store.get_pair(
                self._pair_key(left, right)
            )
        previous_left = previous.get("left", {}) if previous else {}
        previous_right = previous.get("right", {}) if previous else {}

        for rel_path in common:
            if rel_path in suppressed:
                continue
            left_entry = left_entries[rel_path]
            right_entry = right_entries[rel_path]
            if left_entry.kind == "dir":
                continue
            self._checkpoint(task_context)
            if self._files_equal(
                left,
                right,
                left_entry,
                right_entry,
                rel_path,
                options,
                task_context,
            ):
                continue
            plan.conflicts += 1
            policy = options.conflict_policy
            if policy == "skip":
                plan.skipped += 1
                continue
            if policy == "left":
                direction = "left_to_right"
            elif policy == "right":
                direction = "right_to_left"
            elif int(left_entry.mtime) > int(right_entry.mtime):
                direction = "left_to_right"
            elif int(right_entry.mtime) > int(left_entry.mtime):
                direction = "right_to_left"
            else:
                direction = "left_to_right"
            if direction == "left_to_right":
                copy_file(
                    "left", "right", rel_path, left_entry, True
                )
            else:
                copy_file(
                    "right", "left", rel_path, right_entry, True
                )

        only_left_files = sorted(
            rel_path
            for rel_path, entry in left_entries.items()
            if entry.kind == "file" and rel_path not in right_entries
        )
        for rel_path in only_left_files:
            if rel_path in suppressed:
                continue
            self._checkpoint(task_context)
            entry = left_entries[rel_path]
            if options.delete and previous is not None:
                previous_left_entry = previous_left.get(rel_path)
                previous_right_entry = previous_right.get(rel_path)
                if (
                    previous_left_entry is not None
                    and previous_right_entry is not None
                ):
                    if _fingerprint(entry) == previous_left_entry:
                        delete_file("left", rel_path)
                    else:
                        plan.conflicts += 1
                        decision = self._modify_delete_decision(
                            "left", options.conflict_policy
                        )
                        if decision == "copy":
                            copy_file(
                                "left",
                                "right",
                                rel_path,
                                entry,
                                False,
                            )
                        elif decision == "delete":
                            delete_file("left", rel_path)
                        else:
                            plan.skipped += 1
                    continue
            copy_file("left", "right", rel_path, entry, False)

        only_right_files = sorted(
            rel_path
            for rel_path, entry in right_entries.items()
            if entry.kind == "file" and rel_path not in left_entries
        )
        for rel_path in only_right_files:
            if rel_path in suppressed:
                continue
            self._checkpoint(task_context)
            entry = right_entries[rel_path]
            if options.delete and previous is not None:
                previous_left_entry = previous_left.get(rel_path)
                previous_right_entry = previous_right.get(rel_path)
                if (
                    previous_left_entry is not None
                    and previous_right_entry is not None
                ):
                    if _fingerprint(entry) == previous_right_entry:
                        delete_file("right", rel_path)
                    else:
                        plan.conflicts += 1
                        decision = self._modify_delete_decision(
                            "right", options.conflict_policy
                        )
                        if decision == "copy":
                            copy_file(
                                "right",
                                "left",
                                rel_path,
                                entry,
                                False,
                            )
                        elif decision == "delete":
                            delete_file("right", rel_path)
                        else:
                            plan.skipped += 1
                    continue
            copy_file("right", "left", rel_path, entry, False)

        only_left_dirs = sorted(
            (
                rel_path
                for rel_path, entry in left_entries.items()
                if entry.kind == "dir" and rel_path not in right_entries
            ),
            key=lambda value: (_depth(value), value),
            reverse=True,
        )
        for rel_path in only_left_dirs:
            if rel_path in suppressed:
                continue
            self._checkpoint(task_context)
            if ("right", rel_path) in create_dir_set:
                continue
            if options.delete and previous is not None:
                previous_left_entry = previous_left.get(rel_path)
                previous_right_entry = previous_right.get(rel_path)
                if (
                    previous_left_entry is not None
                    and previous_right_entry is not None
                ):
                    delete_dir("left", rel_path)
                    continue
            add_dir("right", rel_path)

        only_right_dirs = sorted(
            (
                rel_path
                for rel_path, entry in right_entries.items()
                if entry.kind == "dir" and rel_path not in left_entries
            ),
            key=lambda value: (_depth(value), value),
            reverse=True,
        )
        for rel_path in only_right_dirs:
            if rel_path in suppressed:
                continue
            self._checkpoint(task_context)
            if ("left", rel_path) in create_dir_set:
                continue
            if options.delete and previous is not None:
                previous_left_entry = previous_left.get(rel_path)
                previous_right_entry = previous_right.get(rel_path)
                if (
                    previous_left_entry is not None
                    and previous_right_entry is not None
                ):
                    delete_dir("right", rel_path)
                    continue
            add_dir("left", rel_path)

        plan.create_dirs.sort(key=lambda item: (_depth(item[1]), item[1]))
        return plan

    @staticmethod
    def _modify_delete_decision(survivor_side, policy):
        if policy == "skip":
            return "skip"
        if policy == "newer":
            return "copy"
        if survivor_side == "left":
            return "copy" if policy == "left" else "delete"
        return "copy" if policy == "right" else "delete"

    def _files_equal(
        self,
        left_endpoint,
        right_endpoint,
        left_entry,
        right_entry,
        rel_path,
        options,
        task_context,
    ):
        self._checkpoint(task_context)
        if left_entry.size != right_entry.size:
            return False
        if options.by_content:
            return self._file_digest(
                left_endpoint, rel_path, task_context
            ) == self._file_digest(right_endpoint, rel_path, task_context)
        return int(left_entry.mtime) == int(right_entry.mtime)

    def _file_digest(self, endpoint, rel_path, task_context):
        key = (endpoint.side, rel_path)
        cached = self._digests.get(key)
        if cached is not None:
            return cached
        self._checkpoint(task_context)
        if endpoint.is_remote:
            provider = endpoint.provider()
            sink = _ChecksumSink(["sha256"])
            provider.download_stream(
                endpoint.remote_child(rel_path),
                sink,
                checkpoint=lambda: self._checkpoint(task_context),
            )
            digest = sink.hexdigests()["sha256"]
        else:
            hasher = hashlib.sha256()
            path = endpoint.local_child(rel_path)
            try:
                with open(path, "rb") as handle:
                    while True:
                        self._checkpoint(task_context)
                        chunk = handle.read(64 * 1024)
                        if not chunk:
                            break
                        hasher.update(chunk)
            except OSError as error:
                raise RemoteSyncError(
                    translation_manager.translate(
                        "RemoteSync",
                        "Could not read local file '{path}': {error}",
                    ).format(path=path, error=error)
                ) from error
            digest = hasher.hexdigest()
        self._digests[key] = digest
        return digest

    def _execute_plan(
        self,
        plan,
        endpoints,
        progress_callback,
        task_context,
        task,
    ):
        total = (
            len(plan.create_dirs)
            + len(plan.copy_files)
            + len(plan.delete_files)
            + len(plan.delete_dirs)
        )
        processed = 0

        def advance():
            nonlocal processed
            processed += 1
            percent = 100 if total <= 0 else int(processed * 100 / total)
            self._emit_progress(progress_callback, percent)

        for side, rel_path in plan.create_dirs:
            self._checkpoint(task_context)
            if task is not None:
                task.set_details(f"Creating folder: {rel_path}")
            self._make_dir(endpoints[side], rel_path, task_context)
            advance()

        for action in plan.copy_files:
            self._checkpoint(task_context)
            if task is not None:
                prefix = "Updating" if action.overwrite else "Copying"
                task.set_details(f"{prefix}: {action.rel_path}")
            self._copy_file(
                endpoints[action.source_side],
                endpoints[action.destination_side],
                action,
                task_context,
            )
            advance()

        for side, rel_path in plan.delete_files:
            self._checkpoint(task_context)
            if task is not None:
                task.set_details(f"Deleting: {rel_path}")
            self._delete_file(endpoints[side], rel_path)
            advance()

        for side, rel_path in sorted(
            plan.delete_dirs,
            key=lambda item: (_depth(item[1]), item[1]),
            reverse=True,
        ):
            self._checkpoint(task_context)
            if task is not None:
                task.set_details(f"Deleting: {rel_path}")
            self._delete_dir(endpoints[side], rel_path)
            advance()

        if total == 0:
            self._emit_progress(progress_callback, 100)

    def _make_dir(self, endpoint, rel_path, task_context):
        self._checkpoint(task_context)
        if endpoint.is_remote:
            provider = endpoint.provider()
            provider.mkdir(endpoint.remote_child(rel_path))
            return
        path = endpoint.local_child(rel_path)
        try:
            if os.path.lexists(path):
                if os.path.isdir(path) and not os.path.islink(path):
                    return
                raise RemoteSyncError(
                    translation_manager.translate(
                        "RemoteSync",
                        "A local folder already uses the name '{name}'.",
                    ).format(name=rel_path.rsplit("/", 1)[-1])
                )
            os.makedirs(path, exist_ok=False)
        except FileExistsError:
            if not os.path.isdir(path) or os.path.islink(path):
                raise
        except OSError as error:
            raise RemoteSyncError(
                translation_manager.translate(
                    "RemoteSync",
                    "Could not create local folder '{path}': {error}",
                ).format(path=path, error=error)
            ) from error

    def _copy_file(self, source, destination, action, task_context):
        self._checkpoint(task_context)
        rel_path = action.rel_path
        if not source.is_remote and not destination.is_remote:
            source_path = source.local_child(rel_path)
            destination_path = destination.local_child(rel_path)
            partial_path = _local_partial_path(destination_path)
            self._remove_local_best_effort(partial_path)
            try:
                shutil.copy2(source_path, partial_path)
                os.replace(partial_path, destination_path)
            except (OSError, shutil.Error) as error:
                self._remove_local_best_effort(partial_path)
                raise RemoteSyncError(
                    translation_manager.translate(
                        "RemoteSync",
                        "Could not copy '{path}': {error}",
                    ).format(path=rel_path, error=error)
                ) from error
            return
        if not source.is_remote and destination.is_remote:
            self._upload_file(source, destination, action, task_context)
            return
        if source.is_remote and not destination.is_remote:
            self._download_file(source, destination, action, task_context)
            return
        self._copy_remote_file(source, destination, action, task_context)

    def _upload_file(self, source, destination, action, task_context):
        provider = destination.provider()
        source_path = source.local_child(action.rel_path)
        remote_destination = destination.remote_child(action.rel_path)
        remote_partial = _remote_partial_path(remote_destination)
        self._remove_remote_best_effort(provider, remote_partial)
        try:
            provider.upload_file(
                source_path,
                remote_partial,
                checkpoint=lambda: self._checkpoint(task_context),
            )
            if action.overwrite:
                provider.remove(remote_destination)
            provider.rename(remote_partial, remote_destination)
        except (
            RemoteAuthenticationError,
            RemoteTransferCancelled,
            RemoteOperationCancelled,
        ):
            raise
        except RemoteFileSystemError:
            self._remove_remote_best_effort(provider, remote_partial)
            raise
        self._apply_remote_timestamp(
            provider, remote_destination, action.mtime
        )

    def _download_file(self, source, destination, action, task_context):
        provider = source.provider()
        remote_source = source.remote_child(action.rel_path)
        local_destination = destination.local_child(action.rel_path)
        local_partial = _local_partial_path(local_destination)
        self._remove_local_best_effort(local_partial)
        try:
            provider.download_file(
                remote_source,
                local_partial,
                checkpoint=lambda: self._checkpoint(task_context),
            )
            self._restore_local_timestamp(
                local_partial, action.mtime
            )
            os.replace(local_partial, local_destination)
        except (
            RemoteAuthenticationError,
            RemoteTransferCancelled,
            RemoteOperationCancelled,
        ):
            raise
        except (RemoteFileSystemError, OSError):
            self._remove_local_best_effort(local_partial)
            raise

    def _copy_remote_file(
        self, source, destination, action, task_context
    ):
        source_provider = source.provider()
        destination_provider = destination.provider()
        remote_source = source.remote_child(action.rel_path)
        remote_destination = destination.remote_child(action.rel_path)
        remote_partial = _remote_partial_path(remote_destination)
        self._remove_remote_best_effort(destination_provider, remote_partial)
        try:
            copy_remote_stream(
                source_provider,
                remote_source,
                destination_provider,
                remote_partial,
                checkpoint=lambda: self._checkpoint(task_context),
            )
            if action.overwrite:
                destination_provider.remove(remote_destination)
            destination_provider.rename(
                remote_partial, remote_destination
            )
        except (
            RemoteAuthenticationError,
            RemoteTransferCancelled,
            RemoteOperationCancelled,
        ):
            raise
        except RemoteFileSystemError:
            self._remove_remote_best_effort(
                destination_provider, remote_partial
            )
            raise
        self._apply_remote_timestamp(
            destination_provider, remote_destination, action.mtime
        )

    def _delete_file(self, endpoint, rel_path):
        if endpoint.is_remote:
            provider = endpoint.provider()
            provider.remove(endpoint.remote_child(rel_path), is_dir=False)
            return
        path = endpoint.local_child(rel_path)
        try:
            os.remove(path)
        except FileNotFoundError:
            return
        except OSError as error:
            raise RemoteSyncError(
                translation_manager.translate(
                    "RemoteSync",
                    "Could not delete '{path}': {error}",
                ).format(path=path, error=error)
            ) from error

    def _delete_dir(self, endpoint, rel_path):
        if endpoint.is_remote:
            provider = endpoint.provider()
            remote_path = endpoint.remote_child(rel_path)
            try:
                children = provider.listdir(remote_path)
            except (
                RemoteAuthenticationError,
                RemoteTransferCancelled,
                RemoteOperationCancelled,
            ):
                raise
            except RemoteFileSystemError as error:
                logging.info(
                    "Remote folder kept during synchronization: %s (%s)",
                    rel_path,
                    error,
                )
                return
            if children:
                logging.info(
                    "Remote folder kept during synchronization because it is not empty: %s",
                    rel_path,
                )
                return
            try:
                provider.remove(remote_path, is_dir=True)
            except (
                RemoteAuthenticationError,
                RemoteTransferCancelled,
                RemoteOperationCancelled,
            ):
                raise
            except RemoteFileSystemError as error:
                logging.info(
                    "Remote folder kept during synchronization: %s (%s)",
                    rel_path,
                    error,
                )
            return
        path = endpoint.local_child(rel_path)
        try:
            os.rmdir(path)
        except OSError as error:
            if error.errno in (
                errno.ENOTEMPTY,
                errno.EEXIST,
                errno.ENOENT,
            ):
                logging.info(
                    "Local folder kept during synchronization: %s (%s)",
                    path,
                    error,
                )
                return
            raise RemoteSyncError(
                translation_manager.translate(
                    "RemoteSync",
                    "Could not delete folder '{path}': {error}",
                ).format(path=path, error=error)
            ) from error

    @staticmethod
    def _restore_local_timestamp(path, epoch):
        if not epoch:
            return
        try:
            os.utime(path, (epoch, epoch))
        except OSError as error:
            logging.warning(
                "Could not set the modification date of %s: %s", path, error
            )

    @staticmethod
    def _apply_remote_timestamp(provider, path, epoch):
        if not epoch:
            return
        try:
            provider.set_modified_time(path, epoch)
        except RemoteAuthenticationError:
            raise
        except RemoteFileSystemError as error:
            logging.warning(
                "Could not set the modification date of %s: %s", path, error
            )

    @staticmethod
    def _remove_local_best_effort(path):
        try:
            os.remove(path)
        except OSError:
            pass

    @staticmethod
    def _remove_remote_best_effort(provider, path):
        try:
            provider.remove(path, is_dir=False)
        except (
            RemoteAuthenticationError,
            RemoteTransferCancelled,
            RemoteOperationCancelled,
        ):
            raise
        except RemoteFileSystemError:
            pass

    @staticmethod
    def _emit_progress(callback, percent):
        if callback is None:
            return
        emitter = getattr(callback, "emit", None)
        if callable(emitter):
            emitter(percent)
            return
        if callable(callback):
            callback(percent)

    @staticmethod
    def _checkpoint(task_context):
        if task_context is None:
            return
        if task_context.is_cancelled:
            raise RemoteTransferCancelled(
                translation_manager.translate(
                    "RemoteSync", "Synchronization cancelled."
                )
            )
        task_context.wait_if_paused()
        if task_context.is_cancelled:
            raise RemoteTransferCancelled(
                translation_manager.translate(
                    "RemoteSync", "Synchronization cancelled."
                )
            )

    def _close_targets(self):
        if self._session_manager is None:
            return
        for scheme, profile in list(self._providers):
            self._session_manager.close(scheme, profile)
        self._providers.clear()


__all__ = ["RemoteSyncError", "SyncEngine", "_parse_options"]
