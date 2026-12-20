# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Regression coverage for the old "UI freezes during long operations" report.

Copy, move and delete are executed by sandboxed plugin processes. While one of
them works, the Qt event loop must keep firing timers, and Cancel must reach the
plugin promptly. The copy test makes the operation long and deterministic with
the speed limit; the cooperative cancellation checks in move and delete are
covered by their unit tests.
"""

import os
import shutil
import tempfile
import time

import pytest
from PyQt6.QtCore import QTimer

from app.enums import TaskStatus, TaskType
from app.task_queue_manager import Task


class EventLoopHeartbeat:
    """Counts timer ticks so a blocked GUI thread becomes visible."""

    def __init__(self, interval_ms=20):
        self.ticks = 0
        self._timer = QTimer()
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self._tick)

    def _tick(self):
        self.ticks += 1

    def start(self):
        self.ticks = 0
        self._timer.start()

    def stop(self):
        self._timer.stop()


def test_copy_keeps_the_event_loop_alive_and_cancels_promptly(main_window, qtbot):
    window, isolated_env = main_window
    source_dir = isolated_env["source_dir"]
    dest_dir = isolated_env["destination_dir"]
    source_path = os.path.join(source_dir, "large_copy.bin")
    dest_path = os.path.join(dest_dir, "large_copy.bin")

    # 1 MiB at 256 KiB/s is about four seconds: long enough to observe the
    # event loop, short enough for the suite.
    with open(source_path, "wb") as handle:
        handle.write(b"\0" * (1024 * 1024))

    left_panel = window.folder_browser.get_left_panel_widget()
    right_panel = window.folder_browser.get_right_panel_widget()
    window.folder_browser.set_active_panel(left_panel)
    window.folder_browser.navigate_to_path(source_dir)
    window.folder_browser.set_active_panel(right_panel)
    window.folder_browser.navigate_to_path(dest_dir)
    qtbot.waitUntil(lambda: left_panel.path_edit.text() == source_dir)
    qtbot.waitUntil(lambda: right_panel.path_edit.text() == dest_dir)

    task = Task(
        TaskType.COPY,
        source_paths=[source_path],
        destination_path=dest_dir,
        options={
            "overwrite": True,
            "plugin_id": "org.quickfile.copy_operation",
            "speed_limit_bytes_per_second": 256 * 1024,
        },
    )

    heartbeat = EventLoopHeartbeat()
    heartbeat.start()
    try:
        window.task_queue_manager.add_task(task)
        qtbot.waitUntil(lambda: task.progress > 0, timeout=10000)

        ticks_before_wait = heartbeat.ticks
        qtbot.wait(300)
        ticks_during_copy = heartbeat.ticks - ticks_before_wait

        assert task.status == TaskStatus.IN_PROGRESS
        assert ticks_during_copy >= 5, (
            "the Qt event loop stopped while the copy was running "
            f"({ticks_during_copy} timer ticks in 300 ms)"
        )

        started = time.monotonic()
        window.task_queue_manager.cancel_task(task.id)
        qtbot.waitUntil(
            lambda: task.status == TaskStatus.CANCELLED, timeout=3000
        )
        cancel_latency = time.monotonic() - started

        assert cancel_latency < 1.5, (
            f"cancelling the copy took {cancel_latency:.2f}s"
        )
        assert os.path.exists(source_path), "cancel must not remove the source"
        assert not os.path.exists(dest_path) or os.path.getsize(dest_path) < (
            1024 * 1024
        )
    finally:
        heartbeat.stop()


def _separate_device_directory(path):
    """Return a writable directory on another filesystem, or ``None``.

    A same-filesystem move is a single ``os.rename`` and finishes before a
    responsiveness check can observe anything. The copy+delete fallback is the
    long path, and only a second filesystem forces it.
    """
    for candidate in ("/dev/shm",):
        try:
            if (
                os.path.isdir(candidate)
                and os.access(candidate, os.W_OK)
                and os.stat(candidate).st_dev != os.stat(path).st_dev
            ):
                return candidate
        except OSError:
            continue
    return None


def test_cross_device_move_keeps_the_event_loop_alive(main_window, qtbot):
    window, isolated_env = main_window
    dest_dir = isolated_env["destination_dir"]
    device_dir = _separate_device_directory(dest_dir)
    if device_dir is None:
        pytest.skip("a second filesystem is needed to force the copy+delete move")

    source_dir = tempfile.mkdtemp(prefix="quickfile-ui-move-", dir=device_dir)
    moved_dir = os.path.join(dest_dir, os.path.basename(source_dir))
    try:
        # Enough small files to keep the fallback busy for well over a second
        # without writing a large amount of data.
        for index in range(10000):
            with open(os.path.join(source_dir, f"file_{index}.txt"), "wb") as handle:
                handle.write(b"x" * 1024)

        task = Task(
            TaskType.MOVE,
            source_paths=[source_dir],
            destination_path=dest_dir,
            options={
                "overwrite": False,
                "plugin_id": "org.quickfile.move_operation",
            },
        )

        heartbeat = EventLoopHeartbeat()
        heartbeat.start()
        try:
            window.task_queue_manager.add_task(task)
            qtbot.waitUntil(lambda: task.progress > 0, timeout=10000)

            ticks_before_wait = heartbeat.ticks
            qtbot.wait(200)
            ticks_during_move = heartbeat.ticks - ticks_before_wait

            assert ticks_during_move >= 3, (
                "the Qt event loop stopped while the cross-device move was "
                f"running ({ticks_during_move} timer ticks in 200 ms)"
            )

            started = time.monotonic()
            window.task_queue_manager.cancel_task(task.id)
            qtbot.waitUntil(
                lambda: task.status == TaskStatus.CANCELLED, timeout=3000
            )
            cancel_latency = time.monotonic() - started

            assert cancel_latency < 1.5, (
                f"cancelling the move took {cancel_latency:.2f}s"
            )
            assert os.path.isdir(source_dir), (
                "cancel must stop before the source directory is removed"
            )
        finally:
            heartbeat.stop()
    finally:
        shutil.rmtree(source_dir, ignore_errors=True)
        shutil.rmtree(moved_dir, ignore_errors=True)
