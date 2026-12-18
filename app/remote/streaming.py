# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""In-memory streaming helpers for transfers between two remote providers.

A remote-to-remote transfer never touches the local disk. The source provider
downloads into a bounded :class:`StreamPipe` while the destination provider
uploads from it. The bounded buffer keeps progress, pause, cancellation and the
speed limit responsive without holding a whole file in memory.

Providers that expose a separate connection to the same server can implement
``RemoteFileSystem.copy_file()``; that path is used when both sides are the
same provider instance because one FTP control connection cannot read and
write at the same time.
"""

from __future__ import annotations

import logging
import threading

from app.plugin_system.api import RemoteTransferCancelled
from app.translation_manager import translation_manager


class StreamPipe:
    """A bounded byte pipe used as a readable and writable file-like object."""

    def __init__(self, max_buffered_bytes=256 * 1024):
        self._max_buffered_bytes = max(1, int(max_buffered_bytes))
        self._buffer = bytearray()
        self._eof = False
        self._aborted = False
        self._error = None
        self._condition = threading.Condition()

    def write(self, data):
        if not data:
            return 0
        with self._condition:
            while (
                len(self._buffer) >= self._max_buffered_bytes
                and not self._aborted
                and self._error is None
            ):
                self._condition.wait(timeout=0.05)
            if self._aborted:
                raise self._cancelled()
            if self._error is not None:
                raise self._error
            self._buffer.extend(data)
            self._condition.notify_all()
            return len(data)

    def read(self, size=-1):
        if size is None or size < 0:
            size = self._max_buffered_bytes
        if size == 0:
            return b""
        with self._condition:
            while (
                not self._buffer
                and not self._eof
                and not self._aborted
                and self._error is None
            ):
                self._condition.wait(timeout=0.05)
            if self._aborted:
                raise self._cancelled()
            if self._buffer:
                amount = min(size, len(self._buffer))
                chunk = bytes(self._buffer[:amount])
                del self._buffer[:amount]
                self._condition.notify_all()
                return chunk
            if self._error is not None:
                raise self._error
            return b""

    def finish(self):
        with self._condition:
            self._eof = True
            self._condition.notify_all()

    def fail(self, error):
        with self._condition:
            if self._error is None:
                self._error = error
            self._condition.notify_all()

    def abort(self):
        with self._condition:
            self._aborted = True
            self._condition.notify_all()

    @staticmethod
    def _cancelled():
        return RemoteTransferCancelled(
            translation_manager.translate("RemoteTransfer", "Transfer cancelled.")
        )


def copy_remote_stream(
    source_provider,
    source_path,
    destination_provider,
    destination_path,
    progress=None,
    checkpoint=None,
    offset=0,
):
    """Copies one file between providers without using the local disk.

    ``progress`` is reported by the destination provider, so resumed bytes
    counted by the transfer manager are not reported twice. Both providers
    receive ``checkpoint`` before each chunk, and ``offset`` is applied to the
    source read and the destination write for an interrupted transfer.
    """
    if source_provider is destination_provider:
        return source_provider.copy_file(
            source_path,
            destination_path,
            progress=progress,
            checkpoint=checkpoint,
            offset=offset,
        )

    pipe = StreamPipe()
    errors = []

    def pump():
        try:
            source_provider.download_stream(
                source_path,
                pipe,
                progress=None,
                checkpoint=checkpoint,
                offset=offset,
            )
        except BaseException as error:  # noqa: BLE001 - forwarded to the host thread
            errors.append(error)
            pipe.fail(error)
        else:
            pipe.finish()

    worker = threading.Thread(
        target=pump,
        name="quickfile-remote-copy",
        daemon=True,
    )
    worker.start()
    try:
        written = destination_provider.upload_stream(
            pipe,
            destination_path,
            progress=progress,
            checkpoint=checkpoint,
            offset=offset,
        )
    except BaseException:
        pipe.abort()
        worker.join(timeout=5)
        if worker.is_alive():
            logging.warning(
                "The source side of a remote copy did not stop in time."
            )
        if errors and not isinstance(errors[0], RemoteTransferCancelled):
            raise errors[0]
        raise
    worker.join()
    if errors:
        raise errors[0]
    return written
