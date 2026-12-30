# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Live remote connections shared by the browser panels.

The session manager keeps one provider per profile for the lifetime of the
process. Profiles on disk never contain a password. A password either comes
from the encrypted :class:`RemotePasswordVault`, when the user opted in, or is
asked for interactively and lives only inside the provider object.
"""

from __future__ import annotations

import logging

from app.plugin_settings import schema_for_plugin, secret_field_names
from app.plugin_system.api import RemoteAuthenticationError
from app.remote.profiles import RemoteProfile, RemoteProfileStore
from app.remote.vault import (
    RemotePasswordVault,
    RemoteVaultError,
    RemoteVaultLocked,
)
from app.translation_manager import translation_manager


class RemoteSessionError(RuntimeError):
    """A remote profile cannot be opened or used."""


class RemoteSessionManager:
    def __init__(
        self,
        plugin_manager,
        profile_store: RemoteProfileStore,
        vault: RemotePasswordVault | None = None,
        keychain=None,
        host_key_prompt=None,
        certificate_prompt=None,
        settings_manager=None,
    ):
        self._plugin_manager = plugin_manager
        self._profile_store = profile_store
        self._vault = vault
        self._keychain = keychain
        self._host_key_prompt = host_key_prompt
        self._certificate_prompt = certificate_prompt
        self._settings_manager = settings_manager
        self._sessions = {}

    def _plugin_for(self, scheme: str):
        plugin = self._plugin_manager.get_remote_filesystem_plugin(scheme)
        if plugin is None:
            raise RemoteSessionError(
                translation_manager.translate(
                    "RemoteSession",
                    "No remote file system plugin handles '{protocol}'.",
                ).format(protocol=scheme)
            )
        self._configure_plugin(plugin)
        return plugin

    def _configure_plugin(self, plugin) -> None:
        configure = getattr(plugin, "configure", None)
        if not callable(configure):
            return
        metadata = getattr(plugin, "metadata", None) or {}
        plugin_id = metadata.get("id")
        schema = schema_for_plugin(plugin)
        secret_names = secret_field_names(schema)
        options = {}
        if self._settings_manager is not None and plugin_id:
            try:
                options = dict(
                    self._settings_manager.get_plugin_settings(plugin_id)
                    or {}
                )
            except Exception:  # noqa: BLE001 - a broken settings store must not block
                logging.warning(
                    "Could not read plugin settings for %s", plugin_id,
                    exc_info=True,
                )
        # Secrets never come from settings.json, even if an older version
        # stored one there; they are read from the unlocked vault only.
        for name in secret_names:
            options.pop(name, None)
        if (
            plugin_id
            and secret_names
            and self._vault is not None
            and self._vault.exists()
            and self._vault.is_unlocked
        ):
            for name in secret_names:
                try:
                    value = self._vault.get_plugin_secret(plugin_id, name)
                except RemoteVaultError:
                    continue
                if value is not None:
                    options[name] = value
        configure(dict(options))

    def configured_plugin(self, scheme: str):
        """Returns the remote plugin for ``scheme`` with its settings applied."""
        return self._plugin_for(scheme)

    def plugin_secret_names(self, scheme: str) -> list[str]:
        """Secret option names declared by the plugin for a scheme."""
        getter = getattr(
            self._plugin_manager, "get_remote_filesystem_plugin", None
        )
        if not callable(getter):
            return []
        try:
            plugin = getter(scheme)
        except Exception:  # noqa: BLE001 - keep existing schemes working
            return []
        if plugin is None:
            return []
        return secret_field_names(schema_for_plugin(plugin))

    def auth_mode(self, scheme: str) -> str:
        """Returns the authentication mode declared by a scheme's plugin."""
        try:
            plugin = self._plugin_manager.get_remote_filesystem_plugin(
                scheme
            )
        except Exception:  # noqa: BLE001 - fall back to password flow
            plugin = None
        if plugin is None:
            return "password"
        getter = getattr(plugin, "get_auth_mode", None)
        if not callable(getter):
            return "password"
        try:
            return str(getter(scheme) or "password").lower()
        except Exception:  # noqa: BLE001 - keep existing schemes working
            logging.warning(
                "Could not read the authentication mode for '%s'", scheme,
                exc_info=True,
            )
            return "password"

    def requires_oauth(self, scheme: str) -> bool:
        return self.auth_mode(scheme) == "oauth"

    def authorize(self, profile: RemoteProfile, cancel_event=None) -> str:
        """Runs a plugin's interactive authorization and returns its credential."""
        plugin = self._plugin_for(profile.protocol)
        authorize = getattr(plugin, "authorize", None)
        if not callable(authorize):
            raise RemoteSessionError(
                translation_manager.translate(
                    "RemoteSession",
                    "The remote file system plugin does not support interactive authorization.",
                )
            )
        try:
            return authorize(profile.to_dict(), cancel_event=cancel_event)
        except Exception as error:
            raise RemoteSessionError(
                translation_manager.translate(
                    "RemoteSession",
                    "Could not authorize remote connection '{profile}': {error}",
                ).format(profile=profile.name, error=error)
            ) from error

    def _install_prompts(self, filesystem) -> None:
        host_key_setter = getattr(filesystem, "set_host_key_prompt", None)
        if callable(host_key_setter):
            host_key_setter(self._host_key_prompt)
        certificate_setter = getattr(
            filesystem, "set_certificate_prompt", None
        )
        if callable(certificate_setter):
            certificate_setter(self._certificate_prompt)

    def set_host_key_prompt(self, prompt) -> None:
        """Installs the callback that confirms unknown SSH host keys.

        The callback is forwarded to every provider that supports it, both
        already-open sessions and sessions opened later.
        """
        self._host_key_prompt = prompt
        for filesystem in self._sessions.values():
            setter = getattr(filesystem, "set_host_key_prompt", None)
            if callable(setter):
                setter(prompt)

    def set_certificate_prompt(self, prompt) -> None:
        """Installs the callback that confirms untrusted FTPS certificates.

        The callback is forwarded to every provider that supports it, both
        already-open sessions and sessions opened later.
        """
        self._certificate_prompt = prompt
        for filesystem in self._sessions.values():
            setter = getattr(filesystem, "set_certificate_prompt", None)
            if callable(setter):
                setter(prompt)

    @property
    def vault(self) -> RemotePasswordVault | None:
        return self._vault

    @property
    def keychain(self):
        return self._keychain

    def vault_exists(self) -> bool:
        return self._vault is not None and self._vault.exists()

    def vault_unlocked(self) -> bool:
        return self._vault is not None and self._vault.is_unlocked

    def _ensure_vault_unlocked(
        self, master_password: str | None = None, *, create_missing: bool = False
    ) -> RemotePasswordVault:
        vault = self._require_vault()
        if not vault.exists():
            if not create_missing:
                raise RemoteVaultLocked(
                    translation_manager.translate(
                        "RemoteVault", "The password vault is locked."
                    )
                )
            if master_password is None:
                raise RemoteVaultError(
                    translation_manager.translate(
                        "RemoteVault",
                        "A master password is required to create the vault.",
                    )
                )
            vault.create(master_password)
            self._remember_master_password(master_password)
            return vault
        if not vault.is_unlocked:
            if master_password is not None:
                vault.unlock(master_password)
                self._remember_master_password(master_password)
            elif not self.try_unlock_from_keychain():
                raise RemoteVaultLocked(
                    translation_manager.translate(
                        "RemoteVault", "The password vault is locked."
                    )
                )
        return vault

    def _remember_master_password(self, master_password: str | None) -> None:
        if master_password and self._keychain is not None:
            self._keychain.remember(master_password)

    def try_unlock_from_keychain(self) -> bool:
        """Unlocks the vault with the password stored in the OS keychain.

        Returns ``False`` when the keychain is disabled, empty or holds a
        password that no longer opens the vault. A stale entry is removed so
        the caller can ask the user for the master password.
        """
        vault = self._vault
        if vault is None:
            return False
        if vault.is_unlocked:
            return True
        if not vault.exists() or self._keychain is None:
            return False
        master_password = self._keychain.recall()
        if not master_password:
            return False
        try:
            vault.unlock(master_password)
        except RemoteVaultError as error:
            logging.info(
                "The master password in the system keychain cannot open "
                "the vault: %s",
                error,
            )
            self._keychain.forget()
            return False
        logging.info("Unlocked the password vault with the system keychain.")
        return True

    def _require_vault(self) -> RemotePasswordVault:
        if self._vault is None:
            raise RemoteVaultError(
                translation_manager.translate(
                    "RemoteVault", "The password vault is not available."
                )
            )
        return self._vault

    def create_vault(self, master_password: str) -> None:
        self._require_vault().create(master_password)
        self._remember_master_password(master_password)

    def unlock_vault(self, master_password: str) -> None:
        self._require_vault().unlock(master_password)
        self._remember_master_password(master_password)

    def lock_vault(self, forget_keychain: bool = True) -> None:
        """Locks the vault and, when it was open, removes its keychain entry.

        ``close_all`` passes ``forget_keychain=False``: quitting the
        application must not discard the cached master password, otherwise
        the keychain could never unlock the vault on the next launch.
        """
        if self._vault is None:
            return
        was_unlocked = self._vault.is_unlocked
        self._vault.lock()
        if was_unlocked and forget_keychain and self._keychain is not None:
            self._keychain.forget()

    def destroy_vault(self) -> None:
        self._require_vault().destroy()
        if self._keychain is not None:
            self._keychain.forget()

    def change_vault_master_password(self, new_master_password: str) -> None:
        self._require_vault().change_master_password(new_master_password)
        self._remember_master_password(new_master_password)

    def saved_password_entries(self) -> list[tuple[str, str]]:
        """Lists stored profiles; requires an existing, unlocked vault."""
        vault = self._require_vault()
        if not vault.exists():
            return []
        return vault.list_entries()

    def remove_saved_password(self, protocol: str, profile_name: str) -> bool:
        vault = self._require_vault()
        if not vault.exists():
            return False
        return vault.delete(protocol, profile_name)

    def saved_password(
        self, profile: RemoteProfile, master_password: str | None = None
    ) -> str | None:
        """Returns a stored password, unlocking the vault when needed."""
        if self._vault is None or not self._vault.exists():
            return None
        vault = self._ensure_vault_unlocked(master_password)
        return vault.get(profile.protocol, profile.name)

    def remember_password(
        self,
        profile: RemoteProfile,
        password: str,
        master_password: str | None = None,
    ) -> None:
        """Stores a password, creating or unlocking the vault when needed."""
        vault = self._ensure_vault_unlocked(
            master_password, create_missing=True
        )
        vault.set(profile.protocol, profile.name, password)

    def saved_plugin_secret(
        self,
        plugin_id: str,
        name: str,
        master_password: str | None = None,
    ) -> str | None:
        """Returns a plugin secret, unlocking the vault when needed."""
        if self._vault is None or not self._vault.exists():
            return None
        vault = self._ensure_vault_unlocked(master_password)
        return vault.get_plugin_secret(plugin_id, name)

    def remember_plugin_secret(
        self,
        plugin_id: str,
        name: str,
        value: str,
        master_password: str | None = None,
    ) -> None:
        """Stores a plugin secret, creating or unlocking the vault when needed."""
        vault = self._ensure_vault_unlocked(
            master_password, create_missing=True
        )
        vault.set_plugin_secret(plugin_id, name, value)

    def forget_plugin_secret(self, plugin_id: str, name: str) -> bool:
        """Removes a plugin secret; returns whether one was stored."""
        if self._vault is None or not self._vault.exists():
            return False
        if not self._vault.is_unlocked and not self.try_unlock_from_keychain():
            return False
        return self._vault.delete_plugin_secret(plugin_id, name)

    def forget_password(self, profile: RemoteProfile) -> bool:
        """Removes a stored password; returns whether one was stored."""
        if self._vault is None or not self._vault.exists():
            return False
        if not self._vault.is_unlocked:
            return False
        return self._vault.delete(profile.protocol, profile.name)

    def has_session(self, scheme: str, profile_name: str) -> bool:
        return (scheme, profile_name.casefold()) in self._sessions

    def profile_for(self, scheme: str, profile_name: str) -> RemoteProfile | None:
        profile = self._profile_store.get(profile_name)
        if profile is None or profile.protocol != scheme:
            return None
        return profile

    def open(self, profile: RemoteProfile, password: str = ""):
        """Creates and stores a provider; connecting happens on first use."""
        key = (profile.protocol, profile.name.casefold())
        existing = self._sessions.get(key)
        if existing is not None:
            return existing

        plugin = self._plugin_for(profile.protocol)

        try:
            filesystem = plugin.create_filesystem(profile.to_dict(), password)
        except Exception as error:
            raise RemoteSessionError(
                translation_manager.translate("RemoteSession", "Could not open remote connection '{profile}': {error}").format(
                    profile=profile.name, error=error
                )
            ) from error

        self._install_prompts(filesystem)
        self._sessions[key] = filesystem
        logging.info(
            "Opened remote session for %s (%s)", profile.name, profile.protocol
        )
        return filesystem

    def register(self, scheme: str, profile_name: str, filesystem) -> None:
        """Injects a provider; used by tests and future local providers."""
        self._sessions[(scheme, profile_name.casefold())] = filesystem

    def get(self, scheme: str, profile_name: str):
        return self._sessions.get((scheme, profile_name.casefold()))

    def listdir(self, scheme: str, profile_name: str, path: str):
        filesystem = self.get(scheme, profile_name)
        if filesystem is None:
            raise RemoteSessionError(
                translation_manager.translate("RemoteSession", "Connection '{profile}' is not open.").format(profile=profile_name)
            )
        try:
            return filesystem.listdir(path)
        except RemoteAuthenticationError:
            # A wrong password must ask again on the next refresh instead of
            # leaving a dead provider in the cache.
            self.close(scheme, profile_name)
            raise

    def home_path(self, scheme: str, profile_name: str) -> str:
        filesystem = self.get(scheme, profile_name)
        if filesystem is not None:
            return filesystem.home()
        profile = self.profile_for(scheme, profile_name)
        return profile.start_path if profile else "/"

    def close(self, scheme: str, profile_name: str) -> None:
        filesystem = self._sessions.pop((scheme, profile_name.casefold()), None)
        if filesystem is None:
            return
        try:
            filesystem.close()
        except Exception as error:
            logging.warning(
                "Could not close remote session %s: %s", profile_name, error
            )

    def close_all(self) -> None:
        for scheme, profile_name in list(self._sessions):
            self.close(scheme, profile_name)
        # Keep the keychain entry: the next launch may unlock the vault without
        # asking for the master password again.
        self.lock_vault(forget_keychain=False)
