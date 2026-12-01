"""Live log viewer ("Log") for the packaged app, where no console exists."""

import html
import logging
import os

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QVBoxLayout,
)

from backend.logging_setup import format_time
from desktop.core.app_state import AppState

MAX_LINES = 5000
REFRESH_MS = 300

LEVELS = [
    ("Tümü", logging.DEBUG),
    ("Bilgi ve üstü", logging.INFO),
    ("Uyarı ve üstü", logging.WARNING),
    ("Sadece hatalar", logging.ERROR),
]

LEVEL_LABELS = {
    logging.DEBUG: "DEBUG", logging.INFO: "BİLGİ", logging.WARNING: "UYARI",
    logging.ERROR: "HATA", logging.CRITICAL: "KRİTİK",
}
# Console look: white text on black; colours chosen to stay readable on black
LEVEL_COLORS = {logging.WARNING: "#fbbf24", logging.ERROR: "#f87171", logging.CRITICAL: "#f87171"}


class LogWindow(QDialog):
    """Non-modal window showing the in-memory log buffer, updated live."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Log")
        self.setWindowFlag(Qt.Window, True)
        self.setModal(False)
        self.resize(1000, 600)
        self.buffer = AppState.logging.buffer if AppState.logging else None
        self._last_seq = 0

        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.level_combo = QComboBox()
        for label, lvl in LEVELS:
            self.level_combo.addItem(label, lvl)
        self.level_combo.setCurrentIndex(1)
        self.source_combo = QComboBox()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Ara...")
        self.autoscroll_check = QCheckBox("Otomatik kaydır")
        self.autoscroll_check.setChecked(True)
        clear_btn = QPushButton("Görünümü Temizle")
        folder_btn = QPushButton("Log Klasörünü Aç")

        bar.addWidget(QLabel("Seviye:"))
        bar.addWidget(self.level_combo)
        bar.addWidget(QLabel("Kaynak:"))
        bar.addWidget(self.source_combo)
        bar.addWidget(self.search_input, stretch=1)
        bar.addWidget(self.autoscroll_check)
        bar.addWidget(clear_btn)
        bar.addWidget(folder_btn)
        layout.addLayout(bar)

        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(MAX_LINES)
        self.view.setLineWrapMode(QPlainTextEdit.NoWrap)
        mono = QFont("Consolas" if os.name == "nt" else "Menlo")
        mono.setStyleHint(QFont.Monospace)
        self.view.setFont(mono)
        self.view.setStyleSheet(
            "QPlainTextEdit { background-color: #000000; color: #ffffff;"
            " selection-background-color: #374151; selection-color: #ffffff; }"
        )
        layout.addWidget(self.view, stretch=1)

        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: #6b7280;")
        layout.addWidget(self.status_label)

        self.populate_sources()
        self.level_combo.currentIndexChanged.connect(self.rebuild)
        self.source_combo.currentIndexChanged.connect(self.rebuild)
        self.search_input.textChanged.connect(self.rebuild)
        clear_btn.clicked.connect(self.clear_view)
        folder_btn.clicked.connect(self.open_folder)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.rebuild()
        self.timer.start(REFRESH_MS)

    # ------------------------------------------------------------------
    def populate_sources(self):
        current = self.source_combo.currentData()
        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        self.source_combo.addItem("Tümü", None)
        self.source_combo.addItem("Sistem", "Sistem")
        self.source_combo.addItem("PLC", "PLC")
        for cam_id, cam in AppState.cameras.items():
            self.source_combo.addItem(f"Kamera: {cam.get('name', cam_id)}", cam_id)
        idx = self.source_combo.findData(current)
        self.source_combo.setCurrentIndex(max(0, idx))
        self.source_combo.blockSignals(False)

    def _source_label(self, source: str) -> str:
        cam = AppState.cameras.get(source)
        return cam.get("name", source) if cam else source

    def _matches(self, e: dict) -> bool:
        if e["level"] < self.level_combo.currentData():
            return False
        src = self.source_combo.currentData()
        if src is not None and e["source"] != src:
            return False
        needle = self.search_input.text().strip().lower()
        if needle and needle not in e["message"].lower() and needle not in self._source_label(e["source"]).lower():
            return False
        return True

    def _line(self, e: dict) -> str:
        text = (f"{format_time(e['time'])}  {LEVEL_LABELS.get(e['level'], e['level_name']):<6} "
                f"[{self._source_label(e['source'])}] {e['message']}")
        text = html.escape(text)
        color = LEVEL_COLORS.get(e["level"])
        return f'<span style="color:{color}">{text}</span>' if color else text

    def _append(self, entries: list[dict]) -> None:
        lines = [self._line(e) for e in entries if self._matches(e)]
        if not lines:
            return
        for line in lines:  # one block per line so MAX_LINES applies per line
            self.view.appendHtml(line)
        if self.autoscroll_check.isChecked():
            bar = self.view.verticalScrollBar()
            bar.setValue(bar.maximum())

    # ------------------------------------------------------------------
    def refresh(self):
        if not self.buffer:
            self.status_label.setText("Kayıt sistemi başlatılmadı.")
            return
        new = self.buffer.since(self._last_seq)
        if new:
            self._last_seq = new[-1]["seq"]
            self._append(new)
        log_file = AppState.logging.log_file if AppState.logging else ""
        self.status_label.setText(f"Log dosyası: {log_file}")

    def rebuild(self):
        """Re-filter everything in the buffer (filters changed)."""
        self.view.clear()
        self._last_seq = 0
        self.refresh()

    def clear_view(self):
        """Hide what is shown so far; new lines keep coming."""
        self.view.clear()
        if self.buffer:
            self._last_seq = self.buffer.last_seq

    def open_folder(self):
        if AppState.logging:
            QDesktopServices.openUrl(QUrl.fromLocalFile(AppState.logging.log_dir))

    def showEvent(self, event):
        self.populate_sources()  # cameras may have been added/renamed
        super().showEvent(event)
