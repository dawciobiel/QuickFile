# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Streaming checksum operations for remote files.

This module owns checksum validation, the streamed checksum sink and the
optional ``<name>.checksum`` upload next to the source file.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import hashlib
import io
import posixpath
import zlib

from app.checksum_files import format_checksum_content
from app.plugin_system.api import (
    Capability,
    RemoteOperationCancelled,
    supports_capability,
)
from app.remote.operation_support import RemoteOperationError
from app.remote.paths import build_remote_path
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


class ChecksumOperationsMixin:
    """Implements the ``calculate_checksum`` remote operation."""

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

        def report_progress():
            nonlocal last_percent
            if progress_callback is None or total_size <= 0:
                return
            percent = min(99, int(processed * 100 / total_size))
            if percent != last_percent:
                last_percent = percent
                progress_callback(percent)

        try:
            for index, (parsed, provider, name, size) in enumerate(
                plan, start=1
            ):
                self._checkpoint(task_context)
                task.set_details(f"{index}/{len(plan)} {name}")
                parent, _ = posixpath.split(parsed.path)
                metadata = self._provider_checksums(
                    provider,
                    parsed.path,
                    algorithms,
                    task_context,
                )
                if len(metadata) == len(algorithms):
                    processed += max(0, int(size or 0))
                    report_progress()
                    self._checkpoint(task_context)
                    digests = {
                        algorithm: metadata[algorithm]
                        for algorithm in algorithms
                    }
                else:
                    missing = [
                        algorithm
                        for algorithm in algorithms
                        if algorithm not in metadata
                    ]
                    sink = _ChecksumSink(missing)

                    def on_chunk(count):
                        nonlocal processed
                        processed += max(0, int(count or 0))
                        report_progress()

                    provider.download_stream(
                        parsed.path,
                        sink,
                        progress=(
                            on_chunk
                            if progress_callback is not None
                            else None
                        ),
                        checkpoint=lambda: self._checkpoint(task_context),
                    )
                    self._checkpoint(task_context)
                    streamed = sink.hexdigests()
                    digests = {
                        algorithm: (
                            metadata[algorithm]
                            if algorithm in metadata
                            else streamed[algorithm]
                        )
                        for algorithm in algorithms
                    }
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

    def _provider_checksums(self, provider, path, algorithms, task_context):
        if not supports_capability(provider, Capability.REMOTE_CHECKSUM):
            return {}
        checker = getattr(provider, "checksums", None)
        if not callable(checker):
            return {}
        self._checkpoint(task_context)
        raw = checker(path, list(algorithms))
        if not isinstance(raw, dict):
            return {}
        wanted = set(algorithms)
        metadata = {}
        for key, value in raw.items():
            if not isinstance(key, str) or not isinstance(value, str):
                continue
            name = key.strip().lower().replace("-", "")
            if name not in wanted:
                continue
            text = value.strip().lower()
            if text:
                metadata[name] = text
        return metadata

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
