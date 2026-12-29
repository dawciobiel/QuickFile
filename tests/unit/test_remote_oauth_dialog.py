# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The OAuth progress dialog runs authorization off the Qt GUI thread."""

import threading
import time

from PyQt6.QtWidgets import QDialog, QMessageBox

from ui import remote_oauth_dialog
from ui.remote_oauth_dialog import (
    OAuthAuthorizationDialog,
    authorize_remote_profile,
)


class FakeProfile:
    name = "Drive"
    protocol = "gdrive"


class FakeSessionManager:
    def __init__(self, credential='{"access_token":"token"}', error=None):
        self.credential = credential
        self.error = error
        self.calls = []
        self.secret_names = []
        self.vault_exists_value = False
        self.vault_unlocked_value = False
        self.keychain_value = False
        self.unlocked_with = []
        self.unlock_error = None

    def authorize(self, profile, cancel_event=None):
        self.calls.append((profile, cancel_event))
        if self.error is not None:
            raise self.error
        return self.credential

    def plugin_secret_names(self, scheme):
        return list(self.secret_names)

    def vault_exists(self):
        return self.vault_exists_value

    def vault_unlocked(self):
        return self.vault_unlocked_value

    def try_unlock_from_keychain(self):
        return self.keychain_value

    def unlock_vault(self, master_password):
        if self.unlock_error is not None:
            raise self.unlock_error
        self.unlocked_with.append(master_password)
        self.vault_unlocked_value = True


def test_authorization_dialog_accepts_with_the_plugin_credential(qtbot):
    sessions = FakeSessionManager("credential")
    dialog = OAuthAuthorizationDialog(None, sessions, FakeProfile())
    qtbot.addWidget(dialog)

    qtbot.waitUntil(lambda: dialog.credential is not None, timeout=2000)

    assert dialog.credential == "credential"
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.error is None
    assert sessions.calls[0][0].name == "Drive"
    assert isinstance(sessions.calls[0][1], threading.Event)


def test_authorization_dialog_reports_failures(qtbot):
    sessions = FakeSessionManager(error=RuntimeError("access denied"))
    dialog = OAuthAuthorizationDialog(None, sessions, FakeProfile())
    qtbot.addWidget(dialog)

    qtbot.waitUntil(lambda: dialog.error is not None, timeout=2000)

    assert dialog.error == "access denied"
    assert dialog.result() == QDialog.DialogCode.Rejected
    assert dialog.credential is None


def test_closing_the_authorization_dialog_cancels_the_flow(qtbot):
    started = threading.Event()

    class SlowSessions(FakeSessionManager):
        def authorize(self, profile, cancel_event=None):
            started.set()
            while not cancel_event.is_set():
                time.sleep(0.01)
            raise RuntimeError("Authorization was cancelled.")

    dialog = OAuthAuthorizationDialog(None, SlowSessions(), FakeProfile())
    qtbot.addWidget(dialog)
    assert started.wait(timeout=2)

    dialog.reject()
    dialog._thread.join(timeout=2)

    assert dialog._cancel_event.is_set() is True
    assert dialog._thread.is_alive() is False
    assert dialog.error is None


def test_authorize_remote_profile_returns_the_credential(monkeypatch):
    sessions = FakeSessionManager()

    class FakeDialog:
        def __init__(self, parent, manager, profile):
            self.credential = "browser-credential"
            self.error = None

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(
        remote_oauth_dialog, "OAuthAuthorizationDialog", FakeDialog
    )

    assert (
        authorize_remote_profile(None, sessions, FakeProfile())
        == "browser-credential"
    )


def test_authorize_remote_profile_returns_none_when_cancelled(monkeypatch):
    sessions = FakeSessionManager()

    class FakeDialog:
        credential = None
        error = None

        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(
        remote_oauth_dialog, "OAuthAuthorizationDialog", FakeDialog
    )
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *a, **k: warnings.append(a)),
    )

    assert authorize_remote_profile(None, sessions, FakeProfile()) is None
    assert warnings == []


def test_authorize_remote_profile_reports_an_authorization_error(monkeypatch):
    sessions = FakeSessionManager()
    warnings = []

    class FakeDialog:
        credential = None
        error = "The browser flow failed."

        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return QDialog.DialogCode.Rejected

    monkeypatch.setattr(
        remote_oauth_dialog, "OAuthAuthorizationDialog", FakeDialog
    )
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args)),
    )

    assert authorize_remote_profile(None, sessions, FakeProfile()) is None
    assert len(warnings) == 1
    assert warnings[0][-1] == "The browser flow failed."


def test_authorize_remote_profile_unlocks_the_vault_for_plugin_secrets(
    monkeypatch,
):
    sessions = FakeSessionManager()
    sessions.secret_names = ["client_secret"]
    sessions.vault_exists_value = True
    prompts = []

    def ask(parent, creating=False):
        prompts.append(creating)
        return "master-secret"

    class FakeDialog:
        credential = "credential"
        error = None

        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(remote_oauth_dialog, "ask_master_password", ask)
    monkeypatch.setattr(
        remote_oauth_dialog, "OAuthAuthorizationDialog", FakeDialog
    )

    assert authorize_remote_profile(None, sessions, FakeProfile()) == "credential"
    assert prompts == [False]
    assert sessions.unlocked_with == ["master-secret"]


def test_authorize_remote_profile_stops_when_the_vault_prompt_is_cancelled(
    monkeypatch,
):
    sessions = FakeSessionManager()
    sessions.secret_names = ["client_secret"]
    sessions.vault_exists_value = True
    monkeypatch.setattr(
        remote_oauth_dialog,
        "ask_master_password",
        lambda parent, creating=False: None,
    )

    class UnexpectedDialog:
        def __init__(self, *args, **kwargs):
            raise AssertionError("OAuth dialog must not open")

    monkeypatch.setattr(
        remote_oauth_dialog, "OAuthAuthorizationDialog", UnexpectedDialog
    )

    assert authorize_remote_profile(None, sessions, FakeProfile()) is None


def test_authorize_remote_profile_reports_a_wrong_master_password(monkeypatch):
    sessions = FakeSessionManager()
    sessions.secret_names = ["client_secret"]
    sessions.vault_exists_value = True
    from app.remote.vault import RemoteVaultError

    sessions.unlock_error = RemoteVaultError("incorrect master password")
    warnings = []
    monkeypatch.setattr(
        remote_oauth_dialog,
        "ask_master_password",
        lambda parent, creating=False: "wrong",
    )
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args)),
    )

    assert authorize_remote_profile(None, sessions, FakeProfile()) is None
    assert warnings
    assert "incorrect master password" in warnings[0][-1]


def test_authorize_remote_profile_uses_the_keychain_without_a_prompt(
    monkeypatch,
):
    sessions = FakeSessionManager()
    sessions.secret_names = ["client_secret"]
    sessions.vault_exists_value = True
    sessions.keychain_value = True

    class FakeDialog:
        credential = "credential"
        error = None

        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(
        remote_oauth_dialog,
        "ask_master_password",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("prompted")),
    )
    monkeypatch.setattr(
        remote_oauth_dialog, "OAuthAuthorizationDialog", FakeDialog
    )

    assert authorize_remote_profile(None, sessions, FakeProfile()) == "credential"
