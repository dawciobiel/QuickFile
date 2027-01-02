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
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from app.plugin_system.api import Capability, supports_capability
from app.plugin_settings import (
    PluginSettingsError,
    normalize_options,
    schema_for_plugin,
    secret_field_names,
    split_secret_options,
)
from app.remote.paths import (
    FTP,
    FTPS,
    GDRIVE,
    OAUTH_SCHEMES,
    REMOTE_SCHEMES,
    SFTP,
)
from app.remote.profiles import (
    DEFAULT_PORTS,
    RemoteProfile,
    RemoteProfileError,
    normalize_profile,
)
from app.remote.ssh_config import profile_identity_file
from app.remote.vault import RemoteVaultError, RemoteVaultLocked
from app.translation_manager import translation_manager
from ui.shared_drives_dialog import SharedDrivesDialog
from ui.vault_password_dialog import ask_master_password
from utils.formatters import format_size
from utils.plugin_settings_dialog import PluginSettingsDialog


class RemoteConnectionDialog(QDialog):
    def __init__(
        self,
        parent=None,
        profile_store=None,
        available_schemes=None,
        profile: RemoteProfile | None = None,
        settings_manager=None,
        plugin_manager=None,
        session_manager=None,
    ):
        super().__init__(parent)
        self._profile_store = profile_store
        self._settings_manager = settings_manager
        self._plugin_manager = plugin_manager
        self._session_manager = session_manager
        self._result = None
        self._oauth_credential = ""
        self._oauth_credential_scheme = ""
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

        self._host_row = form.rowCount()
        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText(translation_manager.translate("RemoteConnectionDialog", "example.com"))
        form.addRow(translation_manager.translate("RemoteConnectionDialog", "Server:"), self.host_edit)

        self._port_row = form.rowCount()
        self.port_spin = QSpinBox()
        self.port_spin.setRange(0, 65535)
        self.port_spin.setValue(DEFAULT_PORTS[FTP])
        form.addRow(translation_manager.translate("RemoteConnectionDialog", "Port:"), self.port_spin)

        self._username_row = form.rowCount()
        self.username_edit = QLineEdit()
        form.addRow(translation_manager.translate("RemoteConnectionDialog", "User:"), self.username_edit)

        self.start_path_edit = QLineEdit("/")
        form.addRow(translation_manager.translate("RemoteConnectionDialog", "Start path:"), self.start_path_edit)

        self._shared_drive_row = form.rowCount()
        self.shared_drive_edit = QLineEdit()
        self.shared_drive_edit.setPlaceholderText(
            translation_manager.translate(
                "RemoteConnectionDialog", "Leave empty for My Drive"
            )
        )
        self.load_shared_drives_button = QPushButton(
            translation_manager.translate(
                "RemoteConnectionDialog", "Load Shared Drives..."
            )
        )
        self.manage_shared_drives_button = QPushButton(
            translation_manager.translate(
                "RemoteConnectionDialog", "Manage Shared Drives..."
            )
        )
        shared_drive_layout = QHBoxLayout()
        shared_drive_layout.setContentsMargins(0, 0, 0, 0)
        shared_drive_layout.addWidget(self.shared_drive_edit, 1)
        shared_drive_layout.addWidget(self.load_shared_drives_button)
        shared_drive_layout.addWidget(self.manage_shared_drives_button)
        form.addRow(
            translation_manager.translate(
                "RemoteConnectionDialog", "Shared Drive ID:"
            ),
            shared_drive_layout,
        )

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

        self.plugin_settings_button = QPushButton(
            translation_manager.translate(
                "RemoteConnectionDialog", "Plugin settings..."
            )
        )
        self.plugin_settings_button.clicked.connect(
            self._open_plugin_settings
        )
        layout.addWidget(self.plugin_settings_button)

        self.account_info_button = QPushButton(
            translation_manager.translate(
                "RemoteConnectionDialog", "Account Info..."
            )
        )
        self.account_info_button.clicked.connect(self._load_account_info)
        layout.addWidget(self.account_info_button)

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
        self.load_shared_drives_button.clicked.connect(
            self._load_shared_drives
        )
        self.manage_shared_drives_button.clicked.connect(
            self._manage_shared_drives
        )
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

    def _plugin_for_scheme(self, scheme: str):
        if self._plugin_manager is None:
            return None
        getter = getattr(
            self._plugin_manager, "get_remote_filesystem_plugin", None
        )
        if not callable(getter):
            return None
        try:
            return getter(scheme)
        except Exception:  # noqa: BLE001 - fall back to built-in knowledge
            return None

    def _is_oauth_scheme(self, scheme: str) -> bool:
        plugin = self._plugin_for_scheme(scheme)
        getter = getattr(plugin, "get_auth_mode", None)
        if callable(getter):
            try:
                return str(getter(scheme) or "").lower() == "oauth"
            except Exception:  # noqa: BLE001
                pass
        return scheme in OAUTH_SCHEMES

    def _schema_for_scheme(self, scheme: str):
        plugin = self._plugin_for_scheme(scheme)
        if plugin is None:
            return None, None
        return plugin, schema_for_plugin(plugin)

    def _load_plugin_secrets(self, plugin_id, schema):
        """Loads stored secret options; returns ``None`` if cancelled."""
        secrets = {}
        names = secret_field_names(schema)
        if not names or self._session_manager is None:
            return secrets
        if not self._session_manager.vault_exists():
            return secrets
        if not self._session_manager.vault_unlocked():
            if not self._session_manager.try_unlock_from_keychain():
                master_password = ask_master_password(self, creating=False)
                if master_password is None:
                    return None
                try:
                    self._session_manager.unlock_vault(master_password)
                except RemoteVaultError as error:
                    QMessageBox.warning(
                        self,
                        translation_manager.translate(
                            "RemoteConnectionDialog", "Encrypted Vault"
                        ),
                        str(error),
                    )
                    return None
        for name in names:
            try:
                value = self._session_manager.saved_plugin_secret(
                    plugin_id, name
                )
            except RemoteVaultError:
                continue
            if value is not None:
                secrets[name] = value
        return secrets

    def _store_plugin_secrets(self, plugin_id, updates):
        """Stores changed plugin secrets; returns whether saving may proceed."""
        sessions = self._session_manager
        if sessions is None:
            QMessageBox.warning(
                self,
                translation_manager.translate(
                    "RemoteConnectionDialog", "Encrypted Vault"
                ),
                translation_manager.translate(
                    "RemoteVault", "The password vault is not available."
                ),
            )
            return False
        master_password = None
        try:
            vault_exists = sessions.vault_exists()
            vault_unlocked = sessions.vault_unlocked()
            if any(updates.values()):
                if not vault_exists:
                    master_password = ask_master_password(
                        self, creating=True
                    )
                    if master_password is None:
                        return False
                elif not vault_unlocked:
                    if not sessions.try_unlock_from_keychain():
                        master_password = ask_master_password(
                            self, creating=False
                        )
                        if master_password is None:
                            return False
            elif vault_exists and not vault_unlocked:
                if not sessions.try_unlock_from_keychain():
                    master_password = ask_master_password(
                        self, creating=False
                    )
                    if master_password is None:
                        return False
            if (
                master_password is not None
                and vault_exists
                and not sessions.vault_unlocked()
            ):
                sessions.unlock_vault(master_password)
            for name, value in updates.items():
                if value:
                    sessions.remember_plugin_secret(
                        plugin_id, name, value, master_password
                    )
                else:
                    sessions.forget_plugin_secret(plugin_id, name)
        except RemoteVaultError as error:
            QMessageBox.warning(
                self,
                translation_manager.translate(
                    "RemoteConnectionDialog", "Encrypted Vault"
                ),
                str(error),
            )
            return False
        return True

    def _open_plugin_settings(self):
        plugin, schema = self._schema_for_scheme(self._current_scheme())
        if plugin is None or not schema:
            return
        if self._settings_manager is None:
            return
        plugin_id = (getattr(plugin, "metadata", None) or {}).get("id")
        if not plugin_id:
            return
        try:
            stored = self._settings_manager.get_plugin_settings(plugin_id)
            normalized = normalize_options(schema, stored)
            public_options, _stored_secrets = split_secret_options(
                schema, normalized
            )
            current_secrets = self._load_plugin_secrets(plugin_id, schema)
            if current_secrets is None:
                return
            options = dict(public_options)
            for name in secret_field_names(schema):
                options.pop(name, None)
            options.update(current_secrets)
            dialog = PluginSettingsDialog(
                self, plugin.get_name(), schema, options
            )
        except PluginSettingsError:
            QMessageBox.warning(
                self,
                translation_manager.translate(
                    "PluginSettings", "Invalid settings"
                ),
                translation_manager.translate(
                    "PluginSettings",
                    "This plugin has an invalid settings schema.",
                ),
            )
            return
        if dialog.exec() == QDialog.DialogCode.Accepted:
            edited = dialog.get_options()
            public_options, secrets = split_secret_options(schema, edited)
            updates = {
                name: value
                for name, value in secrets.items()
                if (current_secrets.get(name, "") or "") != value
            }
            if updates and not self._store_plugin_secrets(
                plugin_id, updates
            ):
                return
            self._settings_manager.set_plugin_settings(
                plugin_id, public_options
            )
            self._oauth_credential = ""
            self._oauth_credential_scheme = ""

    def _resolve_oauth_credential(self, profile):
        """Returns ``(credential, may_authorize)`` for a Google Drive profile."""
        if (
            self._oauth_credential
            and self._oauth_credential_scheme == profile.protocol
        ):
            return self._oauth_credential, True
        sessions = self._session_manager
        if sessions is None:
            return "", False
        try:
            stored = sessions.saved_password(profile)
        except RemoteVaultLocked:
            master_password = ask_master_password(self, creating=False)
            if master_password is None:
                return "", False
            try:
                stored = sessions.saved_password(profile, master_password)
            except RemoteVaultError as error:
                QMessageBox.warning(
                    self,
                    translation_manager.translate(
                        "RemoteConnectionDialog", "Encrypted Vault"
                    ),
                    str(error),
                )
                return "", False
        except RemoteVaultError as error:
            QMessageBox.warning(
                self,
                translation_manager.translate(
                    "RemoteConnectionDialog", "Encrypted Vault"
                ),
                str(error),
            )
            return "", False
        if stored:
            return stored, True
        return "", True

    def _show_shared_drive_error(self, error):
        QMessageBox.warning(
            self,
            translation_manager.translate(
                "RemoteConnectionDialog", "Remote Connection"
            ),
            translation_manager.translate(
                "RemoteConnectionDialog",
                "Could not load Shared Drives: {error}",
            ).format(error=error),
        )

    def _load_shared_drives(self):
        plugin = self._plugin_for_scheme(GDRIVE)
        loader = getattr(plugin, "list_shared_drives", None)
        if not callable(loader) or self._session_manager is None:
            return
        profile_name = self.name_edit.text().strip() or "Google Drive"
        profile = RemoteProfile(
            name=profile_name, protocol=GDRIVE, host="", port=0
        )
        credential, may_authorize = self._resolve_oauth_credential(profile)
        if not credential:
            if not may_authorize:
                return
            from ui.remote_oauth_dialog import authorize_remote_profile

            credential = authorize_remote_profile(
                self, self._session_manager, profile
            )
            if not credential:
                return
        credential = str(credential)
        self._oauth_credential = credential
        self._oauth_credential_scheme = GDRIVE

        configured = None
        getter = getattr(self._session_manager, "configured_plugin", None)
        if callable(getter):
            try:
                configured = getter(GDRIVE)
            except Exception as error:  # noqa: BLE001 - shown to the user
                self._show_shared_drive_error(error)
                return
        load = getattr(configured, "list_shared_drives", None)
        if not callable(load):
            load = loader
        try:
            drives = load(credential)
        except Exception as error:  # noqa: BLE001 - shown to the user
            self._show_shared_drive_error(error)
            return

        drive_entries = []
        if isinstance(drives, list):
            for item in drives:
                if not isinstance(item, dict):
                    continue
                drive_id = str(item.get("id") or "").strip()
                if not drive_id:
                    continue
                name = str(item.get("name") or drive_id)
                drive_entries.append((drive_id, name))

        items = [
            translation_manager.translate(
                "RemoteConnectionDialog", "My Drive"
            )
        ]
        items.extend(
            f"{name} ({drive_id})" for drive_id, name in drive_entries
        )
        current_id = self.shared_drive_edit.text().strip()
        current_index = 0
        for index, (drive_id, _name) in enumerate(
            drive_entries, start=1
        ):
            if drive_id == current_id:
                current_index = index
                break
        choice, accepted = QInputDialog.getItem(
            self,
            translation_manager.translate(
                "RemoteConnectionDialog", "Select Shared Drive"
            ),
            translation_manager.translate(
                "RemoteConnectionDialog",
                "Select a Shared Drive for this profile:",
            ),
            items,
            current_index,
            False,
        )
        if not accepted:
            return
        try:
            selected = items.index(choice)
        except ValueError:
            return
        if selected == 0:
            self.shared_drive_edit.clear()
        else:
            self.shared_drive_edit.setText(drive_entries[selected - 1][0])

    def _show_manage_shared_drives_error(self, error):
        QMessageBox.warning(
            self,
            translation_manager.translate(
                "RemoteConnectionDialog", "Remote Connection"
            ),
            translation_manager.translate(
                "RemoteConnectionDialog",
                "Could not open Shared Drive management: {error}",
            ).format(error=error),
        )

    def _manage_shared_drives(self, checked=False):
        """Opens the Shared Drive management dialog with the saved credential."""
        plugin = self._plugin_for_scheme(GDRIVE)
        if (
            self._session_manager is None
            or not callable(getattr(plugin, "list_shared_drives", None))
            or not callable(getattr(plugin, "create_filesystem", None))
        ):
            return False
        profile_name = self.name_edit.text().strip() or "Google Drive"
        profile = RemoteProfile(
            name=profile_name, protocol=GDRIVE, host="", port=0
        )
        credential, may_authorize = self._resolve_oauth_credential(profile)
        if not credential:
            if not may_authorize:
                return False
            from ui.remote_oauth_dialog import authorize_remote_profile

            credential = authorize_remote_profile(
                self, self._session_manager, profile
            )
            if not credential:
                return False
        credential = str(credential)
        self._oauth_credential = credential
        self._oauth_credential_scheme = GDRIVE

        configured = plugin
        getter = getattr(self._session_manager, "configured_plugin", None)
        if callable(getter):
            try:
                configured = getter(GDRIVE)
            except Exception as error:  # noqa: BLE001 - shown to the user
                self._show_manage_shared_drives_error(error)
                return False
        factory = getattr(configured, "create_filesystem", None)
        if not callable(factory):
            factory = getattr(plugin, "create_filesystem", None)
        if not callable(factory):
            return False
        try:
            filesystem = factory(profile.to_dict(), credential)
        except Exception as error:  # noqa: BLE001 - shown to the user
            self._show_manage_shared_drives_error(error)
            return False
        try:
            if not supports_capability(
                filesystem, Capability.REMOTE_SHARED_DRIVES
            ):
                QMessageBox.warning(
                    self,
                    translation_manager.translate(
                        "RemoteConnectionDialog", "Remote Connection"
                    ),
                    translation_manager.translate(
                        "RemoteConnectionDialog",
                        "This remote file system does not support Shared "
                        "Drives.",
                    ),
                )
                return False
            dialog = SharedDrivesDialog(self, filesystem=filesystem)
            dialog.exec()
            return True
        finally:
            closer = getattr(filesystem, "close", None)
            if callable(closer):
                closer()

    def _show_account_info_error(self, error):
        QMessageBox.warning(
            self,
            translation_manager.translate(
                "RemoteConnectionDialog", "Remote Connection"
            ),
            translation_manager.translate(
                "RemoteConnectionDialog",
                "Could not load account information: {error}",
            ).format(error=error),
        )

    def _format_account_info(self, info) -> str:
        lines = []
        display_name = str(getattr(info, "display_name", "") or "")
        email = str(getattr(info, "email", "") or "")
        if display_name:
            lines.append(
                translation_manager.translate(
                    "RemoteConnectionDialog", "Account: {name}"
                ).format(name=display_name)
            )
        if email:
            lines.append(
                translation_manager.translate(
                    "RemoteConnectionDialog", "E-mail: {email}"
                ).format(email=email)
            )
        usage = getattr(info, "storage_usage", 0) or 0
        limit = getattr(info, "storage_limit", None)
        if limit is None:
            lines.append(
                translation_manager.translate(
                    "RemoteConnectionDialog",
                    "Storage used: {usage} (unlimited)",
                ).format(usage=format_size(usage))
            )
        else:
            lines.append(
                translation_manager.translate(
                    "RemoteConnectionDialog",
                    "Storage used: {usage} of {limit}",
                ).format(
                    usage=format_size(usage), limit=format_size(limit)
                )
            )
        drive_usage = getattr(info, "storage_usage_in_drive", 0) or 0
        if drive_usage:
            lines.append(
                translation_manager.translate(
                    "RemoteConnectionDialog", "Drive usage: {usage}"
                ).format(usage=format_size(drive_usage))
            )
        trash_usage = (
            getattr(info, "storage_usage_in_drive_trash", 0) or 0
        )
        if trash_usage:
            lines.append(
                translation_manager.translate(
                    "RemoteConnectionDialog", "Trash usage: {usage}"
                ).format(usage=format_size(trash_usage))
            )
        if not lines:
            lines.append(
                translation_manager.translate(
                    "RemoteConnectionDialog",
                    "No account information is available.",
                )
            )
        return "\n".join(lines)

    def _load_account_info(self):
        if self._session_manager is None:
            return
        profile_name = self.name_edit.text().strip() or "Google Drive"
        profile = RemoteProfile(
            name=profile_name, protocol=GDRIVE, host="", port=0
        )
        credential, may_authorize = self._resolve_oauth_credential(profile)
        if not credential:
            if not may_authorize:
                return
            from ui.remote_oauth_dialog import authorize_remote_profile

            credential = authorize_remote_profile(
                self, self._session_manager, profile
            )
            if not credential:
                return
        credential = str(credential)
        self._oauth_credential = credential
        self._oauth_credential_scheme = GDRIVE
        try:
            info = self._session_manager.account_info(profile, credential)
        except Exception as error:  # noqa: BLE001 - shown to the user
            self._show_account_info_error(error)
            return
        QMessageBox.information(
            self,
            translation_manager.translate(
                "RemoteConnectionDialog", "Google Drive Account"
            ),
            self._format_account_info(info),
        )

    def _on_protocol_changed(self):
        scheme = self._current_scheme()
        self._oauth_credential = ""
        self._oauth_credential_scheme = ""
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
        scheme = self._current_scheme()
        is_oauth = self._is_oauth_scheme(scheme)
        plugin, schema = self._schema_for_scheme(scheme)
        self.plugin_settings_button.setVisible(
            bool(schema) and self._settings_manager is not None
        )
        self._form.setRowVisible(self._host_row, not is_oauth)
        self._form.setRowVisible(self._port_row, not is_oauth)
        self._form.setRowVisible(self._username_row, not is_oauth)
        self._form.setRowVisible(
            self._shared_drive_row, scheme == GDRIVE and is_oauth
        )
        can_manage_shared_drives = (
            scheme == GDRIVE
            and is_oauth
            and self._session_manager is not None
            and callable(getattr(plugin, "list_shared_drives", None))
            and callable(getattr(plugin, "create_filesystem", None))
        )
        self.load_shared_drives_button.setVisible(
            scheme == GDRIVE
            and is_oauth
            and self._session_manager is not None
            and callable(getattr(plugin, "list_shared_drives", None))
        )
        self.manage_shared_drives_button.setVisible(can_manage_shared_drives)
        self.account_info_button.setVisible(
            scheme == GDRIVE
            and is_oauth
            and self._session_manager is not None
        )
        if is_oauth:
            self._form.setRowVisible(self._ssh_config_row, False)
            self._form.setRowVisible(self._agent_row, False)
            self._form.setRowVisible(self._private_key_row, False)
            self._form.setRowVisible(self._password_row, False)
            self.remember_checkbox.setVisible(True)
            self.hint_label.setText(
                translation_manager.translate(
                    "RemoteConnectionDialog",
                    "Configure the OAuth client in Plugin settings, then "
                    "connect to authorize in your browser.",
                )
            )
            self.remember_checkbox.setText(
                translation_manager.translate(
                    "RemoteConnectionDialog",
                    "Remember authorization in the encrypted vault",
                )
            )
            return
        is_sftp = scheme == SFTP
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
        self._oauth_credential = ""
        self._oauth_credential_scheme = ""
        self.name_edit.setText(profile.name)
        scheme_index = self.protocol_combo.findData(profile.protocol)
        if scheme_index >= 0:
            self.protocol_combo.setCurrentIndex(scheme_index)
        self.host_edit.setText(profile.host)
        self.port_spin.setValue(profile.port)
        self.username_edit.setText(profile.username)
        self.start_path_edit.setText(profile.start_path)
        self.shared_drive_edit.setText(
            getattr(profile, "shared_drive_id", "") or ""
        )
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
        is_oauth = self._is_oauth_scheme(scheme)
        use_agent = (
            scheme == SFTP
            and not is_oauth
            and self.use_agent_checkbox.isChecked()
        )
        use_ssh_config = (
            scheme == SFTP
            and not is_oauth
            and self.ssh_config_checkbox.isChecked()
        )
        private_key = (
            self.private_key_edit.text().strip()
            if scheme == SFTP and not is_oauth and not use_agent
            else ""
        )
        profile = RemoteProfile(
            name=self.name_edit.text(),
            protocol=scheme,
            host="" if is_oauth else self.host_edit.text(),
            port=0 if is_oauth else self.port_spin.value(),
            username="" if is_oauth else self.username_edit.text(),
            start_path=self.start_path_edit.text() or "/",
            private_key=private_key,
            use_agent=use_agent,
            use_ssh_config=use_ssh_config,
            shared_drive_id=(
                self.shared_drive_edit.text().strip()
                if scheme == GDRIVE and is_oauth
                else ""
            ),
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

        if self._is_oauth_scheme(profile.protocol):
            credential = (
                self._oauth_credential
                if self._oauth_credential_scheme == profile.protocol
                else ""
            )
        elif profile.use_agent:
            credential = ""
        else:
            credential = self.password_edit.text()
        self._result = (profile, credential)
        self.accept()

    def get_connection(self):
        """Returns ``(profile, password)`` after ``accept()``, else ``None``."""
        return self._result

    def remembers_password(self) -> bool:
        """Whether the caller should store the credential in the encrypted vault."""
        if self._is_oauth_scheme(self._current_scheme()):
            return self.remember_checkbox.isChecked()
        return (
            self.remember_checkbox.isChecked()
            and not self.use_agent_checkbox.isChecked()
        )
