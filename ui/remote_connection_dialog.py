# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Dialog that creates a remote connection profile and opens it.

The dialog is built in code, like the settings pages, so the protocol list can
follow the remote file system plugins that are actually loaded. Passwords and
key passphrases are only returned to the caller; they are never written to
``settings.json``. An SFTP profile may reference a private key file; only the
path is saved with the profile.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import os

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from app.remote.paths import FTP, FTPS, REMOTE_SCHEMES, SFTP
from app.remote.profiles import (
    DEFAULT_PORTS,
    RemoteProfile,
    RemoteProfileError,
    normalize_profile,
)
from app.remote.ssh_config import profile_identity_file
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
        self._form = form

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

        self._private_key_row = form.rowCount()
        self.private_key_edit = QLineEdit()
        self.private_key_edit.setPlaceholderText("~/.ssh/id_ed25519")
        self.browse_key_button = QPushButton(
            translation_manager.translate("RemoteConnectionDialog", "Browse...")
        )
        key_layout = QHBoxLayout()
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.addWidget(self.private_key_edit, 1)
        key_layout.addWidget(self.browse_key_button)
        form.addRow(
            translation_manager.translate(
                "RemoteConnectionDialog", "Private key file:"
            ),
            key_layout,
        )

        self._ssh_config_row = form.rowCount()
        self.ssh_config_checkbox = QCheckBox(
            translation_manager.translate(
                "RemoteConnectionDialog", "Use ~/.ssh/config"
            )
        )
        form.addRow("", self.ssh_config_checkbox)

        self._agent_row = form.rowCount()
        self.use_agent_checkbox = QCheckBox(
            translation_manager.translate(
                "RemoteConnectionDialog", "Use SSH agent"
            )
        )
        form.addRow("", self.use_agent_checkbox)

        self._password_row = form.rowCount()
        self.password_label = QLabel(
            translation_manager.translate("RemoteConnectionDialog", "Password:")
        )
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow(self.password_label, self.password_edit)

        layout.addLayout(form)

        self.hint_label = QLabel()
        self.hint_label.setWordWrap(True)
        layout.addWidget(self.hint_label)

        self.remember_checkbox = QCheckBox()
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
        self.private_key_edit.textChanged.connect(
            self._update_credential_fields
        )
        self.browse_key_button.clicked.connect(self._browse_private_key)
        self.use_agent_checkbox.toggled.connect(
            self._on_use_agent_toggled
        )
        self.ssh_config_checkbox.toggled.connect(
            self._update_credential_fields
        )
        self.host_edit.textChanged.connect(self._update_credential_fields)
        self.port_spin.valueChanged.connect(self._update_credential_fields)
        self._on_protocol_changed()
        if profile is not None:
            self._fill_from_profile(profile)

    def _current_scheme(self) -> str:
        return self.protocol_combo.currentData() or self._schemes[0]

    def _on_protocol_changed(self):
        scheme = self._current_scheme()
        new_default = DEFAULT_PORTS.get(scheme, 21)
        if self.port_spin.value() in (self._last_default_port, 0):
            self.port_spin.setValue(new_default)
        self._last_default_port = new_default
        self._update_credential_fields()

    def _on_use_agent_toggled(self, checked):
        if checked:
            self.remember_checkbox.setChecked(False)
        self._update_credential_fields()

    def _effective_identity_file(self):
        if self._current_scheme() != SFTP:
            return ""
        return profile_identity_file(
            {
                "private_key": self.private_key_edit.text().strip(),
                "use_agent": self.use_agent_checkbox.isChecked(),
                "use_ssh_config": self.ssh_config_checkbox.isChecked(),
                "host": self.host_edit.text().strip(),
                "port": self.port_spin.value(),
                "username": self.username_edit.text().strip(),
            }
        )

    def _update_credential_fields(self):
        is_sftp = self._current_scheme() == SFTP
        use_agent = is_sftp and self.use_agent_checkbox.isChecked()
        self._form.setRowVisible(self._ssh_config_row, is_sftp)
        self._form.setRowVisible(self._agent_row, is_sftp)
        self._form.setRowVisible(
            self._private_key_row, is_sftp and not use_agent
        )
        self._form.setRowVisible(self._password_row, not use_agent)
        self.remember_checkbox.setVisible(not use_agent)
        if use_agent:
            self.hint_label.setText(
                translation_manager.translate(
                    "RemoteConnectionDialog",
                    "The connection authenticates with keys loaded in the "
                    "SSH agent.",
                )
            )
            return
        if is_sftp and self._effective_identity_file():
            self.password_label.setText(
                translation_manager.translate(
                    "RemoteConnectionDialog", "Key passphrase:"
                )
            )
            self.hint_label.setText(
                translation_manager.translate(
                    "RemoteConnectionDialog",
                    "Without the option below the password or passphrase is "
                    "kept in memory for this session only.",
                )
            )
            self.remember_checkbox.setText(
                translation_manager.translate(
                    "RemoteConnectionDialog",
                    "Remember passphrase in the encrypted vault",
                )
            )
        else:
            self.password_label.setText(
                translation_manager.translate(
                    "RemoteConnectionDialog", "Password:"
                )
            )
            self.hint_label.setText(
                translation_manager.translate(
                    "RemoteConnectionDialog",
                    "Without the option below the password is kept in memory "
                    "for this session only.",
                )
            )
            self.remember_checkbox.setText(
                translation_manager.translate(
                    "RemoteConnectionDialog",
                    "Remember password in the encrypted vault",
                )
            )

    def _browse_private_key(self):
        current = self.private_key_edit.text().strip()
        if current:
            start = os.path.dirname(os.path.expanduser(current)) or os.path.expanduser("~")
        else:
            start = os.path.expanduser("~")
        path, _selected_filter = QFileDialog.getOpenFileName(
            self,
            translation_manager.translate(
                "RemoteConnectionDialog", "Select Private Key"
            ),
            start,
        )
        if path:
            self.private_key_edit.setText(path)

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
        self.private_key_edit.setText(
            getattr(profile, "private_key", "") or ""
        )
        self.ssh_config_checkbox.setChecked(
            bool(getattr(profile, "use_ssh_config", False))
        )
        self.use_agent_checkbox.setChecked(
            bool(getattr(profile, "use_agent", False))
        )
        self.password_edit.clear()
        self.remember_checkbox.setChecked(False)
        self.save_checkbox.setChecked(True)
        self._update_credential_fields()

    def build_profile(self) -> RemoteProfile:
        scheme = self._current_scheme()
        use_agent = scheme == SFTP and self.use_agent_checkbox.isChecked()
        use_ssh_config = (
            scheme == SFTP and self.ssh_config_checkbox.isChecked()
        )
        private_key = (
            self.private_key_edit.text().strip()
            if scheme == SFTP and not use_agent
            else ""
        )
        profile = RemoteProfile(
            name=self.name_edit.text(),
            protocol=scheme,
            host=self.host_edit.text(),
            port=self.port_spin.value(),
            username=self.username_edit.text(),
            start_path=self.start_path_edit.text() or "/",
            private_key=private_key,
            use_agent=use_agent,
            use_ssh_config=use_ssh_config,
        )
        return normalize_profile(profile)

    def _validate_and_accept(self):
        try:
            profile = self.build_profile()
        except RemoteProfileError as error:
            QMessageBox.warning(self, translation_manager.translate("RemoteConnectionDialog", "Remote Connection"), str(error))
            return

        if profile.private_key and not os.path.isfile(
            os.path.expanduser(profile.private_key)
        ):
            QMessageBox.warning(
                self,
                translation_manager.translate(
                    "RemoteConnectionDialog", "Remote Connection"
                ),
                translation_manager.translate(
                    "RemoteConnectionDialog",
                    "Private key file not found: {path}",
                ).format(path=profile.private_key),
            )
            return

        if self.save_checkbox.isChecked() and self._profile_store is not None:
            try:
                profile = self._profile_store.save(profile)
            except RemoteProfileError as error:
                QMessageBox.warning(self, translation_manager.translate("RemoteConnectionDialog", "Remote Connection"), str(error))
                return

        self._result = (
            (profile, "" if profile.use_agent else self.password_edit.text())
        )
        self.accept()

    def get_connection(self):
        """Returns ``(profile, password)`` after ``accept()``, else ``None``."""
        return self._result

    def remembers_password(self) -> bool:
        """Whether the caller should store the credential in the encrypted vault."""
        return (
            self.remember_checkbox.isChecked()
            and not self.use_agent_checkbox.isChecked()
        )
