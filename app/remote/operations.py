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

import posixpath
import threading

from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteFileSystemError,
    RemoteOperationCancelled,
)
from app.remote.paths import parse_remote_path
from app.translation_manager import translation_manager


class RemoteOperationError(RuntimeError):
    """A remote mutation cannot be planned or completed."""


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
