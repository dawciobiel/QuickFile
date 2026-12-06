# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Notifications can use sounds and the operating system's own service.

Specification: ``docs/architecture/notifications.md``.
"""

import os
from pathlib import Path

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


@pytest.fixture
def sounds(mocker):
    """Build mock effects and record them by sound name."""
    effects = {}

    def factory(path):
        effect = mocker.MagicMock()
        effect.path = path
        name = os.path.splitext(os.path.basename(path))[0]
        effects[name] = effect
        return effect

    factory.effects = effects
    return factory


def make_manager(parent, settings, sounds):
    return NotificationManager(
        parent, settings, sound_factory=sounds
    )


def test_success_uses_a_system_notification_when_enabled(
    tray, popup, parent, qapp, sounds
):
    manager = make_manager(
        parent, FakeSettings(system_notifications_enabled=True), sounds
    )

    manager.show_success("Done")

    tray.return_value.show.assert_called_once()
    tray.return_value.showMessage.assert_called_once()
    title, message, _icon, duration = tray.return_value.showMessage.call_args.args
    assert title == (QApplication.applicationName() or "QuickFile")
    assert message == "Done"
    assert duration == 5000
    popup.assert_not_called()


def test_error_uses_the_critical_icon(tray, popup, parent, qapp, sounds):
    manager = make_manager(
        parent, FakeSettings(system_notifications_enabled=True), sounds
    )

    manager.show_error("Failed")

    icon = tray.return_value.showMessage.call_args.args[2]
    assert icon == module.QSystemTrayIcon.MessageIcon.Critical


def test_system_notifications_are_opt_in(tray, popup, parent, qapp, sounds):
    manager = make_manager(parent, FakeSettings(), sounds)

    manager.show_info("Hello")

    popup.assert_called_once()
    tray.return_value.showMessage.assert_not_called()


def test_falls_back_when_the_system_tray_is_unavailable(
    tray, popup, parent, qapp, sounds
):
    tray.isSystemTrayAvailable.return_value = False
    manager = make_manager(
        parent, FakeSettings(system_notifications_enabled=True), sounds
    )

    manager.show_info("Hello")

    popup.assert_called_once()
    tray.return_value.showMessage.assert_not_called()


def test_system_notifications_do_not_need_a_parent_window(
    tray, popup, qapp, sounds
):
    manager = make_manager(
        None, FakeSettings(system_notifications_enabled=True), sounds
    )

    manager.show_info("Hello")

    tray.return_value.showMessage.assert_called_once()
    popup.assert_not_called()


def test_the_tray_icon_is_created_only_once(
    tray, popup, parent, qapp, sounds
):
    manager = make_manager(
        parent, FakeSettings(system_notifications_enabled=True), sounds
    )

    manager.show_success("One")
    manager.show_info("Two")

    assert tray.call_count == 1
    assert tray.return_value.showMessage.call_count == 2


def test_blocking_errors_still_use_a_message_box(
    tray, popup, parent, qapp, sounds, mocker
):
    critical = mocker.patch.object(module.QMessageBox, "critical")
    manager = make_manager(
        parent, FakeSettings(system_notifications_enabled=True), sounds
    )

    manager.show_blocking_error("Error", "Something failed")

    critical.assert_called_once_with(parent, "Error", "Something failed")
    tray.return_value.showMessage.assert_not_called()


def test_the_caller_can_force_the_system_channel(
    tray, popup, parent, qapp, sounds
):
    manager = make_manager(
        parent, FakeSettings(system_notifications_enabled=False), sounds
    )

    manager.show_info("Hello", use_system=True)

    tray.return_value.showMessage.assert_called_once()
    popup.assert_not_called()


def test_the_caller_can_force_the_in_app_channel(
    tray, popup, parent, qapp, sounds
):
    manager = make_manager(
        parent, FakeSettings(system_notifications_enabled=True), sounds
    )

    manager.show_info("Hello", use_system=False)

    popup.assert_called_once()
    tray.return_value.showMessage.assert_not_called()


def test_success_plays_a_sound_by_default(parent, qapp, sounds):
    manager = make_manager(parent, FakeSettings(), sounds)

    manager.show_success("Done")

    sounds.effects["success"].play.assert_called_once_with()


def test_sound_can_be_disabled(parent, qapp, sounds):
    manager = make_manager(
        parent, FakeSettings(sound_notifications_enabled=False), sounds
    )

    manager.show_success("Done")

    assert sounds.effects == {}


def test_each_level_plays_its_own_sound(parent, qapp, sounds):
    manager = make_manager(parent, FakeSettings(), sounds)

    manager.show_success("Done")
    manager.show_error("Failed")
    manager.show_info("Note")

    sounds.effects["success"].play.assert_called_once_with()
    sounds.effects["error"].play.assert_called_once_with()
    sounds.effects["info"].play.assert_called_once_with()


def test_blocking_errors_play_the_error_sound(parent, qapp, sounds, mocker):
    mocker.patch.object(module.QMessageBox, "critical")
    manager = make_manager(parent, FakeSettings(), sounds)

    manager.show_blocking_error("Error", "Something failed")

    sounds.effects["error"].play.assert_called_once_with()
    sounds.effects["success"].play.assert_not_called()


def test_a_disabled_sound_applies_to_blocking_errors(
    parent, qapp, sounds, mocker
):
    mocker.patch.object(module.QMessageBox, "critical")
    manager = make_manager(
        parent, FakeSettings(sound_notifications_enabled=False), sounds
    )

    manager.show_blocking_error("Error", "Something failed")

    assert sounds.effects == {}


def test_system_notifications_also_play_a_sound(
    tray, popup, parent, qapp, sounds
):
    manager = make_manager(
        parent, FakeSettings(system_notifications_enabled=True), sounds
    )

    manager.show_success("Done")

    sounds.effects["success"].play.assert_called_once_with()


def test_sound_effects_point_at_the_bundled_files(
    parent, qapp, sounds
):
    manager = make_manager(parent, FakeSettings(), sounds)
    manager.show_success("Done")
    manager.show_error("Failed")
    manager.show_info("Note")

    assert set(sounds.effects) == {"success", "error", "info"}
    project_root = Path(module.__file__).resolve().parent.parent
    for effect in sounds.effects.values():
        assert effect.path == os.path.join(
            "resources",
            "sounds",
            os.path.basename(effect.path),
        )
        assert (project_root / effect.path).is_file()


def test_a_missing_multimedia_backend_is_tolerated(
    parent, qapp, mocker
):
    mocker.patch.object(module, "QSoundEffect", None)
    manager = NotificationManager(parent, FakeSettings())

    assert manager.sound_success is None
    assert manager.sound_error is None
    assert manager.sound_info is None
    manager.show_success("Done")
