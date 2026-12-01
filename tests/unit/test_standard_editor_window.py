# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The built-in editor opens a non-modal window and handles file encodings.

Specification: ``docs/architecture/plugins/plugins.md``
("``org.quickfile.standard_editor``").
"""

import importlib
import logging
import sys
from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import QDialogButtonBox, QMainWindow, QMessageBox

from tests.plugin_helpers import get_latest_plugin_path

PLUGIN_GROUP = "org.quickfile"
PLUGIN_NAME = "standard_editor"


@pytest.fixture
def editor_modules():
    version_dir = get_latest_plugin_path(PLUGIN_GROUP, PLUGIN_NAME)
    saved = {
        name: module
        for name, module in list(sys.modules.items())
        if name == "plugin" or name == "widgets" or name.startswith("widgets.")
    }
    for name in saved:
        sys.modules.pop(name, None)

    sys.path.insert(0, version_dir)
    try:
        plugin = importlib.import_module("plugin")
        editor_window = importlib.import_module("widgets.editor_window")
        yield plugin, editor_window
    finally:
        sys.path.remove(version_dir)
        for name in list(sys.modules):
            if name == "plugin" or name == "widgets" or name.startswith("widgets."):
                sys.modules.pop(name, None)
        sys.modules.update(saved)


@pytest.fixture
def theme_manager():
    manager = MagicMock()
    manager.get_current_theme_data.return_value = {
        "foreground": "#000000",
        "code_highlighting": {},
    }
    return manager


def _type_at_end(window, text):
    cursor = window.editor_widget.editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    window.editor_widget.editor.setTextCursor(cursor)
    window.editor_widget.editor.insertPlainText(text)


def _open_editor(plugin_module, path, theme_manager):
    plugin = plugin_module.StandardEditorPlugin()
    window = plugin.open_editor(str(path), theme_manager, None)
    return plugin, window


def _close_without_prompt(window):
    window.editor_widget.editor.document().setModified(False)
    window.close()


def test_editor_opens_as_a_non_modal_window_with_window_controls(
    editor_modules, theme_manager, tmp_path, qapp
):
    plugin_module, _editor_window = editor_modules
    path = tmp_path / "note.txt"
    path.write_text("original", encoding="utf-8")

    plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()

    assert isinstance(window, QMainWindow)
    assert not window.isModal()
    assert window.isVisible()
    assert window.windowFlags() & Qt.WindowType.WindowMinMaxButtonsHint

    window.close()


def test_opening_the_same_file_twice_raises_the_existing_window(
    editor_modules, theme_manager, tmp_path, qapp
):
    plugin_module, _editor_window = editor_modules
    path = tmp_path / "note.txt"
    path.write_text("original", encoding="utf-8")

    plugin, window = _open_editor(plugin_module, path, theme_manager)
    same_window = plugin.open_editor(str(path), theme_manager, None)
    qapp.processEvents()

    assert same_window is window
    assert list(plugin.open_editors) == [str(path)]

    window.close()


def test_closing_a_clean_window_does_not_ask(
    editor_modules, theme_manager, tmp_path, qapp, mocker
):
    plugin_module, _editor_window = editor_modules
    question = mocker.patch.object(_editor_window.QMessageBox, "question")
    path = tmp_path / "note.txt"
    path.write_text("original", encoding="utf-8")

    plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()
    window.close()

    question.assert_not_called()
    assert str(path) not in plugin.open_editors


def test_discarding_changes_closes_without_writing(
    editor_modules, theme_manager, tmp_path, qapp, mocker
):
    plugin_module, _editor_window = editor_modules
    question = mocker.patch.object(
        _editor_window.QMessageBox,
        "question",
        return_value=QMessageBox.StandardButton.Discard,
    )
    path = tmp_path / "note.txt"
    path.write_text("original", encoding="utf-8")

    plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()
    _type_at_end(window, " changed")
    assert window.editor_widget.has_unsaved_changes()

    window.close()

    question.assert_called_once()
    assert path.read_text(encoding="utf-8") == "original"
    assert str(path) not in plugin.open_editors


def test_cancelling_the_close_question_keeps_the_window_open(
    editor_modules, theme_manager, tmp_path, qapp, mocker
):
    plugin_module, _editor_window = editor_modules
    mocker.patch.object(
        _editor_window.QMessageBox,
        "question",
        return_value=QMessageBox.StandardButton.Cancel,
    )
    path = tmp_path / "note.txt"
    path.write_text("original", encoding="utf-8")

    plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()
    _type_at_end(window, " changed")

    window.close()

    assert window.isVisible()
    assert str(path) in plugin.open_editors
    assert path.read_text(encoding="utf-8") == "original"

    window.editor_widget.editor.document().setModified(False)
    window.close()


def test_choosing_save_writes_the_file_and_closes(
    editor_modules, theme_manager, tmp_path, qapp, mocker
):
    plugin_module, _editor_window = editor_modules
    mocker.patch.object(
        _editor_window.QMessageBox,
        "question",
        return_value=QMessageBox.StandardButton.Save,
    )
    path = tmp_path / "note.txt"
    path.write_text("original", encoding="utf-8")

    plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()
    _type_at_end(window, " changed")

    window.close()

    assert path.read_text(encoding="utf-8") == "original changed"
    assert str(path) not in plugin.open_editors


def test_save_button_writes_the_file_and_closes(
    editor_modules, theme_manager, tmp_path, qapp
):
    plugin_module, _editor_window = editor_modules
    path = tmp_path / "note.txt"
    path.write_text("original", encoding="utf-8")

    plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()
    _type_at_end(window, " changed")

    window.button_box.button(QDialogButtonBox.StandardButton.Save).click()

    assert path.read_text(encoding="utf-8") == "original changed"
    assert str(path) not in plugin.open_editors


def test_editor_loads_a_file_in_windows_1250(
    editor_modules, theme_manager, tmp_path, qapp
):
    plugin_module, _editor_window = editor_modules
    text = "Zażółć gęślą jaźń"
    path = tmp_path / "cp1250.txt"
    path.write_bytes(text.encode("windows-1250"))

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()

    assert window.editor_widget.encoding == "windows-1250"
    assert window.editor_widget.editor.toPlainText() == text

    window.close()


def test_utf_16_bom_is_detected(
    editor_modules, theme_manager, tmp_path, qapp
):
    plugin_module, _editor_window = editor_modules
    path = tmp_path / "utf16.txt"
    path.write_bytes("hello".encode("utf-16"))

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()

    assert window.editor_widget.encoding == "utf-16"
    assert window.editor_widget.editor.toPlainText() == "hello"

    window.close()


def test_switching_display_encoding_reloads_without_marking_modified(
    editor_modules, theme_manager, tmp_path, qapp
):
    plugin_module, _editor_window = editor_modules
    path = tmp_path / "encoded.txt"
    path.write_bytes(b"\xb9")

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()
    assert window.editor_widget.encoding == "windows-1250"
    assert window.editor_widget.editor.toPlainText() == "ą"

    assert window.editor_widget.set_display_encoding("iso-8859-2") is True

    assert window.editor_widget.encoding == "iso-8859-2"
    assert window.editor_widget.editor.toPlainText() == "š"
    assert not window.editor_widget.has_unsaved_changes()

    window.close()


def test_switching_encoding_can_be_cancelled_with_unsaved_changes(
    editor_modules, theme_manager, tmp_path, qapp, mocker
):
    plugin_module, _editor_window = editor_modules
    mocker.patch.object(
        _editor_window.QMessageBox,
        "question",
        return_value=QMessageBox.StandardButton.Cancel,
    )
    path = tmp_path / "note.txt"
    path.write_text("original", encoding="utf-8")

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()
    _type_at_end(window, " changed")

    assert window.editor_widget.set_display_encoding("windows-1250") is False
    assert window.editor_widget.encoding == "utf-8"
    assert window.editor_widget.editor.toPlainText() == "original changed"

    window.editor_widget.editor.document().setModified(False)
    window.close()


def test_reload_with_a_wrong_encoding_keeps_the_current_text(
    editor_modules, theme_manager, tmp_path, qapp, mocker
):
    plugin_module, _editor_window = editor_modules
    warning = mocker.patch.object(_editor_window.QMessageBox, "warning")
    path = tmp_path / "encoded.txt"
    path.write_bytes(b"\xb9")

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()

    assert window.editor_widget.set_display_encoding("utf-8") is False
    assert window.editor_widget.encoding == "windows-1250"
    assert window.editor_widget.editor.toPlainText() == "ą"
    warning.assert_called_once()

    window.close()


def test_unknown_encoding_is_rejected(
    editor_modules, theme_manager, tmp_path, qapp, mocker
):
    plugin_module, _editor_window = editor_modules
    warning = mocker.patch.object(_editor_window.QMessageBox, "warning")
    path = tmp_path / "note.txt"
    path.write_text("hello", encoding="utf-8")

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()

    assert window.editor_widget.set_display_encoding("not-a-codec") is False
    assert window.editor_widget.encoding == "utf-8"
    warning.assert_called_once()

    window.close()


def test_converting_encoding_marks_modified_and_saves_new_encoding(
    editor_modules, theme_manager, tmp_path, qapp
):
    plugin_module, _editor_window = editor_modules
    path = tmp_path / "note.txt"
    path.write_text("Zażółć", encoding="utf-8")

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()

    assert window.editor_widget.convert_encoding("windows-1250") is True
    assert window.editor_widget.encoding == "windows-1250"
    assert window.editor_widget.has_unsaved_changes()

    assert window.editor_widget.save_file() is True
    assert path.read_bytes() == "Zażółć".encode("windows-1250")

    window.close()


def test_conversion_rejects_unrepresentable_characters(
    editor_modules, theme_manager, tmp_path, qapp, mocker
):
    plugin_module, _editor_window = editor_modules
    warning = mocker.patch.object(_editor_window.QMessageBox, "warning")
    path = tmp_path / "note.txt"
    path.write_text("😀", encoding="utf-8")

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()

    assert window.editor_widget.convert_encoding("windows-1250") is False
    assert window.editor_widget.encoding == "utf-8"
    assert not window.editor_widget.has_unsaved_changes()
    warning.assert_called_once()

    window.close()


def test_find_next_selects_the_query(
    editor_modules, theme_manager, tmp_path, qapp
):
    plugin_module, _editor_window = editor_modules
    path = tmp_path / "note.txt"
    path.write_text("alpha beta alpha", encoding="utf-8")

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()

    assert window.editor_widget.find_next("alpha") is True
    assert window.editor_widget.editor.textCursor().selectedText() == "alpha"

    window.close()


def test_replace_next_replaces_the_selected_match_and_selects_the_next(
    editor_modules, theme_manager, tmp_path, qapp
):
    plugin_module, _editor_window = editor_modules
    path = tmp_path / "note.txt"
    path.write_text("alpha beta alpha", encoding="utf-8")

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()
    widget = window.editor_widget

    assert widget.replace_next("alpha", "gamma") is True
    assert widget.editor.toPlainText() == "alpha beta alpha"

    assert widget.replace_next("alpha", "gamma") is True
    assert widget.editor.toPlainText() == "gamma beta alpha"

    assert widget.replace_next("alpha", "gamma") is True
    assert widget.editor.toPlainText() == "gamma beta gamma"

    _close_without_prompt(window)


def test_replace_all_replaces_every_match_and_returns_the_count(
    editor_modules, theme_manager, tmp_path, qapp
):
    plugin_module, _editor_window = editor_modules
    path = tmp_path / "note.txt"
    path.write_text("alpha beta alpha", encoding="utf-8")

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()

    count = window.editor_widget.replace_all("alpha", "x")

    assert count == 2
    assert window.editor_widget.editor.toPlainText() == "x beta x"

    _close_without_prompt(window)


def test_replace_all_can_be_case_sensitive(
    editor_modules, theme_manager, tmp_path, qapp
):
    plugin_module, _editor_window = editor_modules
    path = tmp_path / "note.txt"
    path.write_text("Alpha alpha ALPHA", encoding="utf-8")

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()

    count = window.editor_widget.replace_all("alpha", "x", case_sensitive=True)

    assert count == 1
    assert window.editor_widget.editor.toPlainText() == "Alpha x ALPHA"

    _close_without_prompt(window)


def test_save_as_writes_a_new_file_and_adopts_the_path(
    editor_modules, theme_manager, tmp_path, qapp
):
    plugin_module, _editor_window = editor_modules
    path = tmp_path / "note.txt"
    path.write_text("original", encoding="utf-8")
    new_path = tmp_path / "renamed.py"

    plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()
    _type_at_end(window, " changed")

    assert window.editor_widget.save_file_as(str(new_path)) is True

    assert new_path.read_text(encoding="utf-8") == "original changed"
    assert path.read_text(encoding="utf-8") == "original"
    assert window.editor_widget.file_path == str(new_path)
    assert window.file_path == str(new_path)
    assert not window.editor_widget.has_unsaved_changes()
    assert "renamed.py" in window.windowTitle()
    assert plugin.open_editors[str(new_path)] is window
    assert str(path) not in plugin.open_editors
    assert window.editor_widget.highlighter.lexer.name == "Python"

    window.close()
    assert str(new_path) not in plugin.open_editors


def test_save_as_asks_for_a_path(
    editor_modules, theme_manager, tmp_path, qapp, mocker
):
    plugin_module, _editor_window = editor_modules
    path = tmp_path / "note.txt"
    path.write_text("original", encoding="utf-8")
    new_path = tmp_path / "asked.txt"
    mocker.patch(
        "PyQt6.QtWidgets.QFileDialog.getSaveFileName",
        return_value=(str(new_path), ""),
    )

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()

    assert window.editor_widget.save_file_as() is True
    assert new_path.read_text(encoding="utf-8") == "original"

    window.close()


def test_find_replace_dialog_replaces_all_and_reports_the_count(
    editor_modules, theme_manager, tmp_path, qapp
):
    plugin_module, _editor_window = editor_modules
    path = tmp_path / "note.txt"
    path.write_text("one two one", encoding="utf-8")

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()

    window.editor_widget.show_find_replace_dialog()
    dialog = window.editor_widget._find_replace_dialog
    try:
        dialog.find_edit.setText("one")
        dialog.replace_edit.setText("three")

        assert dialog.replace_all() == 2

        assert window.editor_widget.editor.toPlainText() == "three two three"
        assert "2" in dialog.status_label.text()
    finally:
        dialog.close()

    _close_without_prompt(window)


def test_save_as_toolbar_action_opens_the_file_dialog(
    editor_modules, theme_manager, tmp_path, qapp, mocker
):
    from app.translation_manager import translation_manager

    plugin_module, _editor_window = editor_modules
    path = tmp_path / "note.txt"
    path.write_text("original", encoding="utf-8")
    new_path = tmp_path / "toolbar.txt"
    mocker.patch(
        "PyQt6.QtWidgets.QFileDialog.getSaveFileName",
        return_value=(str(new_path), ""),
    )

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()

    action = next(
        action
        for action in window.editor_widget.toolbar.actions()
        if action.text()
        == translation_manager.translate("StandardEditor", "Save As...")
    )
    action.trigger()

    assert new_path.read_text(encoding="utf-8") == "original"

    window.close()


def test_unknown_extension_falls_back_to_text_without_a_warning(
    editor_modules, theme_manager, tmp_path, qapp, caplog
):
    plugin_module, _editor_window = editor_modules
    path = tmp_path / "file.md2"
    path.write_text("plain text", encoding="utf-8")

    with caplog.at_level(logging.DEBUG):
        _plugin, window = _open_editor(plugin_module, path, theme_manager)
        qapp.processEvents()

    lexer_records = [
        record
        for record in caplog.records
        if "Could not guess lexer" in record.getMessage()
    ]
    assert window.editor_widget.highlighter.lexer.name == "Text only"
    assert lexer_records
    assert all(record.levelno < logging.WARNING for record in lexer_records)

    window.close()


def test_save_as_to_an_unknown_extension_does_not_warn(
    editor_modules, theme_manager, tmp_path, qapp, caplog
):
    plugin_module, _editor_window = editor_modules
    path = tmp_path / "note.txt"
    path.write_text("plain text", encoding="utf-8")
    new_path = tmp_path / "file.md2"

    _plugin, window = _open_editor(plugin_module, path, theme_manager)
    qapp.processEvents()

    with caplog.at_level(logging.DEBUG):
        assert window.editor_widget.save_file_as(str(new_path)) is True

    lexer_records = [
        record
        for record in caplog.records
        if "Could not guess lexer" in record.getMessage()
    ]
    assert window.editor_widget.highlighter.lexer.name == "Text only"
    assert lexer_records
    assert all(record.levelno < logging.WARNING for record in lexer_records)

    window.close()
