# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Downloads, uploads and remote-to-remote copies between browser panels.

The transfer manager is the host half of the remote file system contract: it
walks local or remote trees, creates the missing directories, skips or
overwrites colliding files according to the user's choice, and streams each
file through the provider. Remote-to-remote transfers stream through a bounded
in-memory pipe and never touch the local disk. The provider only transfers one
file at a time.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import logging
import os
import posixpath
import threading
import time
from dataclasses import dataclass

from app.plugin_system.api import (
    Capability,
    RemoteAuthenticationError,
    RemoteEntry,
    RemoteFileSystemError,
    RemoteTransferCancelled,
    RemoteUploadSession,
    supports_capability,
)
from app.remote.paths import parse_remote_path
from app.remote.streaming import copy_remote_stream
from app.translation_manager import translation_manager


class RemoteTransferError(RuntimeError):
    """A transfer cannot be planned or completed."""


@dataclass(frozen=True)
class _FilePlan:
    source_path: str
    destination_path: str
    size: int
    direction: str
    source_url: str = ""
    destination_url: str = ""
    modified_epoch: float = 0.0
    is_symlink: bool = False
    link_target: str = ""


def _local_mtime(path):
    try:
        return max(0.0, float(os.path.getmtime(path)))
    except OSError:
        return 0.0


def _local_partial_path(destination):
    """Stable hidden partial name next to the local destination."""
    return os.path.join(
        os.path.dirname(destination),
        f".{os.path.basename(destination)}.qfpart",
    )


def _remote_partial_path(destination):
    """Stable partial name next to the remote destination."""
    return f"{destination}.qfpart"


class _ProgressTracker:
    """Converts chunk callbacks into task percentages and speed."""

    def __init__(self, total, progress_callback, checkpoint, speed_limit=0):
        self.total = max(0, int(total))
        self._progress_callback = progress_callback
        self._checkpoint = checkpoint
        self._speed_limit = max(0, int(speed_limit or 0))
        self._done = 0
        self._resumed = 0
        self._started = time.monotonic()
        self._last_emit = 0.0

    def check(self):
        self._checkpoint()

    def resume(self, offset):
        """Counts bytes already present in a resumed partial file."""
        offset = max(0, int(offset or 0))
        self._done += offset
        self._resumed += offset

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
        transferred = max(0, self._done - self._resumed)
        speed = transferred / max(0.001, now - self._started)
        self._progress_callback((percentage, percentage, speed))
        self._last_emit = now

    def _throttle(self):
        while True:
            target = self._started + (
                max(0, self._done - self._resumed) / self._speed_limit
            )
            remaining = target - time.monotonic()
            if remaining <= 0:
                return
            self._checkpoint()
            time.sleep(min(remaining, 0.05))


