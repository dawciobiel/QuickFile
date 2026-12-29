# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Remote panels reuse the browser view interface and load in the background.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

import paramiko
import pytest
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent

from app.plugin_system.api import RemoteEntry, RemoteFileSystem
from app.remote.profiles import RemoteProfile, RemoteProfileStore
from app.remote.session import RemoteSessionManager
from app.remote.vault import RemotePasswordVault
from app.translation_manager import translation_manager
from browser import remote_view


class FakeSettingsManager:
    def __init__(self):
        self.settings = {"showDotFiles": False}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value


class FakeFileSystem(RemoteFileSystem):
    def _listdir(self, path):
        normalized = path.rstrip("/") or "/"
        return [
            RemoteEntry("docs", f"{normalized}/docs".replace("//", "/"), True),
            RemoteEntry("readme.txt", f"{normalized}/readme.txt".replace("//", "/"), False, 10, "2026-01-02 03:04:05"),
        ]

    def close(self):
        pass


class FakePlugin:
    def __init__(self):
        self.passwords = []

    def create_filesystem(self, profile, password):
        self.passwords.append(password)
        return FakeFileSystem(profile, password)


class FakePluginManager:
    def __init__(self):
        self.plugin = FakePlugin()

    def get_remote_filesystem_plugin(self, scheme):
        return self.plugin if scheme in ("ftp", "sftp") else None


@pytest.fixture
def remote_setup():
    settings = FakeSettingsManager()
    store = RemoteProfileStore(settings)
    profile = store.save(RemoteProfile("Work", "ftp", "example.com", 21, "user", "/"))
    plugin_manager = FakePluginManager()
    manager = RemoteSessionManager(plugin_manager, store)
    return settings, store, profile, manager, plugin_manager


@pytest.fixture
def view(qapp, remote_setup):
    settings, _store, _profile, manager, _plugins = remote_setup
    widget = remote_view.RemoteFileView(settings, manager)
    yield widget
    widget.deleteLater()


def test_model_shows_parent_entry_and_remote_columns(qapp):
    model = remote_view.RemoteFileSystemModel()
    model.set_directory(
        "ftp://Work/pub",
        [
            RemoteEntry("b.txt", "ftp://Work/pub/b.txt", False, 2048, "2026-01-01 10:00:00"),
            RemoteEntry("a", "ftp://Work/pub/a", True),
        ],
    )

    names = [model.fileName(model.index(row, 0)) for row in range(model.rowCount())]
    assert names == ["..", "a", "b.txt"]
    assert model.data(model.index(1, 1), Qt.ItemDataRole.DisplayRole) == ""
    assert model.data(model.index(2, 1), Qt.ItemDataRole.DisplayRole) == "2.0 KB"
    assert model.data(model.index(2, 3), Qt.ItemDataRole.DisplayRole) == "2026-01-01 10:00:00"
    assert model.filePath(model.index(0, 0)) == "ftp://Work/"


def test_model_shows_a_measured_directory_size_until_reloaded(qapp):
    model = remote_view.RemoteFileSystemModel()
    entries = [
        RemoteEntry("a", "ftp://Work/pub/a", True),
        RemoteEntry("b.txt", "ftp://Work/pub/b.txt", False, 2048),
    ]
    model.set_directory("ftp://Work/pub", entries)
    assert model.data(model.index(1, 1), Qt.ItemDataRole.DisplayRole) == ""

    model.update_directory_size("ftp://Work/pub/a", 1536)

    assert model.data(model.index(1, 1), Qt.ItemDataRole.DisplayRole) == "1.5 KB"
    assert model.data(model.index(2, 1), Qt.ItemDataRole.DisplayRole) == "2.0 KB"

    model.set_directory("ftp://Work/pub", entries)

    assert model.data(model.index(1, 1), Qt.ItemDataRole.DisplayRole) == ""


