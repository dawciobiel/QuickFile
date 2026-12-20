# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Column widths chosen by the user survive navigation and restarts.

Specification: ``docs/architecture/file-browser/folder-browser.md``.
"""

import importlib
import sys
from unittest.mock import MagicMock

import pytest

from tests.plugin_helpers import get_latest_plugin_path


class FakeSettingsManager:
    def __init__(self, values=None):
        self.settings = dict(values or {})
        self.writes = []

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value
        self.writes.append((key, dict(value)))


@pytest.fixture(scope="module")
def flat_view_module():
    plugin_dir = get_latest_plugin_path("org.quickfile", "flat_view")
    sys.path.insert(0, plugin_dir)
    try:
        yield importlib.import_module("flat_view")
    finally:
        sys.path.remove(plugin_dir)
        sys.modules.pop("flat_view", None)


def make_settings(**overrides):
    values = {
        "showDotFiles": False,
        "file_permissions_display_mode": "symbolic",
        "show_permissions_column": False,
        "show_uid_column": False,
        "show_gid_column": False,
    }
    values.update(overrides)
    return FakeSettingsManager(values)


def make_theme():
    theme = MagicMock()
    theme.get_current_theme_data.return_value = {}
    return theme


def make_view(flat_view_module, settings, path):
    view = flat_view_module.FlatFileView(settings, make_theme())
    view.set_path(str(path))
    return view


def test_local_column_widths_are_saved_and_restored(
    flat_view_module, qapp, qtbot, tmp_path
):
    settings = make_settings()
    view = make_view(flat_view_module, settings, tmp_path)
    header = view.view.horizontalHeader()

    assert settings.writes == []

    header.resizeSection(1, 137)
    header.resizeSection(2, 88)
    qtbot.waitUntil(
        lambda: "file_list_column_widths" in settings.settings, timeout=1000
    )

    saved = settings.settings["file_list_column_widths"]
    assert saved == {
        "name": header.sectionSize(0),
        "size": 137,
        "type": 88,
        "modified": header.sectionSize(3),
    }

    restored = make_view(flat_view_module, settings, tmp_path)
    restored_header = restored.view.horizontalHeader()
    assert restored_header.sectionSize(0) == saved["name"]
    assert restored_header.sectionSize(1) == 137
    assert restored_header.sectionSize(2) == 88
    assert restored_header.sectionSize(3) == saved["modified"]
    restored.deleteLater()
    view.deleteLater()


def test_navigation_flushes_a_pending_resize(
    flat_view_module, qapp, tmp_path
):
    subdir = tmp_path / "subdir"
    subdir.mkdir()
    settings = make_settings()
    view = make_view(flat_view_module, settings, tmp_path)
    header = view.view.horizontalHeader()

    header.resizeSection(0, 420)
    view.set_path(str(subdir))

    assert settings.settings["file_list_column_widths"]["name"] == 420
    assert header.sectionSize(0) == 420
    view.deleteLater()


def test_saved_widths_follow_column_names_when_columns_shift(
    flat_view_module, qapp, tmp_path
):
    settings = make_settings(
        show_permissions_column=True,
        show_uid_column=True,
        show_gid_column=True,
        file_list_column_widths={
            "name": 400,
            "permissions": 180,
            "owner": 222,
            "group": 111,
        },
    )
    view = make_view(flat_view_module, settings, tmp_path)
    header = view.view.horizontalHeader()

    assert header.sectionSize(0) == 400
    assert header.sectionSize(4) == 180
    assert header.sectionSize(5) == 222
    assert header.sectionSize(6) == 111

    compact_settings = make_settings(
        show_uid_column=False,
        show_gid_column=False,
        file_list_column_widths=dict(
            settings.settings["file_list_column_widths"]
        ),
    )
    compact = make_view(flat_view_module, compact_settings, tmp_path)
    compact_header = compact.view.horizontalHeader()
    assert compact_header.sectionSize(0) == 400
    assert compact_header.sectionSize(1) != 222
    compact.deleteLater()
    view.deleteLater()


def test_permissions_width_is_kept_without_owner_and_group(
    flat_view_module, qapp, tmp_path
):
    settings = make_settings(
        show_permissions_column=True,
        file_list_column_widths={"name": 380, "permissions": 175},
    )
    view = make_view(flat_view_module, settings, tmp_path)
    header = view.view.horizontalHeader()

    assert view.model.column_key(0) == "name"
    assert view.model.column_key(4) == "permissions"
    assert view.model.column_key(5) is None
    assert header.sectionSize(0) == 380
    assert header.sectionSize(4) == 175
    view.deleteLater()


def test_invalid_saved_widths_fall_back_to_defaults(
    flat_view_module, qapp, tmp_path
):
    settings = make_settings(
        file_list_column_widths={
            "name": "wide",
            "size": -5,
            "type": True,
            "modified": 200,
        }
    )
    view = make_view(flat_view_module, settings, tmp_path)
    header = view.view.horizontalHeader()

    assert header.sectionSize(0) == 300
    assert header.sectionSize(3) == 200
    view.deleteLater()
