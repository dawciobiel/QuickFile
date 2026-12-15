# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog that creates a remote connection profile and opens it.

The dialog is built in code, like the settings pages, so the protocol list can
follow the remote file system plugins that are actually loaded. Passwords are
only returned to the caller; they are never written to ``settings.json``.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSpinBox,
    QVBoxLayout,
)

from app.remote.paths import FTP, FTPS, REMOTE_SCHEMES
from app.remote.profiles import (
    DEFAULT_PORTS,
    RemoteProfile,
    RemoteProfileError,
    normalize_profile,
)
from app.translation_manager import translation_manager


class RemoteConnectionDialog(QDialog):
    def __init__(
        self,
        parent=None,
        profile_store=None,
        available_schemes=None,
        profile: RemoteProfile | None = None,
    ):
        super().__init__(parent)
        self._profile_store = profile_store
        self._result = None
        self.setWindowTitle(translation_manager.translate("RemoteConnectionDialog", "Remote Connection"))
        self.setModal(True)

        if available_schemes is None:
            available_schemes = [FTP, FTPS]
        schemes = [
            scheme for scheme in available_schemes if scheme in REMOTE_SCHEMES
        ]
        if not schemes:
            schemes = [FTP, FTPS]
        self._schemes = schemes

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.profile_combo = QComboBox()
        self.profile_combo.addItem(translation_manager.translate("RemoteConnectionDialog", "New connection"), "")
        if profile_store is not None:
            for stored in profile_store.list_profiles():
                self.profile_combo.addItem(stored.name, stored.name)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_selected)
        form.addRow(translation_manager.translate("RemoteConnectionDialog", "Saved profiles:"), self.profile_combo)

        self.name_edit = QLineEdit()
        form.addRow(translation_manager.translate("RemoteConnectionDialog", "Name:"), self.name_edit)

        self.protocol_combo = QComboBox()
        for scheme in self._schemes:
            self.protocol_combo.addItem(scheme.upper(), scheme)
        form.addRow(translation_manager.translate("RemoteConnectionDialog", "Protocol:"), self.protocol_combo)

        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText(translation_manager.translate("RemoteConnectionDialog", "example.com"))
        form.addRow(translation_manager.translate("RemoteConnectionDialog", "Server:"), self.host_edit)

        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(DEFAULT_PORTS[FTP])
        form.addRow(translation_manager.translate("RemoteConnectionDialog", "Port:"), self.port_spin)

        self.username_edit = QLineEdit()
        form.addRow(translation_manager.translate("RemoteConnectionDialog", "User:"), self.username_edit)

        self.start_path_edit = QLineEdit("/")
        form.addRow(translation_manager.translate("RemoteConnectionDialog", "Start path:"), self.start_path_edit)

        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow(translation_manager.translate("RemoteConnectionDialog", "Password:"), self.password_edit)

        layout.addLayout(form)

        hint = QLabel(
            translation_manager.translate(
                "RemoteConnectionDialog",
                "Without the option below the password is kept in memory for this session only.",
            )
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.remember_checkbox = QCheckBox(
            translation_manager.translate(
                "RemoteConnectionDialog",
                "Remember password in the encrypted vault",
            )
        )
        self.remember_checkbox.setChecked(False)
        layout.addWidget(self.remember_checkbox)

        self.save_checkbox = QCheckBox(translation_manager.translate("RemoteConnectionDialog", "Save connection profile"))
        self.save_checkbox.setChecked(True)
        layout.addWidget(self.save_checkbox)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(translation_manager.translate("RemoteConnectionDialog", "Connect"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(translation_manager.translate("RemoteConnectionDialog", "Cancel"))
        buttons.accepted.connect(self._validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._last_default_port = DEFAULT_PORTS[FTP]
        self.protocol_combo.currentIndexChanged.connect(self._on_protocol_changed)
        self._on_protocol_changed()
        if profile is not None:
            self._fill_from_profile(profile)

    def _current_scheme(self) -> str:
        return self.protocol_combo.currentData() or self._schemes[0]

    def _on_protocol_changed(self):
        new_default = DEFAULT_PORTS.get(self._current_scheme(), 21)
        if self.port_spin.value() in (self._last_default_port, 0):
            self.port_spin.setValue(new_default)
        self._last_default_port = new_default

    def _on_profile_selected(self, index):
        if index <= 0 or self._profile_store is None:
            return
        name = self.profile_combo.itemData(index)
        stored = self._profile_store.get(name)
        if stored is not None:
            self._fill_from_profile(stored)

    def _fill_from_profile(self, profile):
        self.name_edit.setText(profile.name)
        scheme_index = self.protocol_combo.findData(profile.protocol)
        if scheme_index >= 0:
            self.protocol_combo.setCurrentIndex(scheme_index)
        self.host_edit.setText(profile.host)
        self.port_spin.setValue(profile.port)
        self.username_edit.setText(profile.username)
        self.start_path_edit.setText(profile.start_path)
        self.password_edit.clear()
        self.remember_checkbox.setChecked(False)
        self.save_checkbox.setChecked(True)

    def build_profile(self) -> RemoteProfile:
        profile = RemoteProfile(
            name=self.name_edit.text(),
            protocol=self._current_scheme(),
            host=self.host_edit.text(),
            port=self.port_spin.value(),
            username=self.username_edit.text(),
            start_path=self.start_path_edit.text() or "/",
        )
        return normalize_profile(profile)

    def _validate_and_accept(self):
        try:
            profile = self.build_profile()
        except RemoteProfileError as error:
            QMessageBox.warning(self, translation_manager.translate("RemoteConnectionDialog", "Remote Connection"), str(error))
            return

        if self.save_checkbox.isChecked() and self._profile_store is not None:
            try:
                profile = self._profile_store.save(profile)
            except RemoteProfileError as error:
                QMessageBox.warning(self, translation_manager.translate("RemoteConnectionDialog", "Remote Connection"), str(error))
                return

        self._result = (profile, self.password_edit.text())
        self.accept()

    def get_connection(self):
        """Returns ``(profile, password)`` after ``accept()``, else ``None``."""
        return self._result

    def remembers_password(self) -> bool:
        """Whether the caller should store the password in the encrypted vault."""
        return self.remember_checkbox.isChecked()
