# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Notifications can use the operating system's own notification service.

Specification: ``docs/architecture/notifications.md``.
"""

import pytest
from PyQt6.QtWidgets import QApplication, QWidget

from app import notification_manager as module
from app.notification_manager import NotificationManager


class FakeSettings:
    def __init__(self, **values):
        self.values = values

    def get_setting(self, key, default=None):
        return self.values.get(key, default)


@pytest.fixture
def tray(mocker):
    tray_class = mocker.patch.object(module, "QSystemTrayIcon")
    tray_class.isSystemTrayAvailable.return_value = True
    return tray_class


@pytest.fixture
def popup(mocker):
    return mocker.patch.object(module, "NotificationPopup")


@pytest.fixture
def parent(qapp):
    widget = QWidget()
    yield widget
    widget.deleteLater()


def test_success_uses_a_system_notification_when_enabled(tray, popup, parent, qapp):
    manager = NotificationManager(
        parent, FakeSettings(system_notifications_enabled=True)
    )

    manager.show_success("Done")

    tray.return_value.show.assert_called_once()
    tray.return_value.showMessage.assert_called_once()
    title, message, _icon, duration = tray.return_value.showMessage.call_args.args
    assert title == (QApplication.applicationName() or "QuickFile")
    assert message == "Done"
    assert duration == 5000
    popup.assert_not_called()


def test_error_uses_the_critical_icon(tray, popup, parent, qapp):
    manager = NotificationManager(
        parent, FakeSettings(system_notifications_enabled=True)
    )

    manager.show_error("Failed")

    icon = tray.return_value.showMessage.call_args.args[2]
    assert icon == module.QSystemTrayIcon.MessageIcon.Critical


def test_system_notifications_are_opt_in(tray, popup, parent, qapp):
    manager = NotificationManager(parent, FakeSettings())

    manager.show_info("Hello")

    popup.assert_called_once()
    tray.return_value.showMessage.assert_not_called()


def test_falls_back_when_the_system_tray_is_unavailable(
    tray, popup, parent, qapp
):
    tray.isSystemTrayAvailable.return_value = False
    manager = NotificationManager(
        parent, FakeSettings(system_notifications_enabled=True)
    )

    manager.show_info("Hello")

    popup.assert_called_once()
    tray.return_value.showMessage.assert_not_called()


def test_system_notifications_do_not_need_a_parent_window(tray, popup, qapp):
    manager = NotificationManager(
        None, FakeSettings(system_notifications_enabled=True)
    )

    manager.show_info("Hello")

    tray.return_value.showMessage.assert_called_once()
    popup.assert_not_called()


def test_the_tray_icon_is_created_only_once(tray, popup, parent, qapp):
    manager = NotificationManager(
        parent, FakeSettings(system_notifications_enabled=True)
    )

    manager.show_success("One")
    manager.show_info("Two")

    assert tray.call_count == 1
    assert tray.return_value.showMessage.call_count == 2


def test_blocking_errors_still_use_a_message_box(
    tray, popup, parent, qapp, mocker
):
    critical = mocker.patch.object(module.QMessageBox, "critical")
    manager = NotificationManager(
        parent, FakeSettings(system_notifications_enabled=True)
    )

    manager.show_blocking_error("Error", "Something failed")

    critical.assert_called_once_with(parent, "Error", "Something failed")
    tray.return_value.showMessage.assert_not_called()


def test_the_caller_can_force_the_system_channel(tray, popup, parent, qapp):
    manager = NotificationManager(
        parent, FakeSettings(system_notifications_enabled=False)
    )

    manager.show_info("Hello", use_system=True)

    tray.return_value.showMessage.assert_called_once()
    popup.assert_not_called()


def test_the_caller_can_force_the_in_app_channel(tray, popup, parent, qapp):
    manager = NotificationManager(
        parent, FakeSettings(system_notifications_enabled=True)
    )

    manager.show_info("Hello", use_system=False)

    popup.assert_called_once()
    tray.return_value.showMessage.assert_not_called()