class RemoteTransferManager:
    def __init__(self, session_manager, state_store=None):
        self._session_manager = session_manager
        self._state_store = state_store
        self._providers = {}
        self._listings = {}
        self._known_dirs = set()
        self._lock = threading.Lock()

    @property
    def state_store(self):
        return self._state_store

    def transfer(self, task, progress_callback=None, task_context=None):
        """Runs one queued transfer; called from the background thread pool."""
        with self._lock:
            return self._transfer_locked(
                task, progress_callback, task_context
            )

    def _transfer_locked(self, task, progress_callback, task_context):
        direction = task.options.get("direction")
        overwrite = bool(task.options.get("overwrite", False))
        move = bool(task.options.get("move", False))
        preserve_timestamp = bool(
            task.options.get("preserve_timestamp", True)
        )
        speed_limit = task.options.get("speed_limit_bytes_per_second", 0)

        try:
            if direction == "download":
                files, directories, source_dirs = self._plan_download(
                    task.source_paths, task.destination_path, overwrite, move
                )
            elif direction == "upload":
                files, directories, source_dirs = self._plan_upload(
                    task.source_paths, task.destination_path, overwrite, move
                )
                if self._state_store is not None:
                    self._save_task_record(task)
            elif direction == "remote":
                files, directories, source_dirs = self._plan_remote_copy(
                    task.source_paths, task.destination_path, overwrite, move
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
                if direction in ("upload", "remote")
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
                        os.path.basename(item.source_path)
                        if item.direction == "upload"
                        else posixpath.basename(item.source_path)
                    )
                    task.set_details(f"{index}/{len(files)} {name}")
                self._transfer_file(
                    task_context,
                    tracker,
                    item,
                    preserve_timestamp,
                    task=task,
                )
            tracker.finish()
            if direction == "upload" and self._state_store is not None:
                self._forget_task_state(task)

            removed = 0
            if move:
                removed = self._remove_moved_sources(
                    direction, files, source_dirs, task, task_context
                )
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

        result = {"files": len(files), "bytes": total}
        if move:
            result["removed"] = removed
        return result

    def _transfer_file(
        self,
        task_context,
        tracker,
        item: _FilePlan,
        preserve_timestamp=True,
        task=None,
    ):
        if item.is_symlink:
            self._transfer_symlink(task_context, item)
            return

        def checkpoint():
            self._checkpoint(task_context)

        written = [0]

        def progress(count):
            written[0] += int(count)
            tracker.advance(count)

        if item.direction == "download":
            provider = self._provider_for(item.source_url)
            partial_path = _local_partial_path(item.destination_path)
            offset = 0
            try:
                if os.path.isfile(partial_path):
                    existing = os.path.getsize(partial_path)
                    if 0 < existing < item.size:
                        offset = existing
            except OSError:
                offset = 0
            if offset:
                tracker.resume(offset)
            else:
                self._remove_local(partial_path)
            options = {"progress": progress, "checkpoint": checkpoint}
            if offset:
                options["offset"] = offset
            try:
                provider.download_file(
                    item.source_path, partial_path, **options
                )
                self._restore_local_timestamp(
                    partial_path, item.modified_epoch, preserve_timestamp
                )
                os.replace(partial_path, item.destination_path)
            except Exception:
                if offset == 0 and written[0] == 0:
                    self._remove_local(partial_path)
                raise
            return

        provider = self._provider_for(item.destination_url)
        partial_path = _remote_partial_path(item.destination_path)
        offset = 0
        existing = self._remote_entry(provider, partial_path)
        if existing is not None and existing.is_symlink:
            # Never resume an upload into a pre-existing symbolic link.
            provider.remove(partial_path)
            self._forget_listing(provider, posixpath.dirname(partial_path))
            existing = None
        if existing is not None:
            if existing.is_dir:
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer",
                        "A remote folder already uses the name '{name}'.",
                    ).format(name=posixpath.basename(partial_path))
                )
            if 0 < existing.size < item.size:
                offset = existing.size
        if offset:
            tracker.resume(offset)
        options = {"progress": progress, "checkpoint": checkpoint}
        if offset:
            options["offset"] = offset
        upload_session = None
        if (
            item.direction == "upload"
            and supports_capability(
                provider, Capability.REMOTE_RESUMABLE_UPLOAD
            )
        ):
            upload_session = self._load_upload_session(
                task, item, partial_path
            )
            if upload_session is None:
                upload_session = RemoteUploadSession(
                    metadata={"total": max(0, int(item.size or 0))}
                )
            if upload_session is not None:
                session_checkpoint = checkpoint
                session_progress = progress

                def persist_session():
                    self._persist_upload_session(
                        task, item, upload_session, partial_path
                    )

                def checkpoint_with_session():
                    persist_session()
                    session_checkpoint()

                def progress_with_session(count):
                    session_progress(count)
                    persist_session()

                options["session"] = upload_session
                options["progress"] = progress_with_session
                options["checkpoint"] = checkpoint_with_session
        try:
            if item.direction == "upload":
                provider.upload_file(
                    item.source_path, partial_path, **options
                )
            else:
                source_provider = self._provider_for(item.source_url)
                copy_remote_stream(
                    source_provider,
                    item.source_path,
                    provider,
                    partial_path,
                    progress=progress,
                    checkpoint=checkpoint,
                    offset=offset,
                )
            if (
                self._remote_entry(provider, item.destination_path)
                is not None
            ):
                provider.remove(item.destination_path)
            provider.rename(partial_path, item.destination_path)
            if item.direction == "upload" and upload_session is not None:
                self._remove_upload_state(task, item)
            self._forget_listing(
                provider, posixpath.dirname(item.destination_path)
            )
            self._apply_remote_timestamp(
                provider, item.destination_path, item.modified_epoch,
                preserve_timestamp,
            )
        except Exception:
            if offset == 0 and written[0] == 0:
                self._remove_remote(provider, partial_path)
            raise

    def _transfer_symlink(self, task_context, item: _FilePlan):
        """Creates a link itself instead of following it to its target."""
        self._checkpoint(task_context)
        if item.direction == "download":
            destination = item.destination_path
            if os.path.lexists(destination):
                if os.path.isdir(destination) and not os.path.islink(destination):
                    raise RemoteTransferError(
                        translation_manager.translate(
                            "RemoteTransfer",
                            "A local folder already uses the name '{name}'.",
                        ).format(name=os.path.basename(destination))
                    )
                os.remove(destination)
            os.symlink(item.link_target, destination)
            return

        provider = self._provider_for(item.destination_url)
        destination = item.destination_path
        existing = self._remote_entry(provider, destination)
        if existing is not None:
            if existing.is_dir and not existing.is_symlink:
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer",
                        "A remote folder already uses the name '{name}'.",
                    ).format(name=posixpath.basename(destination))
                )
            provider.remove(destination)
            self._forget_listing(provider, posixpath.dirname(destination))
        provider.create_symlink(destination, item.link_target)
        self._forget_listing(provider, posixpath.dirname(destination))

    @staticmethod
    def _restore_local_timestamp(path, epoch, enabled):
        if not enabled or not epoch:
            return
        try:
            os.utime(path, (epoch, epoch))
        except OSError as error:
            logging.warning(
                "Could not set the modification date of %s: %s", path, error
            )

    @staticmethod
    def _apply_remote_timestamp(provider, path, epoch, enabled):
        if not enabled or not epoch:
            return
        try:
            provider.set_modified_time(path, epoch)
        except RemoteAuthenticationError:
            raise
        except RemoteFileSystemError as error:
            logging.warning(
                "Could not set the modification date of %s: %s", path, error
            )

    def _plan_download(self, remote_urls, local_dir, overwrite, move=False):
        if not local_dir or not os.path.isdir(local_dir):
            raise RemoteTransferError(
                translation_manager.translate(
                    "RemoteTransfer", "The download destination is not a folder."
                )
            )

        files = []
        directories = []
        source_dirs = []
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
                if move:
                    raise RemoteTransferError(
                        translation_manager.translate(
                            "RemoteTransfer",
                            "The remote root cannot be moved.",
                        )
                    )
                target = local_dir
                self._walk_download(
                    provider, "/", target, files, directories, source_dirs,
                    overwrite, url,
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
            if entry.is_symlink:
                self._plan_download_symlink(
                    parsed.path,
                    target,
                    name,
                    entry.link_target,
                    files,
                    overwrite,
                    url,
                    entry.modified_epoch,
                )
                continue
            if entry.is_dir:
                if os.path.lexists(target) and not os.path.isdir(target):
                    raise RemoteTransferError(
                        translation_manager.translate(
                            "RemoteTransfer",
                            "A local file already uses the name '{name}'.",
                        ).format(name=name)
                    )
                directories.append(target)
                source_dirs.append((url, parsed.path))
                self._walk_download(
                    provider, parsed.path, target, files, directories,
                    source_dirs, overwrite, url,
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
                    _FilePlan(
                        parsed.path,
                        target,
                        entry.size,
                        "download",
                        url,
                        "",
                        entry.modified_epoch,
                    )
                )

        return files, list(dict.fromkeys(directories)), source_dirs

    def _plan_download_symlink(
        self,
        remote_path,
        local_path,
        name,
        link_target,
        files,
        overwrite,
        remote_url,
        modified_epoch=0.0,
    ):
        if not link_target:
            logging.warning(
                "Skipping remote symbolic link without a target: %s",
                remote_path,
            )
            return
        if os.path.isdir(local_path) and not os.path.islink(local_path):
            raise RemoteTransferError(
                translation_manager.translate(
                    "RemoteTransfer",
                    "A local folder already uses the name '{name}'.",
                ).format(name=name)
            )
        if not overwrite and os.path.lexists(local_path):
            return
        files.append(
            _FilePlan(
                remote_path,
                local_path,
                0,
                "download",
                remote_url,
                "",
                modified_epoch,
                is_symlink=True,
                link_target=link_target,
            )
        )

    def _walk_download(
        self, provider, remote_path, local_path, files, directories, source_dirs,
        overwrite, remote_url,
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
            if entry.is_symlink:
                self._plan_download_symlink(
                    entry.path,
                    target,
                    entry.name,
                    entry.link_target,
                    files,
                    overwrite,
                    remote_url,
                    entry.modified_epoch,
                )
                continue
            if entry.is_dir:
                if os.path.lexists(target) and not os.path.isdir(target):
                    raise RemoteTransferError(
                        translation_manager.translate(
                            "RemoteTransfer",
                            "A local file already uses the name '{name}'.",
                        ).format(name=entry.name)
                    )
                directories.append(target)
                source_dirs.append((remote_url, entry.path))
                self._walk_download(
                    provider, entry.path, target, files, directories,
                    source_dirs, overwrite, remote_url,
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
                    "download",
                    remote_url,
                    "",
                    entry.modified_epoch,
                )
            )

    def _plan_upload(self, local_paths, remote_url, overwrite, move=False):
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
        source_dirs = []
        for path in local_paths:
            if not os.path.exists(path) and not os.path.islink(path):
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer", "Local entry not found: {path}"
                    ).format(path=path)
                )

            absolute = os.path.abspath(path)
            if move and os.path.dirname(os.path.normpath(absolute)) == os.path.normpath(
                absolute
            ):
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer",
                        "The filesystem root cannot be moved.",
                    )
                )

            name = os.path.basename(os.path.normpath(path))
            if not name:
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer", "Cannot upload this local path: {path}"
                    ).format(path=path)
                )
            target = posixpath.join(remote_dir, name)

            if os.path.islink(path):
                self._plan_upload_symlink(
                    provider,
                    path,
                    target,
                    files,
                    overwrite,
                    remote_url,
                )
            elif os.path.isdir(path):
                source_dirs.append((None, path))
                self._plan_upload_dir(
                    provider, path, target, files, directories, source_dirs,
                    overwrite, remote_url,
                )
            else:
                self._plan_upload_file(
                    provider, path, target, files, overwrite, remote_url
                )

        return files, directories, source_dirs

    def _plan_upload_symlink(
        self, provider, local_path, remote_path, files, overwrite, remote_url
    ):
        try:
            link_target = os.readlink(local_path)
        except OSError as error:
            logging.warning(
                "Skipping local symbolic link without a target %s: %s",
                local_path,
                error,
            )
            return
        if not link_target:
            logging.warning(
                "Skipping local symbolic link without a target: %s",
                local_path,
            )
            return
        existing = self._remote_entry(provider, remote_path)
        if existing is not None:
            if existing.is_dir and not existing.is_symlink:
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
                0,
                "upload",
                "",
                remote_url,
                is_symlink=True,
                link_target=link_target,
            )
        )

    def _plan_upload_dir(
        self, provider, local_path, remote_path, files, directories, source_dirs,
        overwrite, remote_url,
    ):
        existing = self._remote_entry(provider, remote_path)
        if existing is not None:
            if existing.is_symlink and existing.is_dir:
                raise self._remote_symlink_folder_error(
                    posixpath.basename(remote_path)
                )
            if not existing.is_dir:
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer",
                        "A remote file already uses the name '{name}'.",
                    ).format(name=posixpath.basename(remote_path))
                )
        if existing is None:
            directories.append(remote_path)
            self._known_dirs.add((provider, remote_path))

        for name in sorted(os.listdir(local_path)):
            source = os.path.join(local_path, name)
            target = posixpath.join(remote_path, name)
            if os.path.islink(source):
                self._plan_upload_symlink(
                    provider,
                    source,
                    target,
                    files,
                    overwrite,
                    remote_url,
                )
            elif os.path.isdir(source):
                source_dirs.append((None, source))
                self._plan_upload_dir(
                    provider, source, target, files, directories, source_dirs,
                    overwrite, remote_url,
                )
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
                "upload",
                "",
                remote_url,
                _local_mtime(local_path),
            )
        )

    @staticmethod
    def _remote_path_within(path, ancestor):
        if ancestor == "/":
            return path.startswith("/")
        return path == ancestor or path.startswith(ancestor + "/")

    def _plan_remote_copy(
        self, remote_urls, destination_url, overwrite, move=False
    ):
        destination = parse_remote_path(destination_url)
        if destination is None or destination.profile == "":
            raise RemoteTransferError(
                translation_manager.translate(
                    "RemoteTransfer", "Invalid remote location: {path}"
                ).format(path=destination_url)
            )

        destination_provider = self._provider_for(destination_url)
        destination_dir = destination.path
        destination_key = (
            destination.scheme,
            destination.profile.casefold(),
        )
        sources = []
        for url in remote_urls:
            parsed = parse_remote_path(url)
            if parsed is None or parsed.profile == "":
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer", "Invalid remote location: {path}"
                    ).format(path=url)
                )
            same_connection = (
                parsed.scheme == destination_key[0]
                and parsed.profile.casefold() == destination_key[1]
            )
            if parsed.path == "/" and move:
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer",
                        "The remote root cannot be moved.",
                    )
                )
            if same_connection and self._remote_path_within(
                destination_dir, parsed.path
            ):
                raise self._remote_folder_into_itself_error()
            sources.append((url, parsed, same_connection))

        try:
            self._entries(destination_provider, destination_dir)
        except RemoteAuthenticationError:
            raise
        except RemoteFileSystemError as error:
            raise RemoteTransferError(str(error)) from error

        files = []
        directories = []
        source_dirs = []
        for url, parsed, same_connection in sources:
            source_provider = self._provider_for(url)
            if parsed.path == "/":
                self._walk_remote_copy(
                    source_provider,
                    "/",
                    destination_dir,
                    files,
                    directories,
                    source_dirs,
                    overwrite,
                    url,
                    destination_url,
                    destination_provider,
                    same_connection,
                )
                continue

            parent, name = posixpath.split(parsed.path)
            entry = self._remote_entry_for(source_provider, parent, name)
            if entry is None:
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer", "Remote entry not found: {path}"
                    ).format(path=url)
                )

            target = posixpath.join(destination_dir, name)
            if entry.is_symlink:
                self._plan_remote_symlink(
                    destination_provider,
                    entry.path,
                    target,
                    name,
                    entry.link_target,
                    files,
                    overwrite,
                    url,
                    destination_url,
                    same_connection,
                )
                continue
            if entry.is_dir:
                if (
                    same_connection
                    and self._remote_path_within(target, parsed.path)
                ):
                    raise self._remote_folder_into_itself_error()
                existing = self._remote_entry(destination_provider, target)
                if existing is not None:
                    if existing.is_symlink and existing.is_dir:
                        raise self._remote_symlink_folder_error(name)
                    if not existing.is_dir:
                        raise RemoteTransferError(
                            translation_manager.translate(
                                "RemoteTransfer",
                                "A remote file already uses the name '{name}'.",
                            ).format(name=name)
                        )
                if existing is None:
                    directories.append(target)
                    self._known_dirs.add((destination_provider, target))
                source_dirs.append((url, parsed.path))
                self._walk_remote_copy(
                    source_provider,
                    parsed.path,
                    target,
                    files,
                    directories,
                    source_dirs,
                    overwrite,
                    url,
                    destination_url,
                    destination_provider,
                    same_connection,
                )
            else:
                existing = self._remote_entry(destination_provider, target)
                if existing is not None:
                    if existing.is_dir:
                        raise RemoteTransferError(
                            translation_manager.translate(
                                "RemoteTransfer",
                                "A remote folder already uses the name '{name}'.",
                            ).format(name=name)
                        )
                    if not overwrite:
                        continue
                if same_connection and target == parsed.path:
                    continue
                files.append(
                    _FilePlan(
                        parsed.path,
                        target,
                        entry.size,
                        "remote",
                        url,
                        destination_url,
                        entry.modified_epoch,
                    )
                )

        return files, list(dict.fromkeys(directories)), source_dirs

    @staticmethod
    def _remote_folder_into_itself_error():
        return RemoteTransferError(
            translation_manager.translate(
                "RemoteTransfer",
                "Cannot copy or move a remote folder into itself.",
            )
        )

    def _plan_remote_symlink(
        self,
        destination_provider,
        source_path,
        destination_path,
        name,
        link_target,
        files,
        overwrite,
        source_url,
        destination_url,
        same_connection,
    ):
        if not link_target:
            logging.warning(
                "Skipping remote symbolic link without a target: %s",
                source_path,
            )
            return
        if same_connection and destination_path == source_path:
            return
        existing = self._remote_entry(destination_provider, destination_path)
        if existing is not None:
            if existing.is_dir and not existing.is_symlink:
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer",
                        "A remote folder already uses the name '{name}'.",
                    ).format(name=name)
                )
            if not overwrite:
                return
        files.append(
            _FilePlan(
                source_path,
                destination_path,
                0,
                "remote",
                source_url,
                destination_url,
                is_symlink=True,
                link_target=link_target,
            )
        )

    @staticmethod
    def _remote_symlink_folder_error(name):
        return RemoteTransferError(
            translation_manager.translate(
                "RemoteTransfer",
                "A remote symbolic link already uses the name '{name}'.",
            ).format(name=name)
        )

    def _walk_remote_copy(
        self,
        source_provider,
        source_path,
        destination_path,
        files,
        directories,
        source_dirs,
        overwrite,
        source_url,
        destination_url,
        destination_provider,
        same_connection,
    ):
        for entry in self._entries(source_provider, source_path):
            if (
                entry.name in ("", ".", "..")
                or "/" in entry.name
                or "\\" in entry.name
            ):
                logging.warning("Skipping unsafe remote name: %r", entry.name)
                continue
            target = posixpath.join(destination_path, entry.name)
            if entry.is_symlink:
                self._plan_remote_symlink(
                    destination_provider,
                    entry.path,
                    target,
                    entry.name,
                    entry.link_target,
                    files,
                    overwrite,
                    source_url,
                    destination_url,
                    same_connection,
                )
                continue
            if entry.is_dir:
                existing = self._remote_entry(destination_provider, target)
                if existing is not None:
                    if existing.is_symlink and existing.is_dir:
                        raise self._remote_symlink_folder_error(entry.name)
                    if not existing.is_dir:
                        raise RemoteTransferError(
                            translation_manager.translate(
                                "RemoteTransfer",
                                "A remote file already uses the name '{name}'.",
                            ).format(name=entry.name)
                        )
                if existing is None:
                    directories.append(target)
                    self._known_dirs.add((destination_provider, target))
                source_dirs.append((source_url, entry.path))
                self._walk_remote_copy(
                    source_provider,
                    entry.path,
                    target,
                    files,
                    directories,
                    source_dirs,
                    overwrite,
                    source_url,
                    destination_url,
                    destination_provider,
                    same_connection,
                )
                continue

            existing = self._remote_entry(destination_provider, target)
            if existing is not None:
                if existing.is_dir:
                    raise RemoteTransferError(
                        translation_manager.translate(
                            "RemoteTransfer",
                            "A remote folder already uses the name '{name}'.",
                        ).format(name=entry.name)
                    )
                if not overwrite:
                    continue
            if same_connection and target == entry.path:
                continue
            files.append(
                _FilePlan(
                    entry.path,
                    target,
                    entry.size,
                    "remote",
                    source_url,
                    destination_url,
                    entry.modified_epoch,
                )
            )

    def _remove_moved_sources(
        self, direction, files, source_dirs, task, task_context
    ):
        """Removes a move's sources only after every file was transferred.

        Files are removed one by one, so a skipped collision stays in place.
        Directories are then attempted deepest first; a directory that still
        holds a skipped file simply remains, which is why ``rmdir``/``RMD``
        failures are logged instead of failing the task.
        """
        removed = 0
        failures = []
        seen_sources = set()
        total = len(files)
        for index, item in enumerate(files, start=1):
            self._checkpoint(task_context)
            if direction == "upload":
                source = item.source_path
                source_key = ("local", source)
                name = os.path.basename(source)
            else:
                source = item.source_path
                parsed = parse_remote_path(item.source_url)
                if parsed is None:
                    source_key = (item.source_url, source)
                else:
                    source_key = (
                        parsed.scheme,
                        parsed.profile.casefold(),
                        source,
                    )
                name = posixpath.basename(source)
            if source_key in seen_sources:
                continue
            seen_sources.add(source_key)
            if task is not None:
                task.set_details(f"{index}/{total} {name}")
            try:
                if direction == "upload":
                    os.remove(item.source_path)
                else:
                    provider = self._provider_for(item.source_url)
                    provider.remove(item.source_path)
                    self._forget_listing(
                        provider, posixpath.dirname(item.source_path)
                    )
            except RemoteAuthenticationError:
                self._close_targets()
                raise
            except (OSError, RemoteFileSystemError) as error:
                failures.append((source, error))
                continue
            removed += 1

        for remote_url, path in sorted(
            set(source_dirs),
            key=lambda item: item[1].replace("\\", "/").count("/"),
            reverse=True,
        ):
            self._checkpoint(task_context)
            try:
                if remote_url is not None:
                    provider = self._provider_for(remote_url)
                    provider.remove(path, is_dir=True)
                    self._forget_listing(
                        provider, posixpath.dirname(path)
                    )
                else:
                    os.rmdir(path)
            except RemoteAuthenticationError:
                self._close_targets()
                raise
            except (OSError, RemoteFileSystemError) as error:
                # A skipped file keeps its directory non-empty on purpose.
                logging.info(
                    "Source directory kept after move: %s (%s)", path, error
                )

        if failures:
            raise RemoteTransferError(
                translation_manager.translate(
                    "RemoteTransfer",
                    "Copied the files, but could not remove {count} source item(s).",
                ).format(count=len(failures))
            )
        return removed

    def _ensure_remote_dir(self, provider, path):
        if path in ("", "/"):
            return
        existing = self._remote_entry(provider, path)
        if existing is not None:
            if existing.is_symlink:
                # Never create files through a remote directory symlink.
                raise self._remote_symlink_folder_error(
                    posixpath.basename(path)
                )
            if not existing.is_dir:
                raise RemoteTransferError(
                    translation_manager.translate(
                        "RemoteTransfer",
                        "A remote file already uses the name '{name}'.",
                    ).format(name=posixpath.basename(path))
                )
            return
        provider.mkdir(path)
        self._known_dirs.add((provider, path))
        self._forget_listing(provider, posixpath.dirname(path))

    def _remote_entry_for(self, provider, parent, name):
        if (provider, parent or "/") in self._known_dirs:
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
        if (provider, parent or "/") in self._known_dirs:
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
    def _upload_task_id(task):
        return str(getattr(task, "id", "") or "") if task is not None else ""

    def _save_task_record(self, task):
        task_id = self._upload_task_id(task)
        if self._state_store is None or not task_id:
            return
        task_type = getattr(task, "type", None)
        record = {
            "task_id": task_id,
            "task_type": str(getattr(task_type, "value", task_type) or "remote_transfer"),
            "source_paths": list(getattr(task, "source_paths", []) or []),
            "destination_path": str(
                getattr(task, "destination_path", "") or ""
            ),
            "options": dict(getattr(task, "options", {}) or {}),
        }
        self._state_store.save_task(task_id, record)

    def _forget_task_state(self, task):
        task_id = self._upload_task_id(task)
        if self._state_store is not None and task_id:
            self._state_store.remove_task(task_id)

    def _load_upload_session(self, task, item, partial_path):
        task_id = self._upload_task_id(task)
        if self._state_store is None or not task_id:
            return None
        saved = self._state_store.get_upload(
            task_id, item.destination_path
        )
        if saved is None:
            return None
        session = RemoteUploadSession.from_dict(saved.get("session"))
        metadata = dict(session.metadata)
        metadata["remote_path"] = partial_path
        metadata["source_path"] = item.source_path
        metadata["destination_path"] = item.destination_path
        metadata["total"] = max(0, int(item.size or 0))
        session.metadata.clear()
        session.metadata.update(metadata)
        return session

    def _persist_upload_session(self, task, item, session, partial_path):
        task_id = self._upload_task_id(task)
        if self._state_store is None or not task_id:
            return
        self._state_store.set_upload(
            task_id,
            item.destination_path,
            session,
            source_path=item.source_path,
            remote_path=partial_path,
            size=item.size,
        )

    def _remove_upload_state(self, task, item):
        task_id = self._upload_task_id(task)
        if self._state_store is not None and task_id:
            self._state_store.remove_upload(
                task_id, item.destination_path
            )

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