def test_model_marks_symlink_targets_and_broken_links(
    qapp, qtbot, monkeypatch, view
):
    view.model.set_directory(
        "ftp://Work/pub",
        [
            RemoteEntry("folder", "ftp://Work/pub/folder", True),
            RemoteEntry(
                "dir_link",
                "ftp://Work/pub/dir_link",
                True,
                is_symlink=True,
                link_target="folder",
            ),
            RemoteEntry(
                "file_link",
                "ftp://Work/pub/file_link",
                False,
                4,
                is_symlink=True,
                link_target="folder/file.txt",
            ),
            RemoteEntry(
                "broken_link",
                "ftp://Work/pub/broken_link",
                False,
                is_symlink=True,
                link_target="missing",
                is_broken_symlink=True,
            ),
        ],
    )
    rows = {
        view.model.fileName(view.model.index(row, 0)): row
        for row in range(view.model.rowCount())
    }

    def type_text(name):
        return view.model.data(
            view.model.index(rows[name], 2),
            Qt.ItemDataRole.DisplayRole,
        )

    def tooltip(name):
        return view.model.data(
            view.model.index(rows[name], 0),
            Qt.ItemDataRole.ToolTipRole,
        )

    assert type_text("folder") == translation_manager.translate(
        "RemoteFileSystemModel", "Folder"
    )
    assert type_text("dir_link") == translation_manager.translate(
        "RemoteFileSystemModel", "Link to Folder"
    )
    assert type_text("file_link") == translation_manager.translate(
        "RemoteFileSystemModel", "Link to File"
    )
    assert type_text("broken_link") == translation_manager.translate(
        "RemoteFileSystemModel", "Broken Link"
    )
    assert tooltip("dir_link") == translation_manager.translate(
        "RemoteFileSystemModel", "Link target: {target}"
    ).format(target="folder")
    assert tooltip("broken_link") == translation_manager.translate(
        "RemoteFileSystemModel", "Link target: {target}"
    ).format(target="missing")

    dir_link = view.model.index(rows["dir_link"], 0)
    file_link = view.model.index(rows["file_link"], 0)
    broken_link = view.model.index(rows["broken_link"], 0)
    assert view.model.isDir(dir_link) is True
    assert view.model.isDir(file_link) is False
    assert view.model.isDir(broken_link) is False
    assert view.model.data(
        dir_link, Qt.ItemDataRole.DecorationRole
    ).isNull() is False

    opened = []
    monkeypatch.setattr(view, "set_path", lambda path: opened.append(path))
    view.on_item_double_clicked(dir_link)
    assert opened == ["ftp://Work/pub/dir_link"]

    with qtbot.waitSignal(view.file_open_requested, timeout=1000) as blocker:
        view.on_item_double_clicked(file_link)
    assert blocker.args == ["ftp://Work/pub/file_link"]


def test_remote_column_widths_are_saved_and_restored(
    qapp, qtbot, view, remote_setup
):
    settings, _store, _profile, manager, _plugins = remote_setup
    header = view.view.horizontalHeader()

    header.resizeSection(1, 148)
    qtbot.waitUntil(
        lambda: "file_list_column_widths" in settings.settings, timeout=1000
    )

    saved = settings.settings["file_list_column_widths"]
    assert saved == {
        "name": 300,
        "size": 148,
        "type": 100,
        "modified": 170,
        "permissions": 100,
        "owner": 120,
        "group": 120,
    }

    restored = remote_view.RemoteFileView(settings, manager)
    restored_header = restored.view.horizontalHeader()
    assert restored_header.sectionSize(0) == 300
    assert restored_header.sectionSize(1) == 148
    assert restored_header.sectionSize(2) == 100
    assert restored_header.sectionSize(3) == 170
    assert restored_header.sectionSize(4) == 100
    assert restored_header.sectionSize(5) == 120
    assert restored_header.sectionSize(6) == 120
    restored.deleteLater()


