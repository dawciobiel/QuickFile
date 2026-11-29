# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import logging
import re

from PyQt6.QtCore import QByteArray, Qt
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

ICON_SIZES = (16, 24, 32, 48)


def get_colorized_icon(icon_path: str, new_color_hex: str) -> QIcon:
    """Load an SVG icon, recolor it and return a multi-size ``QIcon``.

    The SVG is rendered with ``QSvgRenderer``. The Qt SVG *image-format* plugin
    used by ``QPixmap.loadFromData(..., "svg")`` is not part of every Qt build,
    and without it the helper silently produced empty icons.
    """
    try:
        with open(icon_path, "r", encoding="utf-8") as handle:
            svg_data = handle.read()

        # Replace fill="colour" and stroke="colour", but keep fill="none" and
        # stroke="none" intact.
        fill_pattern = re.compile(r'(fill=")(?!none")[^"]*(")')
        stroke_pattern = re.compile(r'(stroke=")(?!none")[^"]*(")')

        def recolor(match):
            return f"{match.group(1)}{new_color_hex}{match.group(2)}"

        modified_svg_data = fill_pattern.sub(recolor, svg_data)
        modified_svg_data = stroke_pattern.sub(recolor, modified_svg_data)

        renderer = QSvgRenderer(QByteArray(modified_svg_data.encode("utf-8")))
        if not renderer.isValid():
            logging.error(f"Failed to render icon {icon_path}: invalid SVG data")
            return QIcon()

        icon = QIcon()
        for size in ICON_SIZES:
            pixmap = QPixmap(size, size)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            renderer.render(painter)
            painter.end()
            icon.addPixmap(pixmap)
        return icon

    except Exception as error:
        logging.error(f"Failed to colorize icon {icon_path}: {error}", exc_info=True)
        return QIcon(icon_path)
