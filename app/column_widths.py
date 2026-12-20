# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Persist user-resized file-list column widths in ``settings.json``.

Widths are keyed by a stable column name rather than by index, because the
local view shifts columns when permissions, owner or group columns are
toggled. Only an actual user resize schedules a save; programmatic layout
changes and default widths never overwrite the stored mapping.
"""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject, QTimer
from PyQt6.QtWidgets import QHeaderView

COLUMN_WIDTHS_SETTING = "file_list_column_widths"
SAVE_DELAY_MS = 250


def _valid_widths(value):
    if not isinstance(value, dict):
        return {}
    widths = {}
    for key, width in value.items():
        if not isinstance(key, str):
            continue
        if isinstance(width, bool) or not isinstance(width, int) or width <= 0:
            continue
        widths[key] = width
    return widths


class ColumnWidthPersistence(QObject):
    """Saves horizontal-header widths after the user resizes a section."""

    def __init__(self, header: QHeaderView, settings_manager, setting_key=COLUMN_WIDTHS_SETTING):
        super().__init__(header)
        self._header = header
        self._settings_manager = settings_manager
        self._setting_key = setting_key
        self._column_keys: list[str | None] = []
        self._restoring = False
        self._pending = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SAVE_DELAY_MS)
        self._timer.timeout.connect(self.flush)
        header.sectionResized.connect(self._on_section_resized)
        header.installEventFilter(self)

    def configure(self, column_keys, defaults=None):
        self.flush()
        self._column_keys = list(column_keys)
        defaults = defaults or {}
        saved = self._load_widths()

        self._restoring = True
        try:
            for column in range(len(self._column_keys)):
                self._header.setSectionResizeMode(
                    column, QHeaderView.ResizeMode.Interactive
                )
            for column, key in enumerate(self._column_keys):
                if key is None:
                    continue
                width = saved.get(key, defaults.get(key))
                if width:
                    self._header.resizeSection(column, width)
        finally:
            self._restoring = False

    def flush(self):
        if not self._pending:
            return
        self._pending = False
        self._timer.stop()
        widths = self._load_widths()
        for column, key in enumerate(self._column_keys):
            if key is None or column >= self._header.count():
                continue
            widths[key] = self._header.sectionSize(column)
        self._settings_manager.set_setting(self._setting_key, widths)

    def _load_widths(self):
        return _valid_widths(
            self._settings_manager.get_setting(self._setting_key, {})
        )

    def _on_section_resized(self, column, _old_size, _new_size):
        if self._restoring:
            return
        if column >= len(self._column_keys) or self._column_keys[column] is None:
            return
        self._pending = True
        self._timer.start()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.MouseButtonRelease:
            self.flush()
        return super().eventFilter(watched, event)
