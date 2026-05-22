"""NameY - rename research PDFs from their metadata.

The Qt user interface: folder picker, customisable filename template, an
editable review table, and a safe batch rename.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog,
    QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QProgressBar, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

import crossref
import ocr
import openalex
from metadata import PaperMetadata, extract_local, merge
from renamer import (AUTHOR_STYLES, CASES, OUTPUT_SUBDIR, SEPARATORS,
                     TITLE_LENGTHS, TemplateOptions, copy_file, find_pdfs,
                     rename_file, render_filename, resolve_unique)


def _asset_path(name: str) -> str:
    """Absolute path to a bundled asset, working both in dev and when frozen."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


# Online lookup services: UI label -> internal value.
ONLINE_SOURCES = {
    "Off": "off",
    "CrossRef": "crossref",
    "OpenAlex": "openalex",
    "CrossRef + OpenAlex": "both",
}


def _services_for(source: str):
    """Return the source modules to query, in priority order."""
    if source == "crossref":
        return [crossref]
    if source == "openalex":
        return [openalex]
    if source == "both":
        return [crossref, openalex]
    return []

# Table column indices.
COL_CHECK, COL_ORIG, COL_AUTHOR, COL_YEAR, COL_TITLE, COL_JOURNAL, COL_NEW, COL_SOURCE = range(8)

# A neutral sample used only for the live template preview.
_SAMPLE = PaperMetadata(
    authors=["Lovelace", "Babbage"], year="1843",
    title="Notes on the Analytical Engine and Its Operations",
    journal="Scientific Memoirs", doi="10.1000/example", source="crossref",
)

STYLESHEET = """
QWidget { background: #F4F5F7; color: #1F2328; font-size: 13px;
    font-family: -apple-system, "SF Pro Text", "Helvetica Neue", Arial, sans-serif; }
QFrame#card { background: #FFFFFF; border: 1px solid #E4E6EA; border-radius: 10px; }
QLabel#title { font-size: 22px; font-weight: 600; color: #15171A; }
QLabel#subtitle { color: #6B7280; }
QLabel#section { font-weight: 600; color: #374151; }
QLabel#fieldlabel { color: #6B7280; font-size: 12px; }
QLabel#preview { color: #3F58D0; font-family: "SF Mono", "Menlo", monospace; }
QLabel#count { color: #6B7280; }
QPushButton { background: #FFFFFF; border: 1px solid #D4D7DD; border-radius: 8px;
    padding: 7px 14px; }
QPushButton:hover { background: #EFF0F3; }
QPushButton:disabled { color: #9CA3AF; background: #F2F3F5; border-color: #E4E6EA; }
QPushButton#primary { background: #4F6BED; color: #FFFFFF; border: none; font-weight: 600; }
QPushButton#primary:hover { background: #3F58D0; }
QPushButton#primary:disabled { background: #BCC4F2; color: #EEF0FB; }
QPushButton#chip { background: #EEF1FE; color: #3F58D0; border: none;
    border-radius: 12px; padding: 4px 12px; font-size: 12px; }
QPushButton#chip:hover { background: #E0E5FC; }
QPushButton#ghost { background: transparent; border: none; color: #4F6BED; padding: 4px 6px; }
QPushButton#ghost:hover { color: #3F58D0; }
QLineEdit, QComboBox { background: #FFFFFF; border: 1px solid #D4D7DD;
    border-radius: 7px; padding: 6px 9px; }
QLineEdit:focus, QComboBox:focus { border: 1px solid #4F6BED; }
QLineEdit:read-only { background: #F7F8F9; color: #4B5563; }
QComboBox::drop-down { border: none; width: 18px; }
QCheckBox { spacing: 6px; }
QTableWidget { background: #FFFFFF; border: 1px solid #E4E6EA; border-radius: 10px;
    gridline-color: transparent; alternate-background-color: #FAFBFC; }
QTableWidget::item { padding: 5px 7px; }
QTableWidget::item:selected { background: #EEF1FE; color: #1F2328; }
QHeaderView::section { background: #FAFAFB; color: #6B7280; padding: 7px 7px;
    border: none; border-bottom: 1px solid #E4E6EA; font-weight: 600; }
QProgressBar { background: #ECEDEF; border: none; border-radius: 5px; }
QProgressBar::chunk { background: #4F6BED; border-radius: 5px; }
QStatusBar { color: #6B7280; }
QStatusBar::item { border: none; }
"""


