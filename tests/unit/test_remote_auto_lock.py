# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The encrypted vault locks itself after a period without user input.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import QEvent

from app.remote.auto_lock import (
    DEFAULT_AUTO_LOCK_MINUTES,
    MAX_AUTO_LOCK_MINUTES,
    RemoteVaultAutoLock,
)


class FakeSettings:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None):
        return self.values.get(key, default)


class FakeSessions:
    def __init__(self, unlocked=True):
        self.unlocked = unlocked
        self.lock_calls = 0

    def vault_unlocked(self):
        return self.unlocked

    def lock_vault(self):
        self.lock_calls += 1
        self.unlocked = False


@pytest.fixture
def controller(qapp):
    created = []

    def build(minutes=None, unlocked=True, status=None):
        settings = FakeSettings()
        if minutes is not None:
            settings.values["remote_vault_auto_lock_minutes"] = minutes
        sessions = FakeSessions(unlocked)
        auto_lock = RemoteVaultAutoLock(
            sessions,
            settings,
            status_callback=status,
            application=qapp,
        )
        created.append(auto_lock)
        return auto_lock, settings, sessions

    yield build

    for auto_lock in created:
        auto_lock.stop()


def test_the_default_timeout_is_fifteen_minutes(controller, qtbot):
    auto_lock, _settings, _sessions = controller()

    assert DEFAULT_AUTO_LOCK_MINUTES == 15
    assert auto_lock.interval_minutes == DEFAULT_AUTO_LOCK_MINUTES

    auto_lock.start()
    assert auto_lock.is_running is True


def test_zero_disables_the_timer(controller):
    auto_lock, _settings, sessions = controller(minutes=0)

    auto_lock.start()

    assert auto_lock.interval_minutes == 0
    assert auto_lock.is_running is False
    auto_lock._on_timeout()
    assert sessions.lock_calls == 0


def test_an_out_of_range_value_is_clamped(controller):
    auto_lock, _settings, _sessions = controller(minutes=10_000)
    assert auto_lock.interval_minutes == MAX_AUTO_LOCK_MINUTES

    auto_lock, _settings, _sessions = controller(minutes=-5)
    assert auto_lock.interval_minutes == 0


def test_timeout_locks_the_vault_and_reports_it(controller, qtbot):
    messages = []
    auto_lock, _settings, sessions = controller(
        minutes=1, status=messages.append
    )
    auto_lock.start()

    with qtbot.waitSignal(auto_lock.locked, timeout=1000):
        auto_lock._on_timeout()

    assert sessions.lock_calls == 1
    assert sessions.vault_unlocked() is False
    assert messages == [
        "Saved passwords were locked after inactivity."
    ]
    # A later unlock is protected by the same timeout.
    assert auto_lock.is_running is True


def test_a_locked_vault_is_left_alone(controller, qtbot):
    auto_lock, _settings, sessions = controller(
        minutes=1, unlocked=False
    )
    auto_lock.start()

    auto_lock._on_timeout()

    assert sessions.lock_calls == 0
    assert auto_lock.is_running is True


def test_reload_applies_the_new_interval(controller):
    auto_lock, settings, _sessions = controller(minutes=5)
    auto_lock.start()
    assert auto_lock.is_running is True

    settings.values["remote_vault_auto_lock_minutes"] = 30
    auto_lock.reload()
    assert auto_lock.interval_minutes == 30

    settings.values["remote_vault_auto_lock_minutes"] = 0
    auto_lock.reload()
    assert auto_lock.is_running is False


def test_user_input_restarts_the_countdown(controller):
    auto_lock, _settings, _sessions = controller(minutes=5)
    auto_lock.start()
    auto_lock._timer.stop()

    auto_lock.eventFilter(None, QEvent(QEvent.Type.KeyPress))
    assert auto_lock.is_running is True

    auto_lock._timer.stop()
    auto_lock.eventFilter(None, QEvent(QEvent.Type.User))
    assert auto_lock.is_running is False


def test_stop_removes_the_event_filter(controller, qapp):
    auto_lock, _settings, _sessions = controller(minutes=5)
    auto_lock.start()
    assert auto_lock.is_running is True

    auto_lock.stop()
    assert auto_lock.is_running is False

    auto_lock.eventFilter(None, QEvent(QEvent.Type.KeyPress))
    assert auto_lock.is_running is False


def test_applying_settings_reloads_the_automatic_lock():
    from app.settings_handler import SettingsHandler

    main_window = MagicMock()
    main_window.vault_auto_lock = MagicMock()
    settings = MagicMock()
    handler = SettingsHandler(
        main_window, settings, MagicMock(), MagicMock()
    )

    handler.apply_general_settings(
        {"remote_vault_auto_lock_minutes": 0}
    )

    settings.set_setting.assert_called_once_with(
        "remote_vault_auto_lock_minutes", 0
    )
    main_window.vault_auto_lock.reload.assert_called_once()


def test_the_main_window_starts_the_automatic_lock(main_window):
    window, _env = main_window

    assert window.vault_auto_lock.interval_minutes == 15
    assert window.vault_auto_lock.is_running is True
