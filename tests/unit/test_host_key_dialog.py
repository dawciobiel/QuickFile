# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Confirmation dialog for a previously unknown SSH host key.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import threading

import pytest
from PyQt6.QtWidgets import QDialog

from app.translation_manager import translation_manager
from ui.host_key_dialog import HostKeyDialog, HostKeyPrompt

HOST_KEY_INFO = {
    "host": "[server.example]:2222",
    "hostname": "server.example",
    "port": 2222,
    "key_type": "ssh-ed25519",
    "key_data": "AAAAC3NzaC1lZDI1NTE5AAAAIExample",
    "fingerprint": "SHA256:exampleFingerprint",
}


def test_dialog_shows_the_host_key_type_and_fingerprint(qtbot):
    dialog = HostKeyDialog(None, HOST_KEY_INFO)
    qtbot.addWidget(dialog)

    assert dialog.windowTitle() == translation_manager.translate(
        "HostKeyDialog", "Unknown SSH Host Key"
    )
    assert dialog.host_label.text() == HOST_KEY_INFO["host"]
    assert dialog.key_type_label.text() == HOST_KEY_INFO["key_type"]
    assert dialog.fingerprint_label.text() == HOST_KEY_INFO["fingerprint"]
    assert HOST_KEY_INFO["host"] in dialog.message_label.text()
    assert dialog.trust_button.text() == translation_manager.translate(
        "HostKeyDialog", "Trust"
    )
    assert dialog.cancel_button.text() == translation_manager.translate(
        "HostKeyDialog", "Cancel"
    )
    assert dialog.cancel_button.isDefault() is True
    assert dialog.trust_button.isDefault() is False


@pytest.mark.parametrize(
    "button_name, accepted",
    [("trust_button", True), ("cancel_button", False)],
)
def test_dialog_buttons_accept_or_reject(qtbot, button_name, accepted):
    dialog = HostKeyDialog(None, HOST_KEY_INFO)
    qtbot.addWidget(dialog)
    dialog.show()

    getattr(dialog, button_name).click()

    assert bool(dialog.result()) is accepted


@pytest.mark.parametrize(
    "code, trusted",
    [
        (QDialog.DialogCode.Accepted, True),
        (QDialog.DialogCode.Rejected, False),
    ],
)
def test_ask_returns_whether_the_key_was_trusted(
    qapp, monkeypatch, code, trusted
):
    monkeypatch.setattr(HostKeyDialog, "exec", lambda self: code)

    assert HostKeyDialog.ask(None, HOST_KEY_INFO) is trusted


@pytest.mark.parametrize("trusted", [True, False])
def test_prompt_marshals_worker_requests_to_the_gui_thread(
    qtbot, monkeypatch, trusted
):
    main_thread = threading.get_ident()
    seen = []

    def fake_ask(parent, info):
        seen.append((threading.get_ident(), dict(info)))
        return trusted

    monkeypatch.setattr(HostKeyDialog, "ask", staticmethod(fake_ask))
    prompt = HostKeyPrompt(None)
    result = {}

    def worker():
        try:
            result["value"] = prompt.confirm(HOST_KEY_INFO)
        finally:
            result["done"] = True

    thread = threading.Thread(target=worker)
    thread.start()
    qtbot.waitUntil(lambda: result.get("done") is True, timeout=3000)
    thread.join(timeout=2)

    assert thread.is_alive() is False
    assert result["value"] is trusted
    assert len(seen) == 1
    assert seen[0][0] == main_thread
    assert seen[0][1] == HOST_KEY_INFO


def test_main_window_installs_the_host_key_prompt(main_window):
    window, _env = main_window
    sessions = window.folder_browser.remote_sessions

    assert sessions._host_key_prompt is not None
    assert getattr(sessions._host_key_prompt, "__self__", None) is (
        window.host_key_prompt
    )
