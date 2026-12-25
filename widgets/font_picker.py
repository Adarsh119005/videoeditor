"""Searchable, click-to-open font dropdown and bundled font installer."""
from PySide6.QtCore import QEvent, QPoint, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QVBoxLayout, QWidget,
)

from core.text_styles import (
    FONT_CATALOG, catalog_installed, font_events, font_families,
    import_font, import_font_archive, install_catalog_font,
)

class _FontPopup(QFrame):
    dismissed = Signal()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.dismissed.emit()

class FontComboBox(QComboBox):
    """The whole non-editable field opens a searchable dropdown.

    Programmatic loads and database changes never write a project setting:
    only an explicit family choice emits familySelected.
    """
    familySelected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._family = "Arial"
        self._mixed = False
        self._families = []
        self._model_families = ()
        self.setEditable(False)
        self.setPlaceholderText("Mixed fonts")
        self.setMinimumContentsLength(10)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setToolTip("Click to choose or search fonts")
        self._popup = _FontPopup(self, Qt.WindowType.Popup)
        self._popup.setObjectName("fontDropdown")
        self._popup.setStyleSheet("""
            QFrame#fontDropdown { background:#222222; border:1px solid #555555; border-radius:4px; }
            QListWidget { background:#222222; border:none; color:#F0F0F0; }
            QListWidget::item { padding:6px; }
            QListWidget::item:selected { background:#EBC451; color:#171717; }
            QLineEdit { background:#171717; color:#F0F0F0; border:1px solid #555555; padding:7px; }
        """)
        box = QVBoxLayout(self._popup)
        box.setContentsMargins(6, 6, 6, 6)
        box.setSpacing(5)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search fonts…")
        self.list = QListWidget()
        self.list.setUniformItemSizes(True)
        self.empty = QLabel("No fonts found")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.hide()
        box.addWidget(self.search)
        box.addWidget(self.list, 1)
        box.addWidget(self.empty)
        self.search.textChanged.connect(self._filter)
        self.list.itemClicked.connect(self._choose_item)
        self.list.itemActivated.connect(self._choose_item)
        self.search.installEventFilter(self)
        self.list.installEventFilter(self)
        self._popup.dismissed.connect(self._reset_popup)
        self.activated.connect(self._activated)
        font_events().changed.connect(self.refresh)
        self.refresh()

    def current_family(self):
        return self._family

    def set_family(self, family, mixed=False):
        self._family = str(family or "Arial")
        self._mixed = bool(mixed)
        self._sync_combo()

    def _sync_combo(self):
        old = self.blockSignals(True)
        try:
            model_families = tuple(self._families)
            if self._family not in self._families:
                model_families += (self._family,)
            if model_families != self._model_families:
                self.clear()
                self.addItems(model_families)
                self._model_families = model_families
            self.setCurrentIndex(-1 if self._mixed else self.findText(self._family))
        finally:
            self.blockSignals(old)

    def refresh(self):
        self._families = font_families()
        self._sync_combo()
        if self._popup.isVisible():
            self._filter(self.search.text())

    def _filter(self, query):
        query = query.casefold().strip()
        self.list.clear()
        current = None
        for family in self._families:
            if query not in family.casefold():
                continue
            item = QListWidgetItem(family)
            item.setFont(QFont(family, 11))
            self.list.addItem(item)
            if family == self._family and not self._mixed:
                current = item
        self.empty.setVisible(self.list.count() == 0)
        if current is not None:
            self.list.setCurrentItem(current)
            self.list.scrollToItem(current)
        elif self.list.count():
            self.list.setCurrentRow(0)

    def showPopup(self):
        # Standard QComboBox only has a list; the custom popup also supports
        # a search field while retaining click-anywhere and keyboard selection.
        self.refresh()
        self.search.clear()
        self._filter("")
        below = self.mapToGlobal(QPoint(0, self.height()))
        above = self.mapToGlobal(QPoint(0, 0))
        screen = QApplication.screenAt(below) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        width = min(max(self.width(), 290), area.width())
        height = min(340, max(100, area.height()-12))
        x = max(area.left(), min(below.x(), area.right()-width+1))
        y = below.y()
        if y+height > area.bottom()+1 and above.y()-height >= area.top():
            y = above.y()-height
        y = max(area.top(), min(y, area.bottom()-height+1))
        self._popup.setGeometry(x, y, width, height)
        self._popup.show()
        self.search.setFocus(Qt.FocusReason.PopupFocusReason)

    def hidePopup(self):
        if hasattr(self, "_popup"):
            self._popup.hide()
        super().hidePopup()

    def _reset_popup(self):
        super().hidePopup()

    def _choose_item(self, item):
        if item is not None:
            self.choose_family(item.text())

    def choose_family(self, family):
        if family not in self._families:
            self.refresh()
        if family not in self._families:
            return
        self.set_family(family)
        self.hidePopup()
        self.familySelected.emit(family)

    def _activated(self, index):
        # Native closed-combo keyboard selection (no mutation on refresh).
        if 0 <= index < self.count():
            self.choose_family(self.itemText(index))

    def eventFilter(self, watched, event):
        if watched in (self.search, self.list) and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.hidePopup()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._choose_item(self.list.currentItem())
                return True
            if watched is self.search and key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                if self.list.count():
                    delta = 1 if key == Qt.Key.Key_Down else -1
                    row = max(0, min(self.list.count()-1, self.list.currentRow()+delta))
                    self.list.setCurrentRow(row)
                    self.list.scrollToItem(self.list.currentItem())
                return True
        return super().eventFilter(watched, event)


class FontLibraryDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Caption & text fonts")
        self.resize(480, 490)
        self.selected_family = None
        layout = QVBoxLayout(self)
        info = QLabel("Install included open-source fonts for offline use, or import downloaded font files and ZIPs.")
        info.setWordWrap(True)
        layout.addWidget(info)
        self.catalog = QListWidget()
        self.catalog.setWordWrap(True)
        layout.addWidget(self.catalog, 1)
        self.preview = QLabel("Aa  नमस्ते")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumHeight(62)
        self.preview.setWordWrap(True)
        self.preview.setStyleSheet("background:#171717;border:1px solid #404040;padding:8px;")
        layout.addWidget(self.preview)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        row = QHBoxLayout()
        self.install = QPushButton("Install & use")
        self.install.clicked.connect(self.install_selected)
        row.addWidget(self.install, 1)
        self.install_all_button = QPushButton("Install all")
        self.install_all_button.clicked.connect(self.install_all)
        row.addWidget(self.install_all_button, 1)
        layout.addLayout(row)
        more = QHBoxLayout()
        button = QPushButton("Import downloaded fonts…")
        button.clicked.connect(self.import_files)
        more.addWidget(button, 1)
        download = QPushButton("Download more fonts")
        download.clicked.connect(self.browse_fonts)
        more.addWidget(download, 1)
        layout.addLayout(more)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        layout.addWidget(close)
        self.catalog.currentRowChanged.connect(self.update_selection)
        self.refresh_catalog()

    def refresh_catalog(self):
        row = max(0, self.catalog.currentRow())
        self.catalog.clear()
        for key, family, description in FONT_CATALOG:
            state = "Installed" if catalog_installed(key) else "Available"
            item = QListWidgetItem(f"{family}  ·  {state}\n{description}")
            self.catalog.addItem(item)
        self.catalog.setCurrentRow(min(row, self.catalog.count()-1))
        self.update_selection()

    def update_selection(self, *_):
        row = self.catalog.currentRow()
        if not 0 <= row < len(FONT_CATALOG):
            self.install.setEnabled(False)
            return
        self.install.setEnabled(True)
        key, family, description = FONT_CATALOG[row]
        installed = catalog_installed(key)
        self.install.setText("Use font" if installed else "Install & use")
        self.preview.setText("नमस्ते दुनिया" if "Hindi (" in description or description.startswith("Hindi /") else "Aa  Make it happen")
        self.preview.setFont(QFont(family, 22) if installed else QFont("", 22))
        self.status.setText("Ready to use" if installed else "Included in the font pack — no internet required.")

    def install_selected(self):
        row = self.catalog.currentRow()
        if not 0 <= row < len(FONT_CATALOG):
            return
        key, family, _ = FONT_CATALOG[row]
        try:
            names = install_catalog_font(key)
            self.selected_family = family if family in names else names[0]
            self.accept()
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Font installation", str(error))

    def install_all(self):
        self.install_all_button.setEnabled(False)
        try:
            for key, *_ in FONT_CATALOG:
                install_catalog_font(key, notify=False)
            font_events().changed.emit()
            self.refresh_catalog()
            self.status.setText("All included fonts installed. Choose one to use.")
        except (OSError, ValueError) as error:
            font_events().changed.emit()
            self.refresh_catalog()
            QMessageBox.warning(self, "Font installation", str(error))
        finally:
            self.install_all_button.setEnabled(True)

    def import_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Import downloaded fonts", "", "Fonts and ZIP archives (*.ttf *.otf *.ttc *.zip)")
        if not paths:
            return
        families, errors = [], []
        for path in paths:
            try:
                loader = import_font_archive if path.lower().endswith(".zip") else import_font
                families.extend(loader(path, notify=False))
            except (OSError, ValueError) as error:
                errors.append(str(error))
        font_events().changed.emit()
        if errors:
            QMessageBox.warning(self, "Font import", "\n".join(errors))
        if families:
            self.selected_family = families[0]
            self.accept()

    def browse_fonts(self):
        if not QDesktopServices.openUrl(QUrl("https://fonts.google.com/")):
            QMessageBox.information(self, "Download fonts", "Visit https://fonts.google.com/ in your browser.")


class FontSelector(QWidget):
    """Reusable selector for the caption generator and text inspector."""
    familySelected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
        self.combo = FontComboBox()
        self.combo.familySelected.connect(self.familySelected)
        row.addWidget(self.combo, 1)
        self.library = QPushButton("Get fonts")
        self.library.setToolTip("Install included caption fonts or download/import more.")
        self.library.clicked.connect(self.open_library)
        row.addWidget(self.library)

    def current_family(self):
        return self.combo.current_family()

    def set_family(self, family, mixed=False):
        self.combo.set_family(family, mixed)

    def open_library(self):
        dialog = FontLibraryDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.selected_family:
            self.combo.choose_family(dialog.selected_family)