def test_model_displays_permission_owner_and_group_columns(qapp):
    model = remote_view.RemoteFileSystemModel()
    model.set_directory(
        "ftp://Work/pub",
        [
            RemoteEntry(
                "script.sh",
                "ftp://Work/pub/script.sh",
                False,
                12,
                "2026-01-02 03:04:05",
                "rwxr-xr-x",
                owner="1000",
                group="staff",
                mode=0o755,
            )
        ],
    )

    assert model.columnCount() == 7
    assert [
        model.column_key(column) for column in range(model.columnCount())
    ] == [
        "name",
        "size",
        "type",
        "modified",
        "permissions",
        "owner",
        "group",
    ]
    row = 1
    assert model.data(model.index(row, 4), Qt.ItemDataRole.DisplayRole) == (
        "rwxr-xr-x"
    )
    assert model.data(model.index(row, 5), Qt.ItemDataRole.DisplayRole) == "1000"
    assert model.data(model.index(row, 6), Qt.ItemDataRole.DisplayRole) == "staff"
    assert model.headerData(
        4, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole
    ) == translation_manager.translate("RemoteFileSystemModel", "Permissions")
    assert model.headerData(
        5, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole
    ) == translation_manager.translate("RemoteFileSystemModel", "Owner")
    assert model.headerData(
        6, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole
    ) == translation_manager.translate("RemoteFileSystemModel", "Group")

    model.set_file_permissions_display_mode("numeric")
    assert model.data(model.index(row, 4), Qt.ItemDataRole.DisplayRole) == "755"

    model.set_file_permissions_display_mode("symbolic")
    assert model.data(model.index(row, 4), Qt.ItemDataRole.DisplayRole) == (
        "rwxr-xr-x"
    )


def test_update_view_settings_toggles_remote_columns(qapp, view, remote_setup):
    settings, _store, _profile, _manager, _plugins = remote_setup

    settings.settings["show_permissions_column"] = False
    settings.settings["file_permissions_display_mode"] = "numeric"
    view.update_view_settings()

    assert view.model.columnCount() == 6
    assert [
        view.model.column_key(column)
        for column in range(view.model.columnCount())
    ] == ["name", "size", "type", "modified", "owner", "group"]

    settings.settings["show_uid_column"] = False
    settings.settings["show_gid_column"] = False
    view.update_view_settings()

    assert view.model.columnCount() == 4
    assert [
        view.model.column_key(column)
        for column in range(view.model.columnCount())
    ] == ["name", "size", "type", "modified"]
    assert view.model.column_key(4) is None


def test_view_lists_a_remote_directory_in_the_background(
    qtbot, view, remote_setup
):
    _settings, _store, profile, manager, _plugins = remote_setup
    manager.open(profile, "secret")

    with qtbot.waitSignal(view.load_finished, timeout=3000):
        view.set_path("ftp://Work/pub")

    assert view.get_current_path() == "ftp://Work/pub"
    names = [
        view.model.fileName(view.model.index(row, 0))
        for row in range(view.model.rowCount())
    ]
    assert names == ["..", "docs", "readme.txt"]


def test_missing_password_is_requested_and_kept_in_the_session(
    qtbot, monkeypatch, view, remote_setup
):
    _settings, _store, profile, manager, plugins = remote_setup
    monkeypatch.setattr(
        remote_view.QInputDialog, "getText", staticmethod(lambda *args, **kwargs: ("secret", True))
    )

    with qtbot.waitSignal(view.load_finished, timeout=3000):
        view.set_path("ftp://Work/pub")

    assert manager.has_session("ftp", profile.name) is True
    assert plugins.plugin.passwords == ["secret"]


