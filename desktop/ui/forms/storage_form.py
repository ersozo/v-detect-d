"""Storage limits for alarm snapshots ("Depolama")."""

import asyncio

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget

from backend.config import save_settings
from backend.storage import PROTECTED_DAYS
from desktop.core.app_state import AppState
from desktop.ui.info_button import InfoButton

RETENTION_INFO = (
    "<b>Saklama süresi</b>"
    "<table cellspacing='0' cellpadding='3'>"
    "<tr><td>•</td><td>Süresi geçen görseller kalıcı olarak silinir</td></tr>"
    "<tr><td>•</td><td>0 = sınırsız</td></tr>"
    "<tr><td><span style='color:#34d399'>✓</span></td>"
    "<td>Veri toplama kayıtları otomatik silinmez</td></tr></table>")
DISK_INFO = (
    "<b>Sınır aşılırsa</b>"
    "<table cellspacing='0' cellpadding='3'>"
    "<tr><td>1.</td><td>En eski alarm görselleri kalıcı olarak silinir<br>"
    f"<span style='color:#9ca3af'>Son {PROTECTED_DAYS} gün korunur</span></td></tr>"
    "<tr><td>2.</td><td>Yer yetmezse veri toplama ve alarm sürerken<br>"
    "saniyede bir kaydedilen görseller duraklatılır</td></tr>"
    "<tr><td><span style='color:#34d399'>✓</span></td>"
    "<td>Alarm başlangıç görseli her zaman kaydedilir</td></tr></table>"
    "<span style='color:#9ca3af'>0 = kapalı</span>")


class DiskUsageBar(QWidget):
    """How full the disk is, with a mark at the limit; red above the limit."""

    def __init__(self, percent: float | None, parent=None):
        super().__init__(parent)
        self.percent = percent  # None: not measured yet
        self.limit = 0          # 0: off
        self.setFixedHeight(16)

    def set_limit(self, limit: int) -> None:
        self.limit = limit
        self.update()

    def exceeded(self) -> bool:
        return self.percent is not None and self.limit > 0 and self.percent > self.limit

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        w = self.width()
        p.setBrush(QColor("#d1d5db"))
        p.drawRoundedRect(QRectF(0, 4, w, 8), 4, 4)
        if self.percent:
            p.setBrush(QColor("#ef4444" if self.exceeded() else "#3b82f6"))
            p.drawRoundedRect(QRectF(0, 4, max(8.0, w * self.percent / 100), 8), 4, 4)
        if self.limit:
            p.setBrush(self.palette().color(QPalette.WindowText))
            p.drawRect(QRectF(w * self.limit / 100 - 1, 0, 2, 16))


class StorageFormDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Depolama Ayarları")
        self.setMinimumWidth(460)
        guard = AppState.storage

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        usage_row = QHBoxLayout()
        title = QLabel("Disk kullanımı")
        title.setStyleSheet("font-weight: bold;")
        self.usage_label = QLabel()
        usage_row.addWidget(title)
        usage_row.addStretch()
        usage_row.addWidget(self.usage_label)
        layout.addLayout(usage_row)
        self.usage_bar = DiskUsageBar(guard.disk_percent)
        layout.addWidget(self.usage_bar)
        layout.addSpacing(6)

        self.days_spin = QSpinBox()
        self.days_spin.setRange(0, 3650)
        self.days_spin.setSuffix(" gün")
        self.days_spin.setSpecialValueText("Sınırsız")
        self.days_spin.setValue(guard.settings["retention_days"])
        self.disk_spin = QSpinBox()
        self.disk_spin.setRange(0, 99)
        self.disk_spin.setPrefix("%")
        self.disk_spin.setSpecialValueText("Kapalı")
        self.disk_spin.setValue(guard.settings["max_disk_percent"])
        self._add_row(layout, "Alarm görsellerini sakla", RETENTION_INFO, self.days_spin)
        self._add_row(layout, "Disk doluluk sınırı", DISK_INFO, self.disk_spin)

        # Deleting is permanent: this stays visible, not only behind an icon
        self.retention_hint = QLabel()
        self.retention_hint.setStyleSheet("color: #6b7280;")
        layout.addWidget(self.retention_hint)
        layout.addSpacing(4)

        self.days_spin.valueChanged.connect(self._update_texts)
        self.disk_spin.valueChanged.connect(self._update_texts)
        self._update_texts()
        self.days_spin.setFocus()  # not the first info icon

        btns = QHBoxLayout()
        btns.addStretch()
        cancel = QPushButton("İptal")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Kaydet")
        save.clicked.connect(self.save)
        btns.addWidget(cancel)
        btns.addWidget(save)
        layout.addLayout(btns)

    @staticmethod
    def _add_row(layout, text: str, info_html: str, spin: QSpinBox) -> None:
        row = QHBoxLayout()
        row.setSpacing(6)
        spin.setFixedWidth(120)
        spin.setAccessibleName(text)
        row.addWidget(QLabel(text))
        row.addWidget(InfoButton(info_html, f"{text}: bilgi"))
        row.addStretch()
        row.addWidget(spin)
        layout.addLayout(row)

    def _update_texts(self) -> None:
        days, limit = self.days_spin.value(), self.disk_spin.value()
        self.retention_hint.setText(
            f"{days} günden eski alarm görselleri kalıcı olarak silinir." if days
            else "Alarm görselleri süreye göre silinmez.")
        self.usage_bar.set_limit(limit)
        percent, exceeded = self.usage_bar.percent, self.usage_bar.exceeded()
        usage = "Ölçülüyor…" if percent is None else f"%{percent:.0f} dolu"
        limit_text = f"sınır %{limit}" + (" aşıldı" if exceeded else "") if limit else "sınır kapalı"
        self.usage_label.setText(f"{usage}  ·  {limit_text}")
        self.usage_label.setStyleSheet(
            "color: #dc2626; font-weight: bold;" if exceeded else "color: #6b7280;")

    def save(self):
        settings = {"retention_days": self.days_spin.value(), "max_disk_percent": self.disk_spin.value()}
        AppState.storage.settings = settings
        save_settings(settings)
        try:
            asyncio.get_running_loop().create_task(AppState.storage.check())  # apply now
        except RuntimeError:
            pass  # no event loop (tests): the periodic check applies it
        self.accept()
