# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Clicking a panel makes it the active panel.

Specification: ``docs/architecture/file-browser/folder-browser.md``.

Before this change only ``TAB`` and tab switching updated
``FolderBrowser.active_panel_widget``. Clicking an item in the inactive panel
selected the row, but the panel stayed inactive, so the next keyboard action
still ran in the other panel.
"""

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest


def _browser_and_panels(window):
    browser = window.folder_browser
    return (
        browser,
        browser.get_left_panel_widget(),
        browser.get_right_panel_widget(),
    )


def test_clicking_an_inactive_panel_activates_it(main_window, qapp):
    window, _env = main_window
    browser, left, right = _browser_and_panels(window)

    browser.set_active_panel(left)
    qapp.processEvents()

    view = right.file_view.view
    index = view.model().index(0, 0)
    position = view.visualRect(index).center()
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=position)
    qapp.processEvents()

    assert browser.active_panel_widget is right
    assert right.file_view.view.property("activePanel") is True
    assert left.file_view.view.property("activePanel") is False
    assert right.file_view.view.hasFocus()


def test_clicking_the_path_field_activates_the_panel_and_keeps_focus(
    main_window, qapp
):
    window, _env = main_window
    browser, left, right = _browser_and_panels(window)

    browser.set_active_panel(left)
    left.file_view.view.setFocus()
    qapp.processEvents()

    QTest.mouseClick(right.path_edit, Qt.MouseButton.LeftButton)
    qapp.processEvents()

    assert browser.active_panel_widget is right
    assert right.path_edit.hasFocus()


def test_clicking_inside_the_active_panel_keeps_it_active(main_window, qapp):
    window, _env = main_window
    browser, left, right = _browser_and_panels(window)

    browser.set_active_panel(right)
    qapp.processEvents()

    view = right.file_view.view
    index = view.model().index(0, 0)
    position = view.visualRect(index).center()
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=position)
    qapp.processEvents()

    assert browser.active_panel_widget is right
    assert right.file_view.view.property("activePanel") is True
    assert left.file_view.view.property("activePanel") is False
    assert right.file_view.view.hasFocus()