def test_restored_tab_waits_for_refresh_before_prompting(
    qtbot, monkeypatch, view, remote_setup
):
    settings, _store, _profile, manager, _plugins = remote_setup
    calls = []
    monkeypatch.setattr(
        remote_view.QInputDialog,
        "getText",
        staticmethod(lambda *args, **kwargs: calls.append(args) or ("secret", True)),
    )

    view.set_path("ftp://Work/pub", prompt=False)

    assert calls == []
    assert manager.has_session("ftp", "Work") is False
    assert view.model.rowCount() == 1
    assert view.model.fileName(view.model.index(0, 0)) == ".."

    with qtbot.waitSignal(view.load_finished, timeout=3000):
        view.refresh()

    assert len(calls) == 1


def test_go_up_stays_at_the_remote_root(qtbot, view, remote_setup):
    _settings, _store, profile, manager, _plugins = remote_setup
    manager.open(profile, "secret")

    with qtbot.waitSignal(view.load_finished, timeout=3000):
        view.set_path("ftp://Work/pub")

    with qtbot.waitSignal(view.load_finished, timeout=3000):
        view.go_up()
    assert view.get_current_path() == "ftp://Work/"


def test_ensure_session_prompts_before_a_transfer(view, remote_setup, monkeypatch):
    _settings, _store, _profile, manager, plugins = remote_setup
    view._current_path = "ftp://Work/pub"
    monkeypatch.setattr(
        remote_view.QInputDialog,
        "getText",
        staticmethod(lambda *args, **kwargs: ("secret", True)),
    )

    assert view.ensure_session() is True
    assert manager.has_session("ftp", "Work") is True
    assert plugins.plugin.passwords == ["secret"]


def test_ensure_session_stops_when_the_password_prompt_is_cancelled(
    view, remote_setup, monkeypatch
):
    _settings, _store, _profile, manager, _plugins = remote_setup
    view._current_path = "ftp://Work/pub"
    monkeypatch.setattr(
        remote_view.QInputDialog,
        "getText",
        staticmethod(lambda *args, **kwargs: ("", False)),
    )

    assert view.ensure_session() is False
    assert manager.has_session("ftp", "Work") is False


def _vault_view(qtbot, remote_setup, tmp_path):
    settings, store, profile, _manager, plugins = remote_setup
    vault = RemotePasswordVault(str(tmp_path / "secrets.vault"))
    manager = RemoteSessionManager(plugins, store, vault)
    widget = remote_view.RemoteFileView(settings, manager)
    qtbot.addWidget(widget)
    return widget, manager, profile, plugins, vault


def test_a_saved_password_is_used_without_asking(
    qtbot, monkeypatch, remote_setup, tmp_path
):
    widget, manager, profile, plugins, _vault = _vault_view(
        qtbot, remote_setup, tmp_path
    )
    manager.remember_password(profile, "saved-secret", "master-secret")
    monkeypatch.setattr(
        remote_view.QInputDialog,
        "getText",
        staticmethod(lambda *args, **kwargs: pytest.fail("prompted")),
    )

    with qtbot.waitSignal(widget.load_finished, timeout=3000):
        widget.set_path("ftp://Work/pub")

    assert plugins.plugin.passwords == ["saved-secret"]


def test_a_locked_vault_asks_for_the_master_password(
    qtbot, monkeypatch, remote_setup, tmp_path
):
    widget, manager, profile, plugins, vault = _vault_view(
        qtbot, remote_setup, tmp_path
    )
    manager.remember_password(profile, "saved-secret", "master-secret")
    vault.lock()
    prompts = []

    def ask(parent, creating=False):
        prompts.append(creating)
        return "master-secret"

    monkeypatch.setattr(remote_view, "ask_master_password", ask)
    monkeypatch.setattr(
        remote_view.QInputDialog,
        "getText",
        staticmethod(lambda *args, **kwargs: pytest.fail("prompted")),
    )

    with qtbot.waitSignal(widget.load_finished, timeout=3000):
        widget.set_path("ftp://Work/pub")

    assert prompts == [False]
    assert plugins.plugin.passwords == ["saved-secret"]


