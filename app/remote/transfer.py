# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Downloads and uploads between browser panels and a remote server.

The transfer manager is the host half of the remote file system contract: it
walks local or remote trees, creates the missing directories, skips or
overwrites colliding files according to the user's choice, and streams each
file through the provider. The provider only transfers one file at a time.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import logging
import os
import posixpath
import threading
import time
import uuid
from dataclasses import dataclass

from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteEntry,
    RemoteFileSystemError,
    RemoteTransferCancelled,
)
from app.remote.paths import parse_remote_path
from app.translation_manager import translation_manager


class RemoteTransferError(RuntimeError):
    """A transfer cannot be planned or completed."""


@dataclass(frozen=True)
class _FilePlan:
    source: str
    destination: str
    size: int
    download: bool
    remote_url: str
    remote_path: str


class _ProgressTracker:
    """Converts chunk callbacks into task percentages and speed."""

    def __init__(self, total, progress_callback, checkpoint, speed_limit=0):
        self.total = max(0, int(total))
        self._progress_callback = progress_callback
        self._checkpoint = checkpoint
        self._speed_limit = max(0, int(speed_limit or 0))
        self._done = 0
        self._started = time.monotonic()
        self._last_emit = 0.0

    def check(self):
        self._checkpoint()

    def advance(self, chunk_size):
        self._done += max(0, int(chunk_size))
        if self._speed_limit:
            self._throttle()
        now = time.monotonic()
        if now - self._last_emit < 0.1 and self._done < self.total:
            return
        self._emit(now)

    def finish(self):
        self.advance(0)

    def _emit(self, now):
        if self._progress_callback is None:
            return
        percentage = 100 if self.total <= 0 else int(
            self._done * 100 / self.total
        )
        speed = self._done / max(0.001, now - self._started)
        self._progress_callback((percentage, percentage, speed))
        self._last_emit = now

    def _throttle(self):
        while True:
            target = self._started + self._done / self._speed_limit
            remaining = target - time.monotonic()
            if remaining <= 0:
                return
            self._checkpoint()
            time.sleep(min(remaining, 0.05))


