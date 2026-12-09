# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

from PyQt6.QtCore import QRegularExpression
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from app.translation_manager import translation_manager


class FindReplaceDialog(QDialog):
    """Modeless find and replace panel for an ``EditorWidget``."""

    def __init__(self, editor_widget, parent=None):
        super().__init__(parent)
        self.editor_widget = editor_widget
        self.setWindowTitle(
            translation_manager.translate("StandardEditor", "Find and Replace")
        )
        self.setModal(False)

        self.find_edit = QLineEdit(self)
        self.find_edit.setText(editor_widget.last_search_query)
        self.replace_edit = QLineEdit(self)
        self.case_checkbox = QCheckBox(
            translation_manager.translate("StandardEditor", "Match case"), self
        )
        self.whole_words_checkbox = QCheckBox(
            translation_manager.translate("StandardEditor", "Whole words"), self
        )
        self.regex_checkbox = QCheckBox(
            translation_manager.translate(
                "StandardEditor", "Regular expression"
            ),
            self,
        )
        self.selection_checkbox = QCheckBox(
            translation_manager.translate("StandardEditor", "In selection"), self
        )
        self.status_label = QLabel("", self)

        self.find_button = QPushButton(
            translation_manager.translate("StandardEditor", "Find Next"), self
        )
        self.replace_button = QPushButton(
            translation_manager.translate("StandardEditor", "Replace"), self
        )
        self.replace_all_button = QPushButton(
            translation_manager.translate("StandardEditor", "Replace All"), self
        )
        self.close_button = QPushButton(
            translation_manager.translate("StandardEditor", "Close"), self
        )

        form = QGridLayout()
        form.addWidget(
            QLabel(translation_manager.translate("StandardEditor", "Find:"), self),
            0,
            0,
        )
        form.addWidget(self.find_edit, 0, 1, 1, 3)
        form.addWidget(
            QLabel(
                translation_manager.translate("StandardEditor", "Replace with:"), self
            ),
            1,
            0,
        )
        form.addWidget(self.replace_edit, 1, 1, 1, 3)

        options = QHBoxLayout()
        options.addWidget(self.case_checkbox)
        options.addWidget(self.whole_words_checkbox)
        options.addWidget(self.regex_checkbox)
        options.addWidget(self.selection_checkbox)
        options.addStretch(1)
        form.addLayout(options, 2, 1, 1, 3)

        buttons = QHBoxLayout()
        buttons.addWidget(self.find_button)
        buttons.addWidget(self.replace_button)
        buttons.addWidget(self.replace_all_button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.status_label)
        layout.addLayout(buttons)

        self.find_button.clicked.connect(self.find_next)
        self.replace_button.clicked.connect(self.replace)
        self.replace_all_button.clicked.connect(self.replace_all)
        self.close_button.clicked.connect(self.close)
        self.find_edit.returnPressed.connect(self.find_next)
        self.replace_edit.returnPressed.connect(self.replace)
        self.selection_checkbox.toggled.connect(
            lambda _checked: self.editor_widget.reset_search_range()
        )

    def focus_field(self, replace=False):
        if replace:
            self.replace_edit.setFocus()
            self.replace_edit.selectAll()
        else:
            self.find_edit.setFocus()
            self.find_edit.selectAll()

    def _search_options(self):
        return {
            "case_sensitive": self.case_checkbox.isChecked(),
            "whole_words": self.whole_words_checkbox.isChecked(),
            "regex": self.regex_checkbox.isChecked(),
            "in_selection": self.selection_checkbox.isChecked(),
        }

    def _validate_regex(self, query):
        if not self.regex_checkbox.isChecked():
            return True
        if QRegularExpression(query).isValid():
            return True
        self.status_label.setText(
            translation_manager.translate(
                "StandardEditor", "Invalid regular expression."
            )
        )
        return False

    def find_next(self):
        query = self.find_edit.text()
        if not query:
            return False
        if not self._validate_regex(query):
            return False
        found = self.editor_widget.find_next(query, **self._search_options())
        self.status_label.setText(
            ""
            if found
            else translation_manager.translate("StandardEditor", "No matches found.")
        )
        return found

    def replace(self):
        query = self.find_edit.text()
        if not query:
            return False
        if not self._validate_regex(query):
            return False
        replaced = self.editor_widget.replace_next(
            query,
            self.replace_edit.text(),
            **self._search_options(),
        )
        self.status_label.setText(
            ""
            if replaced
            else translation_manager.translate("StandardEditor", "No matches found.")
        )
        return replaced

    def replace_all(self):
        query = self.find_edit.text()
        if not query:
            return 0
        if not self._validate_regex(query):
            return 0
        count = self.editor_widget.replace_all(
            query,
            self.replace_edit.text(),
            **self._search_options(),
        )
        self.status_label.setText(
            translation_manager.translate(
                "StandardEditor", "Replaced {count} occurrence(s)."
            ).format(count=count)
        )
        return count