def test_a_rejected_saved_password_falls_back_to_asking(
    qtbot, monkeypatch, remote_setup, tmp_path
):
    widget, manager, profile, plugins, _vault = _vault_view(
        qtbot, remote_setup, tmp_path
    )
    manager.remember_password(profile, "stale-secret", "master-secret")
    widget._rejected_profiles.add(("ftp", "work"))
    monkeypatch.setattr(
        remote_view.QInputDialog,
        "getText",
        staticmethod(lambda *args, **kwargs: ("fresh-secret", True)),
    )

    with qtbot.waitSignal(widget.load_finished, timeout=3000):
        widget.set_path("ftp://Work/pub")

    assert plugins.plugin.passwords == ["fresh-secret"]


def _readme_index(view):
    view.model.set_directory(
        "ftp://Work/pub",
        [
            RemoteEntry(
                "readme.txt",
                "ftp://Work/pub/readme.txt",
                False,
                10,
                "2026-01-02 03:04:05",
            )
        ],
    )
    index = view.model.index(1, 0)
    view.view.setCurrentIndex(index)
    return index


def test_double_clicking_a_remote_file_requests_opening(qtbot, view):
    index = _readme_index(view)

    with qtbot.waitSignal(view.file_open_requested, timeout=1000) as blocker:
        view.on_item_double_clicked(index)

    assert blocker.args == ["ftp://Work/pub/readme.txt"]


def test_enter_on_a_remote_file_requests_opening(qtbot, view):
    _readme_index(view)
    event = QKeyEvent(
        QEvent.Type.KeyPress,
        Qt.Key.Key_Return,
        Qt.KeyboardModifier.NoModifier,
    )

    with qtbot.waitSignal(view.file_open_requested, timeout=1000) as blocker:
        handled = view.handle_key_event(event)

    assert handled is True
    assert blocker.args == ["ftp://Work/pub/readme.txt"]


def _write_key(path, encrypted=False):
    key = paramiko.RSAKey.generate(2048)
    if encrypted:
        key.write_private_key_file(str(path), password="key-secret")
    else:
        key.write_private_key_file(str(path))
    return key


def test_unencrypted_key_profile_connects_without_prompting(
    qtbot, monkeypatch, remote_setup, tmp_path
):
    settings, store, _profile, manager, plugins = remote_setup
    key_path = tmp_path / "id_rsa"
    _write_key(key_path)
    store.save(
        RemoteProfile(
            "Secure",
            "sftp",
            "example.com",
            22,
            "user",
            "/",
            str(key_path),
        )
    )
    widget = remote_view.RemoteFileView(settings, manager)
    qtbot.addWidget(widget)
    monkeypatch.setattr(
        remote_view.QInputDialog,
        "getText",
        staticmethod(lambda *args, **kwargs: pytest.fail("prompted")),
    )

    with qtbot.waitSignal(widget.load_finished, timeout=3000):
        widget.set_path("sftp://Secure/pub")

    assert plugins.plugin.passwords == [""]


def test_encrypted_key_profile_prompts_for_the_passphrase(
    qtbot, monkeypatch, remote_setup, tmp_path
):
    settings, store, _profile, manager, plugins = remote_setup
    key_path = tmp_path / "id_rsa"
    _write_key(key_path, encrypted=True)
    store.save(
        RemoteProfile(
            "Secure",
            "sftp",
            "example.com",
            22,
            "user",
            "/",
            str(key_path),
        )
    )
    widget = remote_view.RemoteFileView(settings, manager)
    qtbot.addWidget(widget)
    prompts = []

    def get_text(parent, title, label, mode):
        prompts.append(label)
        return ("key-secret", True)

    monkeypatch.setattr(
        remote_view.QInputDialog, "getText", staticmethod(get_text)
    )

    with qtbot.waitSignal(widget.load_finished, timeout=3000):
        widget.set_path("sftp://Secure/pub")

    assert prompts == [
        translation_manager.translate(
            "RemoteFileView", "Passphrase for '{profile}':"
        ).format(profile="Secure")
    ]
    assert plugins.plugin.passwords == ["key-secret"]