class RemoteTransferManager:
    def __init__(self, session_manager):
        self._session_manager = session_manager
        self._providers = {}
        self._listings = {}
        self._known_dirs = set()
        self._lock = threading.Lock()

    def transfer(self, task, progress_callback=None, task_context=None):
        """Runs one queued transfer; called from the background thread pool."""
        with self._lock:
            return self._transfer_locked(
                task, progress_callback, task_context
            )

    def _transfer_locked(self, task, progress_callback, task_context):
        direction = task.options.get("direction")
        overwrite = bool(task.options.get("overwrite", False))
        speed_limit = task.options.get("speed_limit_bytes_per_second", 0)

        try:
            if direction == "download":
                files, directories = self._plan_download(
                    task.source_paths, task.destination_path, overwrite
                )
            elif direction == "upload":
                files, directories = self._plan_upload(
                    task.source_paths, task.destination_path, overwrite
                )
            else:
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer", "Unknown transfer direction: {direction}"
                    ).format(direction=direction)
                )

            total = sum(item.size for item in files)
            tracker = _ProgressTracker(
                total,
                progress_callback,
                lambda: self._checkpoint(task_context),
                speed_limit,
            )
            remote_provider = (
                self._provider_for(task.destination_path)
                if direction == "upload"
                else None
            )
            for directory in directories:
                tracker.check()
                if direction == "download":
                    os.makedirs(directory, exist_ok=True)
                else:
                    self._ensure_remote_dir(remote_provider, directory)

            for index, item in enumerate(files, start=1):
                tracker.check()
                if task is not None:
                    name = (
                        posixpath.basename(item.remote_path)
                        if item.download
                        else os.path.basename(item.source)
                    )
                    task.set_details(f"{index}/{len(files)} {name}")
                self._transfer_file(task_context, tracker, item)
            tracker.finish()
        except RemoteAuthenticationError:
            self._close_targets()
            raise
        except RemoteTransferCancelled:
            raise
        except RemoteFileSystemError as error:
            self._close_targets()
            raise RemoteTransferError(str(error)) from error
        finally:
            self._providers.clear()
            self._listings.clear()
            self._known_dirs.clear()

        return {"files": len(files), "bytes": total}

    def _transfer_file(self, task_context, tracker, item: _FilePlan):
        provider = self._provider_for(item.remote_url)

        def checkpoint():
            self._checkpoint(task_context)

        progress = tracker.advance

        if item.download:
            directory = os.path.dirname(item.destination)
            temp_path = os.path.join(
                directory, f".{os.path.basename(item.destination)}.qfpart-{uuid.uuid4().hex}"
            )
            try:
                provider.download_file(
                    item.remote_path,
                    temp_path,
                    progress=progress,
                    checkpoint=checkpoint,
                )
                os.replace(temp_path, item.destination)
            except Exception:
                self._remove_local(temp_path)
                raise
            return

        temp_path = f"{item.destination}.qfpart-{uuid.uuid4().hex}"
        try:
            provider.upload_file(
                item.source,
                temp_path,
                progress=progress,
                checkpoint=checkpoint,
            )
            if self._remote_entry(provider, item.destination) is not None:
                provider.remove(item.destination)
            provider.rename(temp_path, item.destination)
            self._forget_listing(provider, posixpath.dirname(item.destination))
        except Exception:
            self._remove_remote(provider, temp_path)
            raise

    def _plan_download(self, remote_urls, local_dir, overwrite):
        if not local_dir or not os.path.isdir(local_dir):
            raise RemoteTransferError(
                translation_manager.translate(
                    "RemoteTransfer", "The download destination is not a folder."
                )
            )

        files = []
        directories = []
        for url in remote_urls:
            parsed = parse_remote_path(url)
            if parsed is None or parsed.profile == "":
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer", "Invalid remote location: {path}"
                    ).format(path=url)
                )

            provider = self._provider_for(url)
            if parsed.path == "/":
                target = local_dir
                self._walk_download(
                    provider, "/", target, files, directories, overwrite, url
                )
                continue

            parent, name = posixpath.split(parsed.path)
            entry = self._remote_entry_for(provider, parent, name)
            if entry is None:
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer", "Remote entry not found: {path}"
                    ).format(path=url)
                )

            target = os.path.join(local_dir, name)
            if entry.is_dir:
                if os.path.lexists(target) and not os.path.isdir(target):
                    raise RemoteTransferError(
                        translation_manager.translate(
                            "RemoteTransfer",
                            "A local file already uses the name '{name}'.",
                        ).format(name=name)
                    )
                directories.append(target)
                self._walk_download(
                    provider, parsed.path, target, files, directories, overwrite,
                    url,
                )
            else:
                if os.path.isdir(target):
                    raise RemoteTransferError(
                        translation_manager.translate(
                            "RemoteTransfer",
                            "A local folder already uses the name '{name}'.",
                        ).format(name=name)
                    )
                if not overwrite and os.path.lexists(target):
                    continue
                files.append(
                    _FilePlan(url, target, entry.size, True, url, parsed.path)
                )

        return files, list(dict.fromkeys(directories))

    def _walk_download(
        self, provider, remote_path, local_path, files, directories, overwrite,
        remote_url,
    ):
        for entry in self._entries(provider, remote_path):
            if (
                entry.name in ("", ".", "..")
                or "/" in entry.name
                or "\\" in entry.name
            ):
                # A server-supplied name cannot choose the local path.
                logging.warning("Skipping unsafe remote name: %r", entry.name)
                continue
            target = os.path.join(local_path, entry.name)
            if entry.is_dir:
                if os.path.lexists(target) and not os.path.isdir(target):
                    raise RemoteTransferError(
                        translation_manager.translate(
                            "RemoteTransfer",
                            "A local file already uses the name '{name}'.",
                        ).format(name=entry.name)
                    )
                directories.append(target)
                self._walk_download(
                    provider, entry.path, target, files, directories, overwrite,
                    remote_url,
                )
                continue

            if os.path.isdir(target):
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer",
                        "A local folder already uses the name '{name}'.",
                    ).format(name=entry.name)
                )
            if not overwrite and os.path.lexists(target):
                continue
            files.append(
                _FilePlan(
                    entry.path,
                    target,
                    entry.size,
                    True,
                    remote_url,
                    entry.path,
                )
            )

    def _plan_upload(self, local_paths, remote_url, overwrite):
        parsed = parse_remote_path(remote_url)
        if parsed is None:
            raise RemoteTransferError(
                translation_manager.translate(
                    "RemoteTransfer", "Invalid remote location: {path}"
                ).format(path=remote_url)
            )

        provider = self._provider_for(remote_url)
        remote_dir = parsed.path
        try:
            self._entries(provider, remote_dir)
        except RemoteAuthenticationError:
            # Let the task fail as an authentication error so the session is
            # evicted and the next refresh asks for the password again.
            raise
        except RemoteFileSystemError as error:
            raise RemoteTransferError(str(error)) from error

        files = []
        directories = []
        for path in local_paths:
            if not os.path.exists(path) and not os.path.islink(path):
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer", "Local entry not found: {path}"
                    ).format(path=path)
                )

            name = os.path.basename(os.path.normpath(path))
            if not name:
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer", "Cannot upload this local path: {path}"
                    ).format(path=path)
                )
            target = posixpath.join(remote_dir, name)

            if os.path.isdir(path) and not os.path.islink(path):
                self._plan_upload_dir(
                    provider, path, target, files, directories, overwrite,
                    remote_url,
                )
            elif os.path.islink(path) and os.path.isdir(path):
                logging.info("Skipping symlinked directory %s", path)
            else:
                self._plan_upload_file(
                    provider, path, target, files, overwrite, remote_url
                )

        return files, directories

    def _plan_upload_dir(
        self, provider, local_path, remote_path, files, directories, overwrite,
        remote_url,
    ):
        existing = self._remote_entry(provider, remote_path)
        if existing is not None and not existing.is_dir:
            raise RemoteTransferError(
                translation_manager.translate(
                    "RemoteTransfer",
                    "A remote file already uses the name '{name}'.",
                ).format(name=posixpath.basename(remote_path))
            )
        if existing is None:
            directories.append(remote_path)
            self._known_dirs.add(remote_path)

        for name in sorted(os.listdir(local_path)):
            source = os.path.join(local_path, name)
            target = posixpath.join(remote_path, name)
            if os.path.isdir(source) and not os.path.islink(source):
                self._plan_upload_dir(
                    provider, source, target, files, directories, overwrite,
                    remote_url,
                )
            elif os.path.islink(source) and os.path.isdir(source):
                logging.info("Skipping symlinked directory %s", source)
            else:
                self._plan_upload_file(
                    provider, source, target, files, overwrite, remote_url
                )

    def _plan_upload_file(
        self, provider, local_path, remote_path, files, overwrite, remote_url
    ):
        existing = self._remote_entry(provider, remote_path)
        if existing is not None:
            if existing.is_dir:
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer",
                        "A remote folder already uses the name '{name}'.",
                    ).format(name=posixpath.basename(remote_path))
                )
            if not overwrite:
                return
        files.append(
            _FilePlan(
                local_path,
                remote_path,
                os.path.getsize(local_path),
                False,
                remote_url,
                remote_path,
            )
        )

    def _ensure_remote_dir(self, provider, path):
        if path in ("", "/"):
            return
        if self._remote_entry(provider, path) is not None:
            return
        provider.mkdir(path)
        self._known_dirs.add(path)
        self._forget_listing(provider, posixpath.dirname(path))

    def _remote_entry_for(self, provider, parent, name):
        if parent in self._known_dirs:
            return None
        for entry in self._entries(provider, parent or "/"):
            if entry.name == name:
                return entry
        return None

    def _remote_entry(self, provider, path):
        if path in ("", "/"):
            return RemoteEntry(
                name="/", path="/", is_dir=True
            )
        parent, name = posixpath.split(path)
        if parent in self._known_dirs:
            return None
        for entry in self._entries(provider, parent or "/"):
            if entry.name == name:
                return entry
        return None

    def _entries(self, provider, path):
        path = path or "/"
        key = (provider, path)
        if key not in self._listings:
            self._listings[key] = list(provider.listdir(path))
        return self._listings[key]

    def _forget_listing(self, provider, path):
        self._listings.pop((provider, path or "/"), None)

    def _provider_for(self, remote_url):
        parsed = parse_remote_path(remote_url)
        if parsed is None:
            raise RemoteTransferError(
                translation_manager.translate(
                    "RemoteTransfer", "Invalid remote location: {path}"
                ).format(path=remote_url)
            )
        key = (parsed.scheme, parsed.profile.casefold())
        provider = self._providers.get(key)
        if provider is None:
            provider = self._session_manager.get(parsed.scheme, parsed.profile)
            if provider is None:
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer",
                        "Connection '{profile}' is not open.",
                    ).format(profile=parsed.profile)
                )
            self._providers[key] = provider
        return provider

    @staticmethod
    def _checkpoint(task_context):
        if task_context is None:
            return
        if task_context.is_cancelled:
            raise RemoteTransferCancelled(
                translation_manager.translate(
                    "RemoteTransfer", "Transfer cancelled."
                )
            )
        task_context.wait_if_paused()
        if task_context.is_cancelled:
            raise RemoteTransferCancelled(
                translation_manager.translate(
                    "RemoteTransfer", "Transfer cancelled."
                )
            )

    def _close_targets(self):
        for scheme, profile in list(self._providers):
            self._session_manager.close(scheme, profile)
        self._providers.clear()

    @staticmethod
    def _remove_local(path):
        try:
            os.remove(path)
        except OSError:
            pass

    def _remove_remote(self, provider, remote_path):
        try:
            provider.remove(remote_path)
        except Exception as error:  # noqa: BLE001 - cleanup must not mask the error
            logging.warning("Could not remove temporary remote file: %s", error)
