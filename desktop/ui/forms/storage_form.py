"""Storage limits for alarm snapshots ("Depolama")."""

import asyncio

from PySide6.QtWidgets import QDialog, QFormLayout, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout

from backend.config import save_settings
from backend.storage import PROTECTED_DAYS
from desktop.core.app_state import AppState


class StorageFormDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Depolama Ayarları")
        self.setMinimumWidth(460)
        guard = AppState.storage

        layout = QVBoxLayout(self)
        form = QFormLayout()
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
        form.addRow("Alarm görsellerini sakla:", self.days_spin)
        form.addRow("Disk doluluk sınırı:", self.disk_spin)
        usage = "–" if guard.disk_percent is None else f"%{guard.disk_percent:.0f}"
        form.addRow("Şu anki doluluk:", QLabel(usage))
        layout.addLayout(form)

        info = QLabel(
            "Süresi geçen alarm görselleri kalıcı olarak silinir.\n"
            f"Disk sınırı aşılırsa en eski görseller silinir (son {PROTECTED_DAYS} gün korunur). Yer yine "
            "yetmezse veri toplama ve alarm sürerken saniyede bir kaydedilen görseller duraklatılır; "
            "alarm başlangıç görseli kaydedilmeye devam eder.\n"
            "Veri toplama kayıtları hiçbir zaman otomatik silinmez.")
        info.setWordWrap(True)
        info.setStyleSheet("color: #6b7280;")
        layout.addWidget(info)

        btns = QHBoxLayout()
        btns.addStretch()
        cancel = QPushButton("İptal")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Kaydet")
        save.clicked.connect(self.save)
        btns.addWidget(cancel)
        btns.addWidget(save)
        layout.addLayout(btns)

    def save(self):
        settings = {"retention_days": self.days_spin.value(), "max_disk_percent": self.disk_spin.value()}
        AppState.storage.settings = settings
        save_settings(settings)
        try:
            asyncio.get_running_loop().create_task(AppState.storage.check())  # apply now
        except RuntimeError:
            pass  # no event loop (tests): the periodic check applies it
        self.accept()
