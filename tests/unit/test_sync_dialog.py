# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Synchronization dialog option mapping."""

from utils.sync_dialog import SyncDialog


def test_default_dialog_options(qtbot):
    dialog = SyncDialog(None, "/left", "/right")
    qtbot.addWidget(dialog)

    assert dialog.source_dir_label.text() == "/left"
    assert dialog.dest_dir_label.text() == "/right"
    assert dialog.get_options() == {
        "two_way": False,
        "direction": "ltr",
        "left_to_right": True,
        "right_to_left": False,
        "include_subdirs": True,
        "delete": False,
        "by_content": False,
        "exclude_hidden": False,
        "include_patterns": "",
        "exclude_patterns": "",
        "min_size": None,
        "max_size": None,
        "conflict_policy": "newer",
    }


def test_dialog_maps_direction_filters_and_conflict_policy(qtbot):
    dialog = SyncDialog(None, "/left", "/right")
    qtbot.addWidget(dialog)
    dialog.two_way_sync_checkbox.setChecked(False)
    dialog.direction_combobox.setCurrentIndex(1)
    dialog.delete_files_checkbox.setChecked(True)
    dialog.include_subdirs_checkbox.setChecked(False)
    dialog.by_content_checkbox.setChecked(True)
    dialog.exclude_hidden_checkbox.setChecked(True)
    dialog.include_patterns_lineedit.setText("*.txt, *.jpg")
    dialog.exclude_patterns_lineedit.setText("*.tmp")
    dialog.min_size_spinbox.setValue(10)
    dialog.max_size_spinbox.setValue(2048)
    dialog.conflict_policy_combobox.setCurrentIndex(3)

    assert dialog.get_options() == {
        "two_way": False,
        "direction": "rtl",
        "left_to_right": False,
        "right_to_left": True,
        "include_subdirs": False,
        "delete": True,
        "by_content": True,
        "exclude_hidden": True,
        "include_patterns": "*.txt, *.jpg",
        "exclude_patterns": "*.tmp",
        "min_size": 10,
        "max_size": 2048,
        "conflict_policy": "skip",
    }


def test_two_way_disables_direction_choice(qtbot):
    dialog = SyncDialog(None, "/left", "/right")
    qtbot.addWidget(dialog)
    assert dialog.direction_combobox.isEnabled() is True
    dialog.two_way_sync_checkbox.setChecked(True)
    assert dialog.direction_combobox.isEnabled() is False
    options = dialog.get_options()
    assert options["two_way"] is True
    assert options["left_to_right"] is False
    assert options["right_to_left"] is False
