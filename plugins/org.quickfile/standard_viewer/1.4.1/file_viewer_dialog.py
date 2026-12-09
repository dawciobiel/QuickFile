# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import os

from PyQt6 import uic
from PyQt6.QtCore import Qt, pyqtSignal, QRect, QSize
from PyQt6.QtGui import QAction, QPainter, QColor, QActionGroup, QPixmap
from PyQt6.QtWidgets import QMainWindow, QPlainTextEdit, QWidget, QComboBox, QLabel, QMessageBox, QSizePolicy, QToolBar, QStackedWidget, \
    QStatusBar, QTextBrowser

# Try to import Pygments
try:
    from pygments import highlight
    from pygments.lexers import get_lexer_for_filename
    from pygments.lexers.special import TextLexer
    from pygments.formatters import HtmlFormatter
    from pygments.util import ClassNotFound

    PYGMENTS_AVAILABLE = True
except ImportError:
    PYGMENTS_AVAILABLE = False

from app.translation_manager import translation_manager
from app.theme_manager import ThemeManager
from utils.encoding import COMMON_ENCODINGS, DEFAULT_ENCODING, detect_encoding
from utils.icon_manager import get_colorized_icon
from utils.win_paths import display_path, extended_path

#: Display label for each codec offered by the encoding selector.
ENCODING_LABELS = {
    "utf-8": "UTF-8",
    "utf-8-sig": "UTF-8 (BOM)",
    "utf-16": "UTF-16",
    "utf-32": "UTF-32",
    "windows-1250": "Windows-1250",
    "windows-1252": "Windows-1252",
    "iso-8859-2": "ISO-8859-2",
    "latin-1": "Latin-1",
}


class LineNumberArea(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QSize(self.get_width(), 0)

    def get_width(self):
        digits = 1
        max_num = max(1, self.editor.blockCount())
        while max_num >= 10:
            max_num //= 10
            digits += 1

        space = 3 + self.editor.fontMetrics().horizontalAdvance('9') * digits
        return space

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(Qt.GlobalColor.lightGray))

        block = self.editor.firstVisibleBlock()
        block_number = block.blockNumber()
        top = round(self.editor.blockBoundingGeometry(block).translated(self.editor.contentOffset()).top())
        bottom = top + round(self.editor.blockBoundingRect(block).height())

        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                number = str(block_number + 1)
                painter.setPen(Qt.GlobalColor.black)
                painter.drawText(0, top, self.width(), self.editor.fontMetrics().height(),
                                 Qt.AlignmentFlag.AlignRight, number)

            block = block.next()
            top = bottom
            bottom = top + round(self.editor.blockBoundingRect(block).height())
            block_number += 1


