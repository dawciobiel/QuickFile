# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Remote tree search operations and their option parsing helpers.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import fnmatch
import posixpath

from app.plugin_system.api import Capability, supports_capability
from app.remote.operation_support import RemoteOperationError
from app.remote.paths import (
    RemotePathError,
    build_remote_path,
    is_remote_path,
    normalize_remote_path,
    parse_remote_path,
)
from app.translation_manager import translation_manager


class SearchOperationsMixin:
    """Implements the ``search`` remote operation."""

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

        raw_pattern = self._search_pattern(task.options.get("file_name"))
        case_sensitive = bool(
            task.options.get(
                "file_name_case_sensitive",
                task.options.get("case_sensitive", False),
            )
        )
        pattern = raw_pattern if case_sensitive else raw_pattern.casefold()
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

        found = None
        search_method = getattr(provider, "search", None)
        if (
            supports_capability(provider, Capability.REMOTE_SEARCH)
            and callable(search_method)
        ):
            found = self._provider_search(
                task,
                task_context,
                parsed,
                provider,
                search_method,
                raw_pattern,
                pattern,
                case_sensitive,
                extensions,
                extension_case_sensitive,
                include_hidden,
                excluded,
            )
        if found is None:
            found = self._scan_search(
                task,
                task_context,
                parsed,
                provider,
                pattern,
                case_sensitive,
                extensions,
                extension_case_sensitive,
                include_hidden,
                excluded,
            )

        if progress_callback is not None:
            progress_callback(100)
        return {
            "action": "search",
            "path": str(parsed),
            "count": found,
        }

    def _provider_search(
        self,
        task,
        task_context,
        parsed,
        provider,
        search_method,
        raw_pattern,
        pattern,
        case_sensitive,
        extensions,
        extension_case_sensitive,
        include_hidden,
        excluded,
    ):
        options = {
            "file_name": raw_pattern,
            "case_sensitive": case_sensitive,
            "extensions": list(extensions),
            "extension_case_sensitive": extension_case_sensitive,
            "include_hidden": include_hidden,
            "exclude_paths": sorted(excluded),
        }
        results = search_method(
            parsed.path,
            options,
            checkpoint=lambda: self._checkpoint(task_context),
        )
        entries = list(results or ())
        found = 0
        seen = set()
        task.set_details(str(parsed))
        for entry in entries:
            self._checkpoint(task_context)
            name = getattr(entry, "name", "")
            if not isinstance(name, str) or not name:
                continue
            if not include_hidden and name.startswith("."):
                continue
            if getattr(entry, "is_dir", False):
                continue
            path = normalize_remote_path(getattr(entry, "path", ""))
            if not self._search_path_under(parsed.path, path):
                continue
            if not self._search_entry_matches(
                name,
                path,
                pattern,
                case_sensitive,
                extensions,
                extension_case_sensitive,
                excluded,
            ):
                continue
            if path in seen:
                continue
            seen.add(path)
            found += 1
            emit = getattr(task, "emit_data_event", None)
            if callable(emit):
                emit(
                    "item_found",
                    {
                        "path": build_remote_path(
                            parsed.scheme, parsed.profile, path
                        )
                    },
                )
        return found

    def _scan_search(
        self,
        task,
        task_context,
        parsed,
        provider,
        pattern,
        case_sensitive,
        extensions,
        extension_case_sensitive,
        include_hidden,
        excluded,
    ):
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
                if entry.is_dir:
                    if self._search_path_excluded(path, excluded):
                        continue
                    if not entry.is_symlink and path not in visited:
                        visited.add(path)
                        pending.append(path)
                    continue
                if not self._search_entry_matches(
                    name,
                    path,
                    pattern,
                    case_sensitive,
                    extensions,
                    extension_case_sensitive,
                    excluded,
                ):
                    continue
                url = build_remote_path(
                    parsed.scheme, parsed.profile, path
                )
                found += 1
                emit = getattr(task, "emit_data_event", None)
                if callable(emit):
                    emit("item_found", {"path": url})
        return found

    def _search_entry_matches(
        self,
        name,
        path,
        pattern,
        case_sensitive,
        extensions,
        extension_case_sensitive,
        excluded,
    ):
        if self._search_path_excluded(path, excluded):
            return False
        if not self._search_name_matches(name, pattern, case_sensitive):
            return False
        return self._search_extension_matches(
            name, extensions, extension_case_sensitive
        )

    @staticmethod
    def _search_path_under(start, path):
        if not path or path == "/":
            return False
        if start == "/":
            return True
        return path.startswith(start.rstrip("/") + "/")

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
