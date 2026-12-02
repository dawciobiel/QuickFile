# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Finished tasks produce a notification respecting the per-task setting.

Specification: ``docs/architecture/notifications.md``.
"""

from app.enums import TaskStatus, TaskType
from app.task_queue_manager import Task
from app.translation_manager import translation_manager


def _task(task_type, status, details=""):
    task = Task(task_type, ["/tmp/source"])
    task.set_status(status)
    if details:
        task.set_details(details)
    return task


def _task_name(task_type):
    return translation_manager.translate(
        "TaskType", task_type.name.replace("_", " ").title()
    )


def _message(key, **values):
    return translation_manager.translate("MainWindow", key).format(**values)


def test_successful_task_shows_a_success_notification(main_window, mocker):
    window, _env = main_window
    window.settings_manager.set_setting("notify_on_copy", True)
    show_success = mocker.patch.object(
        window.notification_manager, "show_success"
    )

    window.task_queue_manager.task_finished.emit(
        _task(TaskType.COPY, TaskStatus.FINISHED)
    )

    show_success.assert_called_once_with(
        _message("Task '{task}' completed.", task=_task_name(TaskType.COPY))
    )


def test_failed_task_shows_an_error_notification(main_window, mocker):
    window, _env = main_window
    window.settings_manager.set_setting("notify_on_copy", True)
    show_error = mocker.patch.object(window.notification_manager, "show_error")

    window.task_queue_manager.task_finished.emit(
        _task(TaskType.COPY, TaskStatus.ERROR, details="disk is full")
    )

    show_error.assert_called_once_with(
        _message(
            "Task '{task}' failed: {details}",
            task=_task_name(TaskType.COPY),
            details="disk is full",
        )
    )


def test_cancelled_task_shows_an_information_notification(main_window, mocker):
    window, _env = main_window
    window.settings_manager.set_setting("notify_on_copy", True)
    show_info = mocker.patch.object(window.notification_manager, "show_info")

    window.task_queue_manager.task_finished.emit(
        _task(TaskType.COPY, TaskStatus.CANCELLED)
    )

    show_info.assert_called_once_with(
        _message("Task '{task}' cancelled.", task=_task_name(TaskType.COPY))
    )


def test_a_disabled_task_type_does_not_notify(main_window, mocker):
    window, _env = main_window
    window.settings_manager.set_setting("notify_on_copy", False)
    show_success = mocker.patch.object(
        window.notification_manager, "show_success"
    )
    show_error = mocker.patch.object(window.notification_manager, "show_error")
    show_info = mocker.patch.object(window.notification_manager, "show_info")

    window.task_queue_manager.task_finished.emit(
        _task(TaskType.COPY, TaskStatus.FINISHED)
    )
    window.task_queue_manager.task_finished.emit(
        _task(TaskType.COPY, TaskStatus.ERROR, details="boom")
    )
    window.task_queue_manager.task_finished.emit(
        _task(TaskType.COPY, TaskStatus.CANCELLED)
    )

    show_success.assert_not_called()
    show_error.assert_not_called()
    show_info.assert_not_called()