class FileViewerWindow(QMainWindow):
    closed = pyqtSignal()

    IMAGE_EXTENSIONS = ['.png', '.jpg', '.jpeg', '.bmp', '.gif', '.svg', '.ico', '.tiff', '.webp']
    MARKDOWN_EXTENSIONS = ['.md', '.markdown']

    # Type hinting for UI elements loaded dynamically
    text_edit: QPlainTextEdit
    image_label: QLabel
    toolBar: QToolBar
    stackedWidget: QStackedWidget
    text_page: QWidget
    image_page: QWidget
    rich_text_page: QWidget
    rich_text_browser: QTextBrowser
    statusBar: QStatusBar

    def __init__(self, file_path, theme_manager: ThemeManager, parent=None):
        super().__init__(parent)

        ui_path = os.path.join(os.path.dirname(__file__), "file_viewer_dialog.ui")
        uic.loadUi(ui_path, self)

        self.setWindowFlags(Qt.WindowType.Window)

        self.file_path = display_path(file_path)
        self.theme_manager = theme_manager
        self.raw_bytes = b''
        self.current_view_mode = 'text'
        self.current_encoding = DEFAULT_ENCODING
        self.original_pixmap = None
        self.lexer = None
        self.icon_color = self.theme_manager.get_current_theme_data().get("foreground", "#000000")

        self.setWindowTitle(f"{translation_manager.translate('FileViewer', 'File Viewer')} - {self.file_path}")

        self.line_number_area = LineNumberArea(self.text_edit)

        self.text_edit.blockCountChanged.connect(self.update_line_number_area_width)
        self.text_edit.updateRequest.connect(self.update_line_number_area)
        self.text_edit.cursorPositionChanged.connect(self.highlight_current_line)

        # Fix for image resizing issue: allow label to shrink
        self.image_label.setMinimumSize(1, 1)
        self.image_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

        self._setup_toolbar()
        self._load_file()

        self.update_line_number_area_width(0)

    def _setup_toolbar(self):
        # Properties Action
        icon_path = os.path.join(os.path.dirname(__file__), "icons", "properties.svg")
        if os.path.exists(icon_path):
            icon = get_colorized_icon(icon_path, self.icon_color)
            self.properties_action = QAction(icon, translation_manager.translate("FileViewer", "Properties"), self)
        else:
            self.properties_action = QAction(translation_manager.translate("FileViewer", "Properties"), self)

        self.properties_action.triggered.connect(self.open_properties)
        self.toolBar.addAction(self.properties_action)

        self.toolBar.addSeparator()

        # Word Wrap Action
        self.wrap_action = QAction(translation_manager.translate("FileViewer", "Word Wrap"), self)
        self.wrap_action.setCheckable(True)
        self.wrap_action.setChecked(True)
        self.wrap_action.triggered.connect(self.toggle_word_wrap)
        self.toolBar.addAction(self.wrap_action)

        # Line Numbers Action
        self.line_numbers_action = QAction(translation_manager.translate("FileViewer", "Line Numbers"), self)
        self.line_numbers_action.setCheckable(True)
        self.line_numbers_action.setChecked(True)
        self.line_numbers_action.triggered.connect(self.toggle_line_numbers)
        self.toolBar.addAction(self.line_numbers_action)

        self.toolBar.addSeparator()

        # Encoding ComboBox
        self.encoding_combo = QComboBox(self)
        for encoding in COMMON_ENCODINGS:
            self.encoding_combo.addItem(
                ENCODING_LABELS.get(encoding, encoding), encoding
            )
        self.encoding_combo.currentIndexChanged.connect(
            self._on_encoding_changed
        )
        self.toolBar.addWidget(self.encoding_combo)

        self.toolBar.addSeparator()

        # View Mode Actions
        self.view_mode_group = QActionGroup(self)
        self.view_mode_group.setExclusive(True)

        self.text_mode_action = QAction(
            translation_manager.translate("FileViewer", "Text"), self
        )
        self.text_mode_action.setCheckable(True)
        self.text_mode_action.setChecked(True)
        self.text_mode_action.triggered.connect(lambda: self.change_view_mode('text'))
        self.toolBar.addAction(self.text_mode_action)
        self.view_mode_group.addAction(self.text_mode_action)

        self.picture_mode_action = QAction(
            translation_manager.translate("FileViewer", "Picture"), self
        )
        self.picture_mode_action.setCheckable(True)
        self.picture_mode_action.triggered.connect(lambda: self.change_view_mode('picture'))
        self.toolBar.addAction(self.picture_mode_action)
        self.view_mode_group.addAction(self.picture_mode_action)
        
        self.markdown_mode_action = QAction(
            translation_manager.translate("FileViewer", "Markdown"), self
        )
        self.markdown_mode_action.setCheckable(True)
        self.markdown_mode_action.triggered.connect(lambda: self.change_view_mode('markdown'))
        self.toolBar.addAction(self.markdown_mode_action)
        self.view_mode_group.addAction(self.markdown_mode_action)

        self.code_mode_action = QAction(
            translation_manager.translate("FileViewer", "Code"), self
        )
        self.code_mode_action.setCheckable(True)
        self.code_mode_action.triggered.connect(lambda: self.change_view_mode('code'))
        self.toolBar.addAction(self.code_mode_action)
        self.view_mode_group.addAction(self.code_mode_action)

        self.toolBar.addSeparator()  # Add separator before binary modes

        self.hex_mode_action = QAction("HEX", self)
        self.hex_mode_action.setCheckable(True)
        self.hex_mode_action.triggered.connect(lambda: self.change_view_mode('hex'))
        self.toolBar.addAction(self.hex_mode_action)
        self.view_mode_group.addAction(self.hex_mode_action)

        self.dec_mode_action = QAction("DEC", self)
        self.dec_mode_action.setCheckable(True)
        self.dec_mode_action.triggered.connect(lambda: self.change_view_mode('dec'))
        self.toolBar.addAction(self.dec_mode_action)
        self.view_mode_group.addAction(self.dec_mode_action)

        self.bin_mode_action = QAction("BIN", self)
        self.bin_mode_action.setCheckable(True)
        self.bin_mode_action.triggered.connect(lambda: self.change_view_mode('bin'))
        self.toolBar.addAction(self.bin_mode_action)
        self.view_mode_group.addAction(self.bin_mode_action)

    def _load_file(self):
        file_extension = os.path.splitext(self.file_path)[1].lower()
        native_path = extended_path(self.file_path)

        # Read file content first
        try:
            with open(native_path, 'rb') as f:
                self.raw_bytes = f.read(1024 * 1024 * 10)  # Read max 10MB
        except Exception as e:
            self.text_edit.setPlainText(
                translation_manager.translate(
                    "FileViewer", "Could not read file: {error}"
                ).format(error=e)
            )
            self.stackedWidget.setCurrentWidget(self.text_page)
            return

        self._auto_detect_encoding()

        # Text, Markdown and Code stay available for every file: the
        # extension only chooses the initial mode, and the user can switch
        # modes by hand. Picture needs a decodable image, so it stays disabled
        # until one is loaded.
        self.picture_mode_action.setEnabled(False)

        if file_extension in self.IMAGE_EXTENSIONS:
            self.original_pixmap = QPixmap()
            try:
                with open(native_path, 'rb') as image_file:
                    self.original_pixmap.loadFromData(image_file.read())
            except OSError:
                pass
            if not self.original_pixmap.isNull():
                self.picture_mode_action.setEnabled(True)
                self.picture_mode_action.setChecked(True)
                self.change_view_mode('picture')
                return
        
        elif file_extension in self.MARKDOWN_EXTENSIONS:
            self.markdown_mode_action.setEnabled(True)
            self.markdown_mode_action.setChecked(True)
            self.change_view_mode('markdown')
            return

        # Explicitly handle .txt as plain text to avoid "Code" mode with TextLexer
        if file_extension == '.txt':
            self.text_mode_action.setChecked(True)
            self.change_view_mode('text')
            return

        # Try to detect code
        if PYGMENTS_AVAILABLE:
            try:
                self.lexer = get_lexer_for_filename(self.file_path)
                # If the detected lexer is just a generic TextLexer, prefer standard text mode
                if isinstance(self.lexer, TextLexer):
                    self.text_mode_action.setChecked(True)
                    self.change_view_mode('text')
                    return

                self.code_mode_action.setEnabled(True)
                self.code_mode_action.setChecked(True)
                self.change_view_mode('code')
                return
            except ClassNotFound:
                pass

        # Fallback to text
        self.text_mode_action.setChecked(True)
        self.change_view_mode('text')

    def open_properties(self):
        # Try to access the main window's logic handler
        parent = self.parent()
        if parent and hasattr(parent, 'application_logic_handler'):
            parent.application_logic_handler.show_properties_dialog(parent=self)
        else:
            QMessageBox.warning(
                self,
                translation_manager.translate("FileViewer", "Error"),
                translation_manager.translate(
                    "FileViewer", "Could not access application logic."
                ),
            )

    def _auto_detect_encoding(self):
        """Pick the encoding from the bytes and reflect it in the selector."""
        self.current_encoding = detect_encoding(self.raw_bytes)

        index = self.encoding_combo.findData(self.current_encoding)
        if index < 0:
            # A system codec such as cp1250 may not be in the fixed list.
            self.encoding_combo.blockSignals(True)
            self.encoding_combo.addItem(
                self.current_encoding, self.current_encoding
            )
            index = self.encoding_combo.findData(self.current_encoding)
        self.encoding_combo.blockSignals(True)
        self.encoding_combo.setCurrentIndex(index)
        self.encoding_combo.blockSignals(False)

    def update_display(self):
        content = ""
        status_message = ""

        # Update controls visibility/enabled state
        is_text_mode = self.current_view_mode == 'text'
        self.wrap_action.setEnabled(is_text_mode)
        self.line_numbers_action.setEnabled(is_text_mode)
        self.encoding_combo.setEnabled(is_text_mode)

        if self.current_view_mode == 'picture':
            self.stackedWidget.setCurrentWidget(self.image_page)
            if self.original_pixmap and not self.original_pixmap.isNull():
                self._update_image_scale()
                status_message = translation_manager.translate(
                    "FileViewer", "Image: {width}x{height}"
                ).format(
                    width=self.original_pixmap.width(),
                    height=self.original_pixmap.height(),
                )
            else:
                self.image_label.setText(
                    translation_manager.translate(
                        "FileViewer", "Invalid Image"
                    )
                )
            self.statusBar.showMessage(status_message, 0)
            return

        if self.current_view_mode == 'markdown':
            self.stackedWidget.setCurrentWidget(self.rich_text_page)
            # Reset style sheet for markdown to use default theme colors
            self.rich_text_browser.setStyleSheet("")
            try:
                text = self.raw_bytes.decode(self.current_encoding)
                self.rich_text_browser.setMarkdown(text)
                status_message = translation_manager.translate(
                    "FileViewer", "View Mode: Markdown"
                )
            except UnicodeDecodeError:
                self.rich_text_browser.setPlainText(
                    translation_manager.translate(
                        "FileViewer",
                        "Error: Cannot decode file with {encoding}",
                    ).format(encoding=self.current_encoding)
                )
                status_message = translation_manager.translate(
                    "FileViewer", "Error: Invalid encoding for Markdown"
                )

            self.statusBar.showMessage(status_message, 0)
            return

        if self.current_view_mode == 'code':
            self.stackedWidget.setCurrentWidget(self.rich_text_page)
            try:
                text = self.raw_bytes.decode(self.current_encoding)
                if PYGMENTS_AVAILABLE and self.lexer:
                    # Always use monokai for code view to ensure consistency and readability
                    # regardless of the application theme.
                    formatter = HtmlFormatter(full=True, style='monokai', noclasses=True,
                                              cssstyles='margin:0; padding:0; line-height: 1.2;')
                    html_content = highlight(text, self.lexer, formatter)

                    # Get background color from the formatter style to match QTextBrowser background
                    style_bg_color = formatter.style.background_color

                    # Inject custom CSS to remove borders/margins from pre tag and set body background
                    custom_css = f"""
                    <style>
                        body {{ background-color: {style_bg_color}; }}
                        pre {{ margin: 0; padding: 0; border: none; background-color: {style_bg_color}; }}
                    </style>
                    """
                    # Insert CSS before </head>
                    html_content = html_content.replace('</head>', f'{custom_css}</head>')

                    # Set the widget background color to match Pygments style
                    self.rich_text_browser.setStyleSheet(f"background-color: {style_bg_color}; color: #f8f8f2;")

                    self.rich_text_browser.setHtml(html_content)
                    status_message = translation_manager.translate(
                        "FileViewer", "View Mode: Code ({lexer})"
                    ).format(lexer=self.lexer.name)
                else:
                    self.rich_text_browser.setStyleSheet("")
                    self.rich_text_browser.setPlainText(text)
                    status_message = translation_manager.translate(
                        "FileViewer", "View Mode: Code (No highlighter)"
                    )
            except UnicodeDecodeError:
                self.rich_text_browser.setPlainText(
                        translation_manager.translate(
                            "FileViewer",
                            "Error: Cannot decode file with {encoding}",
                        ).format(encoding=self.current_encoding)
                    )
                status_message = translation_manager.translate(
                        "FileViewer", "Error: Invalid encoding {encoding}"
                    ).format(encoding=self.current_encoding)

            self.statusBar.showMessage(status_message, 0)
            return

        # For other modes, switch to text page
        self.stackedWidget.setCurrentWidget(self.text_page)

        if self.current_view_mode == 'text':
            try:
                content = self.raw_bytes.decode(self.current_encoding)
                status_message = translation_manager.translate(
                    "FileViewer", "Encoding: {encoding}"
                ).format(encoding=self.current_encoding)
            except UnicodeDecodeError:
                content = translation_manager.translate(
                    "FileViewer",
                    "Cannot display file with encoding '{encoding}'.",
                ).format(encoding=self.current_encoding)
                status_message = translation_manager.translate(
                    "FileViewer",
                    "Error: Invalid encoding '{encoding}'",
                ).format(encoding=self.current_encoding)

        elif self.current_view_mode == 'hex':
            content = ' '.join(f'{byte:02x}' for byte in self.raw_bytes)
            status_message = translation_manager.translate(
                "FileViewer", "View Mode: HEX"
            )

        elif self.current_view_mode == 'dec':
            content = ' '.join(f'{byte}' for byte in self.raw_bytes)
            status_message = translation_manager.translate(
                "FileViewer", "View Mode: DEC"
            )

        elif self.current_view_mode == 'bin':
            content = ' '.join(f'{byte:08b}' for byte in self.raw_bytes)
            status_message = translation_manager.translate(
                "FileViewer", "View Mode: BIN"
            )

        self.text_edit.setPlainText(content)
        self.statusBar.showMessage(status_message, 0)

    def _update_image_scale(self):
        if self.original_pixmap and not self.original_pixmap.isNull():
            # Scale the image to fit the label, keeping aspect ratio
            # Use SmoothTransformation for better quality
            scaled_pixmap = self.original_pixmap.scaled(
                self.image_label.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
            self.image_label.setPixmap(scaled_pixmap)

    def _on_encoding_changed(self, index):
        encoding = self.encoding_combo.itemData(index)
        if encoding:
            self.current_encoding = encoding
            self.update_display()

    def change_encoding(self, encoding_name):
        self.current_encoding = encoding_name.lower()
        self.update_display()

    def change_view_mode(self, mode):
        self.current_view_mode = mode
        self.update_display()

    def toggle_word_wrap(self, checked):
        if checked:
            self.text_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        else:
            self.text_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)

    def toggle_line_numbers(self, checked):
        self.line_number_area.setVisible(checked)
        self.update_line_number_area_width(0)

    def update_line_number_area_width(self, _):
        if self.line_numbers_action.isChecked():
            self.text_edit.setViewportMargins(self.line_number_area.get_width(), 0, 0, 0)
        else:
            self.text_edit.setViewportMargins(0, 0, 0, 0)

    def update_line_number_area(self, rect, dy):
        if dy:
            self.line_number_area.scroll(0, dy)
        else:
            self.line_number_area.update(0, rect.y(), self.line_number_area.width(), rect.height())

        if rect.contains(self.text_edit.viewport().rect()):
            self.update_line_number_area_width(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.stackedWidget.currentWidget() is self.text_page:
            cr = self.text_edit.contentsRect()
            self.line_number_area.setGeometry(QRect(cr.left(), cr.top(), self.line_number_area.get_width(), cr.height()))
        elif self.stackedWidget.currentWidget() is self.image_page:
            self._update_image_scale()

    def highlight_current_line(self):
        pass

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            # Esc closes the viewer, like a modal dialog, even when the focus
            # is inside the text area or the Markdown/Code browser.
            self.close()
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        self.closed.emit()
        super().closeEvent(event)
