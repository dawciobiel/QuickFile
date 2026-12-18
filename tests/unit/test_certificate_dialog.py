# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Confirmation dialog for an unverified FTPS server certificate.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import threading

import pytest
from PyQt6.QtWidgets import QDialog

from app.translation_manager import translation_manager
from ui.certificate_dialog import CertificateDialog, CertificatePrompt

CERTIFICATE_INFO = {
    "host": "ftps.example:990",
    "hostname": "ftps.example",
    "port": 990,
    "subject": "CN=ftps.example,O=Example",
    "issuer": "CN=Example CA,O=Example",
    "fingerprint": "SHA256:exampleFingerprint",
}


def test_dialog_shows_the_host_issuer_and_fingerprint(qtbot):
    dialog = CertificateDialog(None, CERTIFICATE_INFO)
    qtbot.addWidget(dialog)

    assert dialog.windowTitle() == translation_manager.translate(
        "CertificateDialog", "Untrusted FTPS Certificate"
    )
    assert dialog.host_label.text() == CERTIFICATE_INFO["host"]
    assert dialog.issuer_label.text() == CERTIFICATE_INFO["issuer"]
    assert (
        dialog.fingerprint_label.text()
        == CERTIFICATE_INFO["fingerprint"]
    )
    assert CERTIFICATE_INFO["host"] in dialog.message_label.text()
    assert dialog.trust_button.text() == translation_manager.translate(
        "CertificateDialog", "Trust"
    )
    assert dialog.cancel_button.text() == translation_manager.translate(
        "CertificateDialog", "Cancel"
    )
    assert dialog.cancel_button.isDefault() is True
    assert dialog.trust_button.isDefault() is False


@pytest.mark.parametrize(
    "button_name, accepted",
    [("trust_button", True), ("cancel_button", False)],
)
def test_dialog_buttons_accept_or_reject(qtbot, button_name, accepted):
    dialog = CertificateDialog(None, CERTIFICATE_INFO)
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
def test_ask_returns_whether_the_certificate_was_trusted(
    qapp, monkeypatch, code, trusted
):
    monkeypatch.setattr(CertificateDialog, "exec", lambda self: code)

    assert CertificateDialog.ask(None, CERTIFICATE_INFO) is trusted


@pytest.mark.parametrize("trusted", [True, False])
def test_prompt_marshals_worker_requests_to_the_gui_thread(
    qtbot, monkeypatch, trusted
):
    main_thread = threading.get_ident()
    seen = []

    def fake_ask(parent, info):
        seen.append((threading.get_ident(), dict(info)))
        return trusted

    monkeypatch.setattr(
        CertificateDialog, "ask", staticmethod(fake_ask)
    )
    prompt = CertificatePrompt(None)
    result = {}

    def worker():
        try:
            result["value"] = prompt.confirm(CERTIFICATE_INFO)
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
    assert seen[0][1] == CERTIFICATE_INFO


def test_main_window_installs_the_certificate_prompt(main_window):
    window, _env = main_window
    sessions = window.folder_browser.remote_sessions

    assert sessions._certificate_prompt is not None
    assert getattr(sessions._certificate_prompt, "__self__", None) is (
        window.certificate_prompt
    )
