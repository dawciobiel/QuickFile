# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The flat view only reports a denied directory when access really fails.

The model used to special-case ``/root`` and show a blocking error even when
the process was root and could read the directory. That made the elevated
instance pop a dialog on every refresh and theme change. A real failure is now
reported through ``last_error`` so PanelWidget can show its inline error state
instead of blocking startup with a dialog.
"""

import importlib
import sys
from unittest.mock import MagicMock

import pytest

from tests.plugin_helpers import get_latest_plugin_path


@pytest.fixture(scope="module")
def flat_view_module():
    plugin_dir = get_latest_plugin_path("org.quickfile", "flat_view")
    sys.path.insert(0, plugin_dir)
    try:
        yield importlib.import_module("flat_view")
    finally:
        sys.path.remove(plugin_dir)
        sys.modules.pop("flat_view", None)


@pytest.fixture
def model(flat_view_module, qapp):
    instance = flat_view_module.FlatFileSystemModel(parent=None)
    # ``parent_widget`` is only used to reach the notification manager when
    # listing really fails; it does not have to be a real QObject.
    instance.parent_widget = MagicMock()
    instance.parent_widget.notification_manager = MagicMock()
    return instance


def test_root_is_listed_without_an_error_when_it_is_readable(
    flat_view_module, model, mocker
):
    mocker.patch.object(
        flat_view_module.os, "listdir", return_value=["secret.txt"]
    )

    model.set_current_path("/root")

    assert model.last_error is None
    assert [item[0] for item in model._items] == ["..", "secret.txt"]


def test_a_denied_directory_is_recorded_for_the_panel_error_state(
    flat_view_module, model, mocker
):
    mocker.patch.object(
        flat_view_module.os, "listdir", side_effect=PermissionError
    )

    model.set_current_path("/root")

    assert model.last_error == "/root"
    assert [item[0] for item in model._items] == [".."]
