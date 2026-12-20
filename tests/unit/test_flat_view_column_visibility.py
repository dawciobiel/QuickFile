# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Column Visibility controls permissions, owner and group independently.

Specification: ``docs/architecture/file-browser/folder-browser.md``.
"""

import importlib
import sys
from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import Qt

from app.translation_manager import translation_manager
from tests.plugin_helpers import get_latest_plugin_path


class FakeSettingsManager:
    def __init__(self, values=None):
        self.settings = dict(values or {})

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value


@pytest.fixture(scope="module")
def flat_view_module():
    plugin_dir = get_latest_plugin_path("org.quickfile", "flat_view")
    sys.path.insert(0, plugin_dir)
    try:
        yield importlib.import_module("flat_view")
    finally:
        sys.path.remove(plugin_dir)
        sys.modules.pop("flat_view", None)


def make_view(flat_view_module, tmp_path, **overrides):
    values = {
        "showDotFiles": False,
        "file_permissions_display_mode": "symbolic",
        "show_permissions_column": True,
        "show_uid_column": True,
        "show_gid_column": True,
    }
    values.update(overrides)
    settings = FakeSettingsManager(values)
    theme = MagicMock()
    theme.get_current_theme_data.return_value = {}
    view = flat_view_module.FlatFileView(settings, theme)
    view.set_path(str(tmp_path))
    return view, settings


def keys(model):
    return [model.column_key(column) for column in range(model.columnCount())]


def headers(model):
    return [
        model.headerData(column, Qt.Orientation.Horizontal)
        for column in range(model.columnCount())
        if model.headerData(column, Qt.Orientation.Horizontal)
    ]


def translate(label):
    return translation_manager.translate("FlatFileSystemModel", label)


def test_permissions_column_can_be_hidden_while_owner_and_group_stay(
    flat_view_module, qapp, tmp_path
):
    (tmp_path / "file.txt").write_text("x", encoding="utf-8")
    view, _settings = make_view(
        flat_view_module, tmp_path, show_permissions_column=False
    )
    model = view.model

    assert keys(model)[:6] == [
        "name",
        "size",
        "type",
        "modified",
        "owner",
        "group",
    ]
    assert headers(model) == [
        translate("Name"),
        translate("Size"),
        translate("Type"),
        translate("Date Modified"),
        translate("Owner"),
        translate("Group"),
    ]
    row = next(
        row
        for row in range(model.rowCount())
        if model.fileName(model.index(row, 0)) == "file.txt"
    )
    owner = model.data(
        model.index(row, 4), Qt.ItemDataRole.DisplayRole
    )
    assert owner
    view.deleteLater()


def test_permissions_column_stays_visible_without_owner_and_group(
    flat_view_module, qapp, tmp_path
):
    view, _settings = make_view(
        flat_view_module,
        tmp_path,
        show_permissions_column=True,
        show_uid_column=False,
        show_gid_column=False,
    )
    model = view.model

    assert keys(model)[:5] == [
        "name",
        "size",
        "type",
        "modified",
        "permissions",
    ]
    assert headers(model) == [
        translate("Name"),
        translate("Size"),
        translate("Type"),
        translate("Date Modified"),
        translate("Permissions"),
    ]
    view.deleteLater()


def test_update_view_settings_toggles_permissions_column(
    flat_view_module, qapp, tmp_path
):
    view, settings = make_view(flat_view_module, tmp_path)
    assert "permissions" in keys(view.model)

    settings.set_setting("show_permissions_column", False)
    view.update_view_settings()

    assert "permissions" not in keys(view.model)
    assert "owner" in keys(view.model)
    assert "group" in keys(view.model)
    view.deleteLater()