def test_saved_key_passphrase_is_used_without_prompting(
    qtbot, monkeypatch, remote_setup, tmp_path
):
    settings, store, _profile, _manager, plugins = remote_setup
    key_path = tmp_path / "id_rsa"
    _write_key(key_path, encrypted=True)
    vault = RemotePasswordVault(str(tmp_path / "secrets.vault"))
    manager = RemoteSessionManager(plugins, store, vault)
    profile = store.save(
        RemoteProfile(
            "Secure",
            "sftp",
            "example.com",
            22,
            "user",
            "/",
            str(key_path),
        )
    )
    manager.remember_password(profile, "key-secret", "master-secret")
    widget = remote_view.RemoteFileView(settings, manager)
    qtbot.addWidget(widget)
    monkeypatch.setattr(
        remote_view.QInputDialog,
        "getText",
        staticmethod(lambda *args, **kwargs: pytest.fail("prompted")),
    )

    with qtbot.waitSignal(widget.load_finished, timeout=3000):
        widget.set_path("sftp://Secure/pub")

    assert plugins.plugin.passwords == ["key-secret"]


def test_agent_profile_connects_without_prompting(
    qtbot, monkeypatch, remote_setup
):
    settings, store, _profile, manager, plugins = remote_setup
    store.save(
        RemoteProfile(
            "Agent",
            "sftp",
            "example.com",
            22,
            "user",
            "/",
            use_agent=True,
        )
    )
    widget = remote_view.RemoteFileView(settings, manager)
    qtbot.addWidget(widget)
    monkeypatch.setattr(
        remote_view.QInputDialog,
        "getText",
        staticmethod(lambda *args, **kwargs: pytest.fail("prompted")),
    )

    with qtbot.waitSignal(widget.load_finished, timeout=3000):
        widget.set_path("sftp://Agent/pub")

    assert plugins.plugin.passwords == [""]


def _write_ssh_config(home, host, hostname, identity_file):
    config_dir = home / ".ssh"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "config").write_text(
        f"Host {host}\n    HostName {hostname}\n"
        f"    IdentityFile {identity_file}\n",
        encoding="utf-8",
    )


def test_ssh_config_unencrypted_identity_connects_without_prompting(
    qtbot, monkeypatch, remote_setup, tmp_path
):
    settings, store, _profile, manager, plugins = remote_setup
    monkeypatch.setenv("HOME", str(tmp_path))
    key_path = tmp_path / "id_rsa"
    _write_key(key_path)
    _write_ssh_config(tmp_path, "alias", "example.com", key_path)
    store.save(
        RemoteProfile(
            "Configured",
            "sftp",
            "alias",
            22,
            "",
            "/",
            use_ssh_config=True,
        )
    )
    widget = remote_view.RemoteFileView(settings, manager)
    qtbot.addWidget(widget)
    monkeypatch.setattr(
        remote_view.QInputDialog,
        "getText",
        staticmethod(lambda *args, **kwargs: pytest.fail("prompted")),
    )

    with qtbot.waitSignal(widget.load_finished, timeout=3000):
        widget.set_path("sftp://Configured/pub")

    assert plugins.plugin.passwords == [""]