class ScanWorker(QThread):
    """Scans a folder for PDFs and extracts metadata off the UI thread."""

    counted = Signal(int)
    result = Signal(object)        # (Path, PaperMetadata)
    progressed = Signal(int)
    done = Signal(bool)            # True if cancelled

    def __init__(self, folder, recursive, source, mailto, use_ocr=False):
        super().__init__()
        self.folder = folder
        self.recursive = recursive
        self.source = source        # "off" | "crossref" | "openalex" | "both"
        self.mailto = mailto
        self.use_ocr = use_ocr
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        pdfs = find_pdfs(self.folder, self.recursive)
        self.counted.emit(len(pdfs))
        for index, path in enumerate(pdfs, start=1):
            if self._cancel:
                self.done.emit(True)
                return
            meta = extract_local(path, use_ocr=self.use_ocr)
            if self.source != "off":
                meta = self._resolve_online(meta)
            self.result.emit((path, meta))
            self.progressed.emit(index)
        self.done.emit(False)

    def _resolve_online(self, meta):
        """Enrich `meta` from the chosen online source(s).

        With a DOI, the services resolve it directly. Without a DOI but with a
        title, they are asked to find the paper by title instead, which lets
        NameY recover a DOI and clean metadata for papers that have neither.
        """
        services = _services_for(self.source)
        if not services:
            return meta
        errors = []
        if meta.doi:
            for svc in services:
                try:
                    resolved = svc.lookup_doi(meta.doi, self.mailto)
                    if not resolved.is_empty():
                        return merge(resolved, meta)
                except Exception as exc:
                    errors.append(f"{svc.__name__} DOI lookup failed: {exc}")
        elif meta.title:
            for svc in services:
                try:
                    found = svc.search_title(meta.title, meta.year, self.mailto)
                    if not found.is_empty():
                        return merge(found, meta)
                except Exception as exc:
                    errors.append(f"{svc.__name__} title search failed: {exc}")
        if errors:
            extra = " / ".join(errors)
            meta.note = f"{meta.note} / {extra}" if meta.note else extra
        return meta


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("NameY")
        self.resize(1140, 760)
        self.setMinimumSize(900, 560)

        self.settings = QSettings("NameY", "NameY")
        self.folder = ""
        self.rows = []          # [{"path": Path, "meta": PaperMetadata}, ...]
        self.worker = None
        self._loading = False   # guards programmatic table edits
        self._ocr_available = ocr.is_available()

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(12)

        self._build_menus()
        layout.addWidget(self._build_folder_card())
        layout.addWidget(self._build_template_card())
        layout.addWidget(self._build_table_area(), 1)
        layout.addLayout(self._build_bottom_bar())

        icon_file = _asset_path("icon.png")
        if os.path.exists(icon_file):
            self.setWindowIcon(QIcon(icon_file))

        self.statusBar().showMessage("Choose a folder of PDFs to begin.")
        self._restore_settings()
        self._update_preview()

    # ----- UI construction -------------------------------------------------

    def _build_menus(self):
        """Native menu bar. On macOS this appears at the top of the screen.

        Quit and About carry standard roles, so macOS moves them into the
        application menu automatically, exactly as a native app behaves.
        """
        bar = self.menuBar()

        file_menu = bar.addMenu("File")
        self.act_open = QAction("Select Folder...", self)
        self.act_open.setShortcut(QKeySequence.Open)
        self.act_open.triggered.connect(self._choose_folder)
        file_menu.addAction(self.act_open)

        self.act_scan = QAction("Scan Folder", self)
        self.act_scan.setShortcut(QKeySequence("Ctrl+R"))
        self.act_scan.triggered.connect(self._start_scan)
        file_menu.addAction(self.act_scan)

        self.act_rename = QAction("Rename / Copy Selected", self)
        self.act_rename.setShortcut(QKeySequence("Ctrl+S"))
        self.act_rename.triggered.connect(self._rename_selected)
        self.act_rename.setEnabled(False)
        file_menu.addAction(self.act_rename)

        file_menu.addSeparator()
        quit_act = QAction("Quit NameY", self)
        quit_act.setShortcut(QKeySequence.Quit)
        quit_act.setMenuRole(QAction.QuitRole)
        quit_act.triggered.connect(self.close)
        file_menu.addAction(quit_act)

        edit_menu = bar.addMenu("Edit")
        select_all = QAction("Select All", self)
        select_all.setShortcut(QKeySequence("Ctrl+A"))
        select_all.triggered.connect(lambda: self._set_all_checks(Qt.Checked))
        edit_menu.addAction(select_all)

        deselect_all = QAction("Deselect All", self)
        deselect_all.setShortcut(QKeySequence("Ctrl+Shift+A"))
        deselect_all.triggered.connect(lambda: self._set_all_checks(Qt.Unchecked))
        edit_menu.addAction(deselect_all)

        help_menu = bar.addMenu("Help")
        guide = QAction("NameY Help", self)
        guide.triggered.connect(self._show_help)
        help_menu.addAction(guide)

        about = QAction("About NameY", self)
        about.setMenuRole(QAction.AboutRole)
        about.triggered.connect(self._show_about)
        help_menu.addAction(about)

    def _show_about(self):
        QMessageBox.about(
            self, "About NameY",
            "<b>NameY</b><br><br>"
            "Renames research PDFs from their metadata - author, year, "
            "title and journal.<br><br>"
            "Reads embedded metadata, can OCR scanned PDFs, and verifies "
            "details online through CrossRef and OpenAlex.",
        )

    def _show_help(self):
        QMessageBox.information(
            self, "NameY Help",
            "1. Select Folder - choose where your PDFs are.\n"
            "2. Scan Folder - NameY reads each PDF's metadata.\n"
            "3. Review the table and edit any field that looks wrong.\n"
            "4. Adjust the filename pattern to taste.\n"
            "5. Rename (or, with Keep originals, Copy) the selected files.\n\n"
            "Online lookup uses CrossRef and/or OpenAlex to verify details "
            "and to find papers by title when they carry no DOI.",
        )

    def _build_folder_card(self):
        card = QFrame()
        card.setObjectName("card")
        outer = QVBoxLayout(card)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(9)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.path_edit = QLineEdit()
        self.path_edit.setReadOnly(True)
        self.path_edit.setPlaceholderText("No folder selected")

        choose = QPushButton("Choose Folder...")
        choose.clicked.connect(self._choose_folder)

        self.scan_btn = QPushButton("Scan")
        self.scan_btn.setObjectName("primary")
        self.scan_btn.clicked.connect(self._start_scan)

        top.addWidget(self.path_edit, 1)
        top.addWidget(choose)
        top.addWidget(self.scan_btn)
        outer.addLayout(top)

        opts = QHBoxLayout()
        opts.setSpacing(16)
        self.recursive_chk = QCheckBox("Include subfolders")
        self.keep_chk = QCheckBox("Keep originals (copy renamed files into a NameY subfolder)")
        self.keep_chk.toggled.connect(self._update_counts)
        self.ocr_chk = QCheckBox("OCR scanned PDFs (read papers with no text layer)")
        if self._ocr_available:
            self.ocr_chk.setToolTip(
                "Renders pages and reads the text so a DOI can be found in "
                "scanned or older PDFs. Runs only on PDFs that have no text "
                "layer, so it does not slow down normal files."
            )
        else:
            # OCR ships with NameY; this only happens if its components
            # failed to load. The app still works without it.
            self.ocr_chk.setEnabled(False)
            self.ocr_chk.setToolTip("OCR components are unavailable in this installation.")
        opts.addWidget(self.recursive_chk)
        opts.addWidget(self.keep_chk)
        opts.addWidget(self.ocr_chk)
        opts.addStretch(1)
        outer.addLayout(opts)
        return card

    def _build_template_card(self):
        card = QFrame()
        card.setObjectName("card")
        outer = QVBoxLayout(card)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(9)

        heading = QLabel("Filename pattern")
        heading.setObjectName("section")
        outer.addWidget(heading)

        self.pattern_edit = QLineEdit()
        self.pattern_edit.setText("{author}_{year}_{title}")
        self.pattern_edit.textChanged.connect(self._on_template_changed)
        outer.addWidget(self.pattern_edit)

        chips = QHBoxLayout()
        chips.setSpacing(6)
        insert_label = QLabel("Insert field:")
        insert_label.setObjectName("fieldlabel")
        chips.addWidget(insert_label)
        for token in ("author", "year", "title", "journal", "doi"):
            chip = QPushButton(token)
            chip.setObjectName("chip")
            chip.setCursor(Qt.PointingHandCursor)
            chip.clicked.connect(lambda _=False, t=token: self._insert_token(t))
            chips.addWidget(chip)
        chips.addStretch(1)
        outer.addLayout(chips)

        # Option controls.
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)

        self.author_combo = QComboBox()
        self.author_combo.addItems(AUTHOR_STYLES.keys())
        self.length_combo = QComboBox()
        self.length_combo.addItems(TITLE_LENGTHS.keys())
        self.length_combo.setCurrentText("Medium (12 words)")
        self.case_combo = QComboBox()
        self.case_combo.addItems(CASES.keys())
        self.sep_combo = QComboBox()
        self.sep_combo.addItems(SEPARATORS.keys())
        for combo in (self.author_combo, self.length_combo, self.case_combo, self.sep_combo):
            combo.currentTextChanged.connect(self._on_template_changed)

        specs = [
            ("Authors", self.author_combo),
            ("Title length", self.length_combo),
            ("Capitalisation", self.case_combo),
            ("Word separator", self.sep_combo),
        ]
        for col, (label_text, widget) in enumerate(specs):
            label = QLabel(label_text)
            label.setObjectName("fieldlabel")
            grid.addWidget(label, 0, col)
            grid.addWidget(widget, 1, col)
        for col in range(len(specs)):
            grid.setColumnStretch(col, 1)
        outer.addLayout(grid)

        # Online lookup row.
        cross = QHBoxLayout()
        cross.setSpacing(10)
        source_label = QLabel("Online lookup:")
        source_label.setObjectName("fieldlabel")
        self.source_combo = QComboBox()
        self.source_combo.addItems(ONLINE_SOURCES.keys())
        self.source_combo.setCurrentText("CrossRef")
        self.source_combo.setToolTip(
            "Verify metadata against an online index. CrossRef and OpenAlex "
            "are free scholarly databases; either can also find a paper by "
            "its title when it has no DOI."
        )
        self.email_edit = QLineEdit()
        self.email_edit.setPlaceholderText("you@example.com  -  optional, speeds up lookups")
        self.email_edit.setMaximumWidth(300)
        cross.addWidget(source_label)
        cross.addWidget(self.source_combo)
        cross.addWidget(self.email_edit)
        cross.addStretch(1)
        outer.addLayout(cross)

        self.preview_label = QLabel()
        self.preview_label.setObjectName("preview")
        self.preview_label.setWordWrap(True)
        outer.addWidget(self.preview_label)
        return card

    def _build_table_area(self):
        box = QWidget()
        wrap = QVBoxLayout(box)
        wrap.setContentsMargins(0, 0, 0, 0)
        wrap.setSpacing(8)

        toolbar = QHBoxLayout()
        select_all = QPushButton("Select all")
        select_all.setObjectName("ghost")
        select_all.clicked.connect(lambda: self._set_all_checks(Qt.Checked))
        select_none = QPushButton("Select none")
        select_none.setObjectName("ghost")
        select_none.clicked.connect(lambda: self._set_all_checks(Qt.Unchecked))
        self.count_label = QLabel("No PDFs scanned yet")
        self.count_label.setObjectName("count")
        toolbar.addWidget(select_all)
        toolbar.addWidget(select_none)
        toolbar.addStretch(1)
        toolbar.addWidget(self.count_label)
        wrap.addLayout(toolbar)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["", "Current name", "Author(s)", "Year", "Title", "Journal",
             "New name", "Source"]
        )
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(
            QAbstractItemView.DoubleClicked | QAbstractItemView.SelectedClicked
            | QAbstractItemView.EditKeyPressed
        )
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.cellDoubleClicked.connect(self._on_cell_double_clicked)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_TITLE, QHeaderView.Stretch)
        header.setSectionResizeMode(COL_NEW, QHeaderView.Stretch)
        for col in (COL_CHECK, COL_ORIG, COL_AUTHOR, COL_YEAR, COL_JOURNAL, COL_SOURCE):
            header.setSectionResizeMode(col, QHeaderView.Interactive)
        for col, width in ((COL_CHECK, 34), (COL_ORIG, 200), (COL_AUTHOR, 150),
                           (COL_YEAR, 58), (COL_JOURNAL, 150), (COL_SOURCE, 88)):
            self.table.setColumnWidth(col, width)
        wrap.addWidget(self.table, 1)
        return box

    def _build_bottom_bar(self):
        row = QHBoxLayout()
        row.setSpacing(10)

        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        self.progress.setVisible(False)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self._cancel_scan)

        self.rename_btn = QPushButton("Rename selected")
        self.rename_btn.setObjectName("primary")
        self.rename_btn.setEnabled(False)
        self.rename_btn.clicked.connect(self._rename_selected)

        row.addWidget(self.progress, 1)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.rename_btn)
        return row

    # ----- template handling ----------------------------------------------

    def _current_options(self):
        return TemplateOptions(
            pattern=self.pattern_edit.text().strip() or "{author}_{year}_{title}",
            author_style=AUTHOR_STYLES[self.author_combo.currentText()],
            title_max_words=TITLE_LENGTHS[self.length_combo.currentText()],
            case=CASES[self.case_combo.currentText()],
            word_sep=SEPARATORS[self.sep_combo.currentText()],
        )

    def _insert_token(self, token):
        self.pattern_edit.insert("{%s}" % token)
        self.pattern_edit.setFocus()

    def _on_template_changed(self, *_):
        self._update_preview()
        self._recompute_all()

    def _update_preview(self):
        name = render_filename(_SAMPLE, self._current_options())
        self.preview_label.setText("Preview:   " + name)

    # ----- folder + scanning ----------------------------------------------

    def _choose_folder(self):
        start = self.folder or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Choose a folder of PDFs", start)
        if chosen:
            self.folder = chosen
            self.path_edit.setText(chosen)

    def _start_scan(self):
        if self.worker is not None:
            return  # a scan is already running
        if not self.folder or not os.path.isdir(self.folder):
            QMessageBox.warning(self, "NameY", "Please choose a folder first.")
            return
        self._loading = True
        self.table.setRowCount(0)
        self._loading = False
        self.rows.clear()
        self._update_counts()

        self.worker = ScanWorker(
            self.folder,
            self.recursive_chk.isChecked(),
            ONLINE_SOURCES.get(self.source_combo.currentText(), "off"),
            self.email_edit.text().strip(),
            use_ocr=self.ocr_chk.isChecked() and self.ocr_chk.isEnabled(),
        )
        self.worker.counted.connect(self._on_counted)
        self.worker.result.connect(self._on_result)
        self.worker.progressed.connect(self.progress.setValue)
        self.worker.done.connect(self._on_scan_done)

        self._set_scanning(True)
        self.statusBar().showMessage("Scanning...")
        self.worker.start()

    def _cancel_scan(self):
        if self.worker:
            self.worker.cancel()
            self.statusBar().showMessage("Cancelling...")

    def _on_counted(self, total):
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(0)
        if total == 0:
            self.statusBar().showMessage("No PDF files found in that folder.")

    def _on_result(self, payload):
        path, meta = payload
        self._add_row(path, meta)

    def _on_scan_done(self, cancelled):
        self._set_scanning(False)
        total = len(self.rows)
        if cancelled:
            self.statusBar().showMessage(f"Scan cancelled - {total} PDF(s) loaded.")
        else:
            self.statusBar().showMessage(
                f"Scan complete - {total} PDF(s). Review the names, then rename."
            )
        self.worker = None

    def _set_scanning(self, scanning):
        self.scan_btn.setDisabled(scanning)
        self.act_scan.setDisabled(scanning)
        self.act_open.setDisabled(scanning)
        self.recursive_chk.setDisabled(scanning)
        self.keep_chk.setDisabled(scanning)
        if self._ocr_available:
            self.ocr_chk.setDisabled(scanning)
        self.cancel_btn.setVisible(scanning)
        self.progress.setVisible(scanning)
        if scanning:
            self.rename_btn.setEnabled(False)
            self.act_rename.setEnabled(False)
        else:
            self._update_counts()

    # ----- table population + editing -------------------------------------

    def _make_item(self, text, editable):
        item = QTableWidgetItem(text or "")
        if editable:
            item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled | Qt.ItemIsEditable)
        else:
            item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
        return item

    def _add_row(self, path, meta):
        self._loading = True
        row = self.table.rowCount()
        self.table.insertRow(row)

        check = QTableWidgetItem()
        check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        usable = meta.source in ("crossref", "openalex", "embedded", "ocr") \
            and not meta.is_empty()
        check.setCheckState(Qt.Checked if usable else Qt.Unchecked)
        self.table.setItem(row, COL_CHECK, check)

        self.table.setItem(row, COL_ORIG, self._make_item(path.name, False))
        self.table.setItem(row, COL_AUTHOR, self._make_item("; ".join(meta.authors), True))
        self.table.setItem(row, COL_YEAR, self._make_item(meta.year, True))
        self.table.setItem(row, COL_TITLE, self._make_item(meta.title, True))
        self.table.setItem(row, COL_JOURNAL, self._make_item(meta.journal, True))
        self.table.setItem(row, COL_NEW, self._make_item("", True))

        labels = {
            "crossref": "CrossRef", "openalex": "OpenAlex",
            "embedded": "Embedded", "ocr": "OCR", "none": "Not found",
        }
        source_item = self._make_item(labels.get(meta.source, "Not found"), False)
        if meta.note:
            source_item.setToolTip(meta.note)
        if meta.source == "none":
            source_item.setForeground(QColor("#C0392B"))
        self.table.setItem(row, COL_SOURCE, source_item)

        self.rows.append({"path": path, "meta": meta})
        self._loading = False
        self._recompute_row(row)
        self._update_counts()

    def _recompute_row(self, row):
        record = self.rows[row]
        name = render_filename(
            record["meta"], self._current_options(), fallback_stem=record["path"].stem
        )
        self._loading = True
        item = self.table.item(row, COL_NEW)
        item.setText(name)
        unchanged = name == record["path"].name
        item.setForeground(QColor("#9AA0A8") if unchanged else QColor("#3F58D0"))
        self._loading = False

    def _recompute_all(self):
        for row in range(len(self.rows)):
            self._recompute_row(row)

    def _on_item_changed(self, item):
        if self._loading:
            return
        row, col = item.row(), item.column()
        if col == COL_CHECK:
            self._update_counts()
            return
        if col in (COL_AUTHOR, COL_YEAR, COL_TITLE, COL_JOURNAL):
            meta = self.rows[row]["meta"]
            text = item.text()
            if col == COL_AUTHOR:
                meta.authors = [p.strip() for p in text.split(";") if p.strip()]
            elif col == COL_YEAR:
                meta.year = text.strip()
            elif col == COL_TITLE:
                meta.title = text.strip()
            elif col == COL_JOURNAL:
                meta.journal = text.strip()
            self._recompute_row(row)

    def _on_cell_double_clicked(self, row, col):
        if col == COL_ORIG:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.rows[row]["path"])))

    def _set_all_checks(self, state):
        self._loading = True
        for row in range(self.table.rowCount()):
            self.table.item(row, COL_CHECK).setCheckState(state)
        self._loading = False
        self._update_counts()

    def _checked_count(self):
        total = 0
        for row in range(self.table.rowCount()):
            item = self.table.item(row, COL_CHECK)
            if item and item.checkState() == Qt.Checked:
                total += 1
        return total

    def _update_counts(self):
        total = self.table.rowCount()
        selected = self._checked_count()
        if total:
            self.count_label.setText(f"{total} PDF(s)  -  {selected} selected")
        else:
            self.count_label.setText("No PDFs scanned yet")
        verb = "Copy" if self.keep_chk.isChecked() else "Rename"
        if selected:
            self.rename_btn.setText(f"{verb} {selected} file(s)")
        else:
            self.rename_btn.setText(f"{verb} selected")
        scanning = self.worker is not None
        enabled = selected > 0 and not scanning
        self.rename_btn.setEnabled(enabled)
        self.act_rename.setEnabled(enabled)

    # ----- the rename action ----------------------------------------------

    def _rename_selected(self):
        keep = self.keep_chk.isChecked()
        out_dir = Path(self.folder) / OUTPUT_SUBDIR if keep else None

        plan = []           # [(row, src Path, dst Path), ...]
        taken = set()
        for row, record in enumerate(self.rows):
            if self.table.item(row, COL_CHECK).checkState() != Qt.Checked:
                continue
            new_name = self.table.item(row, COL_NEW).text().strip()
            if not new_name:
                continue
            if not new_name.lower().endswith(".pdf"):
                new_name += ".pdf"
            src = record["path"]
            if keep:
                # Copy into the NameY subfolder; same name there is fine.
                dst = resolve_unique(out_dir / new_name, taken)
            else:
                # Rename in place; skip files whose name would not change.
                if new_name == src.name:
                    continue
                dst = resolve_unique(src.with_name(new_name), taken)
            taken.add(str(dst).lower())
            plan.append((row, src, dst))

        if not plan:
            QMessageBox.information(
                self, "NameY",
                "Nothing to do.\n\nTick the rows you want" + (
                    "." if keep else
                    " and make sure their new names differ from the current ones."
                ),
            )
            return

        if keep:
            question = (
                f"Copy {len(plan)} file(s) into:\n{out_dir}\n\n"
                "The originals are left untouched."
            )
        else:
            question = (
                f"Rename {len(plan)} file(s)?\n\nThis changes the files on disk. "
                "The action cannot be undone from within NameY."
            )
        if QMessageBox.question(self, "NameY", question) != QMessageBox.Yes:
            return

        done, errors = 0, []
        for row, src, dst in plan:
            try:
                if keep:
                    copy_file(src, dst)
                    # Original is unchanged; just clear the tick.
                    self._loading = True
                    self.table.item(row, COL_CHECK).setCheckState(Qt.Unchecked)
                    self._loading = False
                else:
                    rename_file(src, dst)
                    self.rows[row]["path"] = dst
                    self._loading = True
                    self.table.item(row, COL_ORIG).setText(dst.name)
                    self.table.item(row, COL_CHECK).setCheckState(Qt.Unchecked)
                    self._loading = False
                    self._recompute_row(row)
                done += 1
            except Exception as exc:
                errors.append(f"{src.name}  ->  {exc}")

        self._update_counts()
        verb = "Copied" if keep else "Renamed"
        if errors:
            QMessageBox.warning(
                self, "NameY",
                f"{verb} {done} file(s). {len(errors)} failed:\n\n"
                + "\n".join(errors[:12]),
            )
        else:
            msg = f"{verb} {done} file(s) successfully."
            if keep:
                msg += f"  ->  {out_dir}"
            self.statusBar().showMessage(msg)

    # ----- settings persistence -------------------------------------------

    def _restore_settings(self):
        s = self.settings
        self.pattern_edit.setText(s.value("pattern", "{author}_{year}_{title}"))
        for combo, key in (
            (self.author_combo, "authors"), (self.length_combo, "length"),
            (self.case_combo, "case"), (self.sep_combo, "separator"),
        ):
            value = s.value(key, "")
            if value and combo.findText(value) >= 0:
                combo.setCurrentText(value)
        self.recursive_chk.setChecked(s.value("recursive", False, type=bool))
        saved_source = s.value("online_source", "CrossRef")
        if self.source_combo.findText(saved_source) >= 0:
            self.source_combo.setCurrentText(saved_source)
        self.keep_chk.setChecked(s.value("keep_originals", False, type=bool))
        if self._ocr_available:
            self.ocr_chk.setChecked(s.value("use_ocr", False, type=bool))
        self.email_edit.setText(s.value("email", ""))
        folder = s.value("folder", "")
        if folder and os.path.isdir(folder):
            self.folder = folder
            self.path_edit.setText(folder)

    def closeEvent(self, event):
        s = self.settings
        s.setValue("pattern", self.pattern_edit.text())
        s.setValue("authors", self.author_combo.currentText())
        s.setValue("length", self.length_combo.currentText())
        s.setValue("case", self.case_combo.currentText())
        s.setValue("separator", self.sep_combo.currentText())
        s.setValue("recursive", self.recursive_chk.isChecked())
        s.setValue("online_source", self.source_combo.currentText())
        s.setValue("keep_originals", self.keep_chk.isChecked())
        s.setValue("use_ocr", self.ocr_chk.isChecked())
        s.setValue("email", self.email_edit.text())
        s.setValue("folder", self.folder)
        if self.worker:
            self.worker.cancel()
            self.worker.wait(2000)
        super().closeEvent(event)


def main():
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("NameY")
    app.setApplicationDisplayName("NameY")
    icon_file = _asset_path("icon.png")
    if os.path.exists(icon_file):
        app.setWindowIcon(QIcon(icon_file))
    app.setStyleSheet(STYLESHEET)
    window = MainWindow()
    window.show()
    app.exec()


if __name__ == "__main__":
    main()
