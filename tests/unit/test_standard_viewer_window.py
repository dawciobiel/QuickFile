# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The viewer closes its window when Escape is pressed.

Specification: ``docs/architecture/plugins/plugins.md``
("``org.quickfile.standard_viewer``").
"""

import importlib.util
import os

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest

from app.settings_manager import SettingsManager
from app.theme_manager import ThemeManager
from tests.plugin_helpers import get_latest_plugin_path


def load_viewer_module():
    plugin_path = get_latest_plugin_path("org.quickfile", "standard_viewer")
    module_path = os.path.join(plugin_path, "file_viewer_dialog.py")
    spec = importlib.util.spec_from_file_location(
        "plugin_standard_viewer_window", module_path
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_plugin_module():
    plugin_path = get_latest_plugin_path("org.quickfile", "standard_viewer")
    module_path = os.path.join(plugin_path, "plugin.py")
    spec = importlib.util.spec_from_file_location(
        "plugin_standard_viewer_escape", module_path
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def open_viewer(qapp):
    module = load_viewer_module()
    theme = ThemeManager(SettingsManager())
    created = []

    def open_file(path):
        viewer = module.FileViewerWindow(str(path), theme)
        viewer.show()
        created.append(viewer)
        return viewer

    yield open_file
    for viewer in created:
        viewer.deleteLater()


def test_escape_closes_the_viewer_window(open_viewer, tmp_path, qapp):
    path = tmp_path / "note.txt"
    path.write_text("hello", encoding="utf-8")
    viewer = open_viewer(path)
    closed = []
    viewer.closed.connect(lambda: closed.append(True))
    qapp.processEvents()

    assert viewer.isVisible()

    QTest.keyClick(viewer, Qt.Key.Key_Escape)
    qapp.processEvents()

    assert closed == [True]
    assert not viewer.isVisible()


def test_escape_closes_the_viewer_from_the_text_area(open_viewer, tmp_path, qapp):
    path = tmp_path / "note.txt"
    path.write_text("hello", encoding="utf-8")
    viewer = open_viewer(path)
    qapp.processEvents()

    viewer.text_edit.setFocus()
    QTest.keyClick(viewer.text_edit, Qt.Key.Key_Escape)
    qapp.processEvents()

    assert not viewer.isVisible()


def test_escape_closes_the_viewer_from_the_markdown_browser(
    open_viewer, tmp_path, qapp
):
    path = tmp_path / "note.md"
    path.write_text("# Title", encoding="utf-8")
    viewer = open_viewer(path)
    qapp.processEvents()

    assert viewer.current_view_mode == "markdown"
    viewer.rich_text_browser.setFocus()
    QTest.keyClick(viewer.rich_text_browser, Qt.Key.Key_Escape)
    qapp.processEvents()

    assert not viewer.isVisible()


def test_escape_removes_the_viewer_from_the_plugin_registry(
    qapp, tmp_path
):
    module = load_plugin_module()
    theme = ThemeManager(SettingsManager())
    path = tmp_path / "note.txt"
    path.write_text("hello", encoding="utf-8")

    plugin = module.StandardViewerPlugin()
    plugin.view_file(str(path), theme, None)
    viewer = plugin.open_viewers[str(path)]
    viewer.show()
    qapp.processEvents()

    QTest.keyClick(viewer, Qt.Key.Key_Escape)
    qapp.processEvents()

    assert str(path) not in plugin.open_viewers


def test_text_markdown_and_code_are_available_for_an_unknown_extension(
    open_viewer, tmp_path, qapp
):
    path = tmp_path / "note.md2"
    path.write_text("# Title", encoding="utf-8")
    viewer = open_viewer(path)
    qapp.processEvents()

    assert viewer.current_view_mode == "text"
    assert viewer.text_mode_action.isEnabled()
    assert viewer.markdown_mode_action.isEnabled()
    assert viewer.code_mode_action.isEnabled()

    viewer.markdown_mode_action.trigger()
    qapp.processEvents()

    assert viewer.current_view_mode == "markdown"
    assert "Title" in viewer.rich_text_browser.toPlainText()


def test_markdown_can_be_selected_for_a_text_file(open_viewer, tmp_path, qapp):
    path = tmp_path / "note.txt"
    path.write_text("# Title", encoding="utf-8")
    viewer = open_viewer(path)
    qapp.processEvents()

    assert viewer.current_view_mode == "text"
    assert viewer.markdown_mode_action.isEnabled()

    viewer.markdown_mode_action.trigger()
    qapp.processEvents()

    assert viewer.current_view_mode == "markdown"
    assert "Title" in viewer.rich_text_browser.toPlainText()


def test_markdown_can_be_selected_for_a_source_file(open_viewer, tmp_path, qapp):
    path = tmp_path / "program.pas"
    path.write_text("# Title", encoding="utf-8")
    viewer = open_viewer(path)
    qapp.processEvents()

    assert viewer.current_view_mode == "code"
    assert viewer.markdown_mode_action.isEnabled()

    viewer.markdown_mode_action.trigger()
    qapp.processEvents()

    assert viewer.current_view_mode == "markdown"
    assert "Title" in viewer.rich_text_browser.toPlainText()


def test_code_can_be_selected_for_a_markdown_file(open_viewer, tmp_path, qapp):
    path = tmp_path / "note.md"
    path.write_text("# Title", encoding="utf-8")
    viewer = open_viewer(path)
    qapp.processEvents()

    assert viewer.current_view_mode == "markdown"
    assert viewer.code_mode_action.isEnabled()

    viewer.code_mode_action.trigger()
    qapp.processEvents()

    assert viewer.current_view_mode == "code"
    assert "# Title" in viewer.rich_text_browser.toPlainText()


def test_code_mode_without_a_lexer_falls_back_to_plain_text(
    open_viewer, tmp_path, qapp
):
    path = tmp_path / "note.md2"
    path.write_text("# Title", encoding="utf-8")
    viewer = open_viewer(path)
    qapp.processEvents()

    viewer.code_mode_action.trigger()
    qapp.processEvents()

    assert viewer.current_view_mode == "code"
    assert "# Title" in viewer.rich_text_browser.toPlainText()