def test_ssh_config_encrypted_identity_prompts_for_the_passphrase(
    qtbot, monkeypatch, remote_setup, tmp_path
):
    settings, store, _profile, manager, plugins = remote_setup
    monkeypatch.setenv("HOME", str(tmp_path))
    key_path = tmp_path / "id_rsa"
    _write_key(key_path, encrypted=True)
    _write_ssh_config(tmp_path, "alias", "example.com", key_path)
    store.save(
        RemoteProfile(
            "Configured",
            "sftp",
            "alias",
            22,
            "",
            "/",
            use_ssh_config=True,
        )
    )
    widget = remote_view.RemoteFileView(settings, manager)
    qtbot.addWidget(widget)
    prompts = []

    def get_text(parent, title, label, mode):
        prompts.append(label)
        return ("key-secret", True)

    monkeypatch.setattr(
        remote_view.QInputDialog, "getText", staticmethod(get_text)
    )

    with qtbot.waitSignal(widget.load_finished, timeout=3000):
        widget.set_path("sftp://Configured/pub")

    assert prompts == [
        translation_manager.translate(
            "RemoteFileView", "Passphrase for '{profile}':"
        ).format(profile="Configured")
    ]
    assert plugins.plugin.passwords == ["key-secret"]


def test_ssh_config_without_identity_file_prompts_for_the_password(
    qtbot, monkeypatch, remote_setup, tmp_path
):
    settings, store, _profile, manager, plugins = remote_setup
    monkeypatch.setenv("HOME", str(tmp_path))
    config_dir = tmp_path / ".ssh"
    config_dir.mkdir()
    (config_dir / "config").write_text(
        "Host alias\n    HostName example.com\n", encoding="utf-8"
    )
    store.save(
        RemoteProfile(
            "Configured",
            "sftp",
            "alias",
            22,
            "",
            "/",
            use_ssh_config=True,
        )
    )
    widget = remote_view.RemoteFileView(settings, manager)
    qtbot.addWidget(widget)
    prompts = []

    def get_text(parent, title, label, mode):
        prompts.append(label)
        return ("secret", True)

    monkeypatch.setattr(
        remote_view.QInputDialog, "getText", staticmethod(get_text)
    )

    with qtbot.waitSignal(widget.load_finished, timeout=3000):
        widget.set_path("sftp://Configured/pub")

    assert prompts == [
        translation_manager.translate(
            "RemoteFileView", "Password for '{profile}':"
        ).format(profile="Configured")
    ]
    assert plugins.plugin.passwords == ["secret"]


def test_oauth_profile_uses_the_saved_credential_without_authorizing(
    view, remote_setup, monkeypatch
):
    _settings, _store, _profile, manager, _plugins = remote_setup
    profile = RemoteProfile("Drive", "gdrive", "", 0)
    monkeypatch.setattr(manager, "requires_oauth", lambda scheme: True)
    monkeypatch.setattr(
        manager, "saved_password", lambda profile: "stored-credential"
    )
    monkeypatch.setattr(
        remote_view,
        "authorize_remote_profile",
        lambda *args: pytest.fail("OAuth dialog must not open"),
    )

    assert view._ask_password(profile) == "stored-credential"


def test_oauth_profile_authorizes_when_there_is_no_saved_credential(
    view, remote_setup, monkeypatch
):
    _settings, _store, _profile, manager, _plugins = remote_setup
    profile = RemoteProfile("Drive", "gdrive", "", 0)
    monkeypatch.setattr(manager, "requires_oauth", lambda scheme: True)
    monkeypatch.setattr(manager, "saved_password", lambda profile: None)
    calls = []

    def authorize(parent, sessions, selected):
        calls.append((parent, sessions, selected))
        return "browser-credential"

    monkeypatch.setattr(remote_view, "authorize_remote_profile", authorize)

    assert view._ask_password(profile) == "browser-credential"
    assert calls == [(view, manager, profile)]


def test_oauth_profile_stops_when_authorization_is_cancelled(
    view, remote_setup, monkeypatch
):
    _settings, _store, _profile, manager, _plugins = remote_setup
    profile = RemoteProfile("Drive", "gdrive", "", 0)
    monkeypatch.setattr(manager, "requires_oauth", lambda scheme: True)
    monkeypatch.setattr(manager, "saved_password", lambda profile: None)
    monkeypatch.setattr(
        remote_view,
        "authorize_remote_profile",
        lambda *args: None,
    )

    assert view._ask_password(profile) is None
