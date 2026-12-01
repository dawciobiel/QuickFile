# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import os

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QDialogButtonBox,
    QMainWindow,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from .editor_widget import EditorWidget
from app.translation_manager import translation_manager


class EditorWindow(QMainWindow):
    """Non-modal editor window with the usual window controls.

    A ``QDialog`` shown with ``exec()`` blocked the host application and had no
    minimise/maximise buttons. This window behaves like the bundled file viewer:
    the plugin calls ``show()`` and keeps it in ``open_editors``.
    """

    closed = pyqtSignal()
    file_path_changed = pyqtSignal(str, str)

    def __init__(self, file_path, theme_manager, parent=None):
        super().__init__(parent)
        self.file_path = file_path
        self._update_window_title()
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinMaxButtonsHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.resize(800, 600)

        self.editor_widget = EditorWidget(file_path, theme_manager, self)
        self.editor_widget.file_path_changed.connect(
            self._on_editor_file_path_changed
        )

        self.replace_shortcut = QShortcut(QKeySequence("Ctrl+H"), self)
        self.replace_shortcut.activated.connect(
            lambda: self.editor_widget.show_find_replace_dialog(focus_replace=True)
        )

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.button_box.accepted.connect(self.save_and_close)
        self.button_box.rejected.connect(self.close)

        central = QWidget(self)
        layout = QVBoxLayout(central)
        layout.addWidget(self.editor_widget)
        layout.addWidget(self.button_box)
        self.setCentralWidget(central)

    def _update_window_title(self):
        self.setWindowTitle(
            translation_manager.translate("StandardEditor", "Editor - {name}").format(
                name=os.path.basename(self.file_path)
            )
        )

    def _on_editor_file_path_changed(self, old_path, new_path):
        self.file_path = new_path
        self._update_window_title()
        self.file_path_changed.emit(old_path, new_path)

    def save_and_close(self):
        if self.editor_widget.save_file():
            self.close()

    def closeEvent(self, event):
        if not self.editor_widget.has_unsaved_changes():
            self.closed.emit()
            super().closeEvent(event)
            return

        choice = QMessageBox.question(
            self,
            translation_manager.translate("StandardEditor", "Unsaved Changes"),
            translation_manager.translate(
                "StandardEditor", "Save changes to {name}?"
            ).format(name=os.path.basename(self.file_path)),
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )

        if choice == QMessageBox.StandardButton.Save:
            if not self.editor_widget.save_file():
                event.ignore()
                return
        elif choice != QMessageBox.StandardButton.Discard:
            event.ignore()
            return

        self.closed.emit()
        super().closeEvent(event)

    def keyPressEvent(self, event):
        if (
            event.key() == Qt.Key.Key_F
            and event.modifiers() == Qt.KeyboardModifier.ControlModifier
        ):
            self.editor_widget.show_find_replace_dialog()
            event.accept()
        elif event.key() == Qt.Key.Key_F3:
            self.editor_widget.find_next()
            event.accept()
        else:
            super().keyPressEvent(event)
