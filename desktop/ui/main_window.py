import os
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QGridLayout, QLabel,
    QScrollArea, QPushButton, QHBoxLayout, QListWidget, QListWidgetItem, QFrame,
    QMessageBox
)
from PySide6.QtCore import Qt, QTimer, Slot, QDateTime, QUrl
from PySide6.QtGui import QColor, QDesktopServices

from desktop.core.app_state import AppState
from desktop.ui.camera_widget import CameraCard

from desktop.ui.forms.camera_form import CameraFormDialog
from desktop.ui.forms.plc_form import PLCManagerDialog
from backend.config import CAPTURES_DIR, set_save_error_handler
from backend.version import VERSION

def header_button_style(bg: str, hover: str, pressed: str) -> str:
    """Header button QSS; hover shades the background (the header is light,
    so the card buttons' white hover border would not show)."""
    return (
        f"QPushButton {{ padding: 8px 16px; background-color: {bg}; color: white;"
        f" border: 1px solid {bg}; border-radius: 4px; font-weight: bold; }}"
        f"QPushButton:hover {{ background-color: {hover}; border: 1px solid {hover}; }}"
        f"QPushButton:pressed {{ background-color: {pressed}; border: 1px solid {pressed}; }}"
    )


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"V-Detect Kontrol Paneli - v{VERSION}")
        self.resize(1280, 800)

        # Central Layout
        self.central_widget = QWidget()
        self.setCentralWidget(self.central_widget)
        self.main_h_layout = QHBoxLayout(self.central_widget)

        # Left container (Header + Grid)
        self.left_container = QWidget()
        self.left_layout = QVBoxLayout(self.left_container)
        self.main_h_layout.addWidget(self.left_container, stretch=3)

        # Main header
        self.header_layout = QHBoxLayout()
        self.header_label = QLabel("V-Detect")
        self.header_label.setStyleSheet("font-size: 24px; font-weight: bold; color: #000000;")
        self.header_layout.addWidget(self.header_label)

        # PLC Status Indicator
        self.plc_status_label = QLabel("PLC: Bekleniyor...")
        self.plc_status_label.setStyleSheet("background-color: #374151; padding: 4px 8px; border-radius: 4px; color: #9ca3af;")

        # Controls
        self.add_cam_btn = QPushButton("Kamera Ekle")
        self.plc_set_btn = QPushButton("PLC Ayarları")
        self.toggle_sidebar_btn = QPushButton("Rapor")

        # Header buttons: colour + a hover/pressed shade, like the card buttons
        button_style_cam = header_button_style("#3b82f6", "#2563eb", "#1d4ed8")
        button_style_plc = header_button_style("#777777", "#5f5f5f", "#4b4b4b")
        button_style_panel = header_button_style("#1F2937", "#374151", "#111827")
        self.add_cam_btn.setStyleSheet(button_style_cam)
        self.plc_set_btn.setStyleSheet(button_style_plc)
        self.toggle_sidebar_btn.setStyleSheet(button_style_panel)

        self.header_layout.addStretch()
        self.header_layout.addWidget(self.plc_status_label)
        self.header_layout.addWidget(self.plc_set_btn)
        self.header_layout.addWidget(self.add_cam_btn)
        self.header_layout.addWidget(self.toggle_sidebar_btn)

        self.storage_btn = QPushButton("Depolama")
        self.storage_btn.setStyleSheet(button_style_plc)
        self.storage_btn.setToolTip("Alarm görsellerinin saklama süresi ve disk doluluk sınırı")
        self.storage_btn.clicked.connect(self.open_storage_settings)
        self.header_layout.insertWidget(self.header_layout.indexOf(self.add_cam_btn), self.storage_btn)

        self.disk_label = QLabel("")
        self.disk_label.setStyleSheet("background-color: #7f1d1d; padding: 4px 8px; border-radius: 4px; color: #f87171; font-weight: bold;")
        self.disk_label.setToolTip("Disk sınırı aşıldı: veri toplama ve tekrarlanan alarm görselleri duraklatıldı.")
        self.disk_label.setVisible(False)
        self.header_layout.insertWidget(self.header_layout.indexOf(self.plc_status_label), self.disk_label)

        self.log_btn = QPushButton("Log")
        self.log_btn.setStyleSheet(button_style_panel)
        self.log_btn.setToolTip("Uygulama kayıtları (kamera bağlantısı, PLC, hatalar)")
        self.log_btn.clicked.connect(self.open_log_window)
        self.header_layout.addWidget(self.log_btn)
        self.log_window = None

        self.plc_set_btn.clicked.connect(self.open_plc_settings)
        self.add_cam_btn.clicked.connect(self.open_camera_form)
        self.toggle_sidebar_btn.clicked.connect(self.toggle_sidebar)

        self.left_layout.addLayout(self.header_layout)

        # Grid view with scroll area
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)

        self.grid_container = QWidget()
        self.grid_layout = QGridLayout(self.grid_container)
        self.scroll_area.setWidget(self.grid_container)

        self.left_layout.addWidget(self.scroll_area, stretch=1)

        # Right Sidebar (Recent Events)
        self.sidebar = QFrame()
        self.sidebar.setFixedWidth(280)
        self.sidebar.setStyleSheet("background-color: #1f2937; border-left: 1px solid #374151;")
        self.sidebar_layout = QVBoxLayout(self.sidebar)

        self.sidebar_header = QHBoxLayout()
        self.sidebar_title = QLabel("Son Tespitler")
        self.sidebar_title.setStyleSheet("font-weight: bold; font-size: 16px; color: #f3f4f6;")
        self.sidebar_header.addWidget(self.sidebar_title)

        self.clear_events_btn = QPushButton("Temizle")
        self.clear_events_btn.setFixedWidth(60)
        self.clear_events_btn.setStyleSheet("font-size: 10px; background-color: #374151; color: #9ca3af; border: 1px solid #4b5563; padding: 2px;")
        self.clear_events_btn.clicked.connect(self.clear_ui_events)
        self.sidebar_header.addWidget(self.clear_events_btn)

        self.open_folder_btn = QPushButton("Klasör")
        self.open_folder_btn.setFixedWidth(60)
        self.open_folder_btn.setStyleSheet("font-size: 10px; background-color: #374151; color: #9ca3af; border: 1px solid #4b5563; padding: 2px;")
        self.open_folder_btn.clicked.connect(self.open_captures_folder)
        self.sidebar_header.addWidget(self.open_folder_btn)

        self.sidebar_layout.addLayout(self.sidebar_header)

        self.event_list = QListWidget()
        self.event_list.setWordWrap(True)
        # Long rule messages wrap; never scroll sideways
        self.event_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.event_list.setStyleSheet("""
            QListWidget { background: transparent; border: none; color: #d1d5db; }
            QListWidget::item { border-bottom: 1px solid #374151; padding: 8px; }
        """)
        self.event_list.itemDoubleClicked.connect(self.on_event_double_clicked)
        self.sidebar_layout.addWidget(self.event_list)

        self.main_h_layout.addWidget(self.sidebar)

        # Periodic update timer
        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self.update_status)
        self.status_timer.start(2000) # Every 2s

        self.camera_cards = {}
        self.fullscreen_camera_id = None
        self.populate_cameras()
        self.refresh_events()

        # Connect alert / fault callbacks from backend to UI
        AppState.plc_mgr.set_alert_callback(self.on_alert_received)
        AppState.plc_mgr.set_fault_callback(self.on_fault_changed)
        set_save_error_handler(self.on_save_error)

    def on_save_error(self, message):
        # Deferred: callers are in the middle of applying the change
        QTimer.singleShot(0, lambda: QMessageBox.warning(
            self, "Ayarlar kaydedilemedi",
            "Değişiklik şu an geçerli, ancak diske yazılamadı; uygulama yeniden başlatılınca "
            f"kaybolur. Disk alanını ve klasör izinlerini kontrol edin.\n\n{message}"))

    @Slot(dict)
    def on_alert_received(self, event):
        # This is called from the PLCManager background thread
        cam_id = event.get("camera_id")
        detected = event.get("is_detected", False)

        def update_ui():
            # 1. Update list if detected
            if detected:
                self.add_event_item(event)

            # 2. Update card visual state
            card = self.camera_cards.get(cam_id)
            if card:
                card.set_alarm_visual(detected)

        QTimer.singleShot(0, update_ui)

    def on_fault_changed(self, cam_id, faulted, reason):
        def update_ui():
            self.add_event_item({
                "camera_id": cam_id, "timestamp": QDateTime.currentSecsSinceEpoch(),
                "label": reason if faulted else None,
                "kind": "fault" if faulted else "fault_cleared",
            })
            card = self.camera_cards.get(cam_id)
            if card:
                card.set_fault_visual(reason if faulted else None)

        QTimer.singleShot(0, update_ui)

    def add_event_item(self, event):
        item = self._event_item(event["camera_id"], event["timestamp"],
                                event.get("label"), event.get("kind"),
                                event.get("snapshot_ts"))
        self.event_list.insertItem(0, item)
        if self.event_list.count() > 50:
            self.event_list.takeItem(self.event_list.count() - 1)

    def open_storage_settings(self):
        from desktop.ui.forms.storage_form import StorageFormDialog
        StorageFormDialog(self).exec()

    def update_status(self):
        storage = AppState.storage
        if storage.disk_full:
            self.disk_label.setText(f"Disk dolu: %{storage.disk_percent:.0f}")
        self.disk_label.setVisible(storage.disk_full)

        # Update PLC Status
        statuses = AppState.plc_mgr.get_statuses()
        if not statuses:
            self.plc_status_label.setText("PLC")
            self.plc_status_label.setStyleSheet("background-color: #374151; padding: 4px 8px; border-radius: 4px; color: #9ca3af;")
        else:
            online = sum(statuses.values())
            if 0 < online < len(statuses):
                # Don't hide an unreachable PLC behind a connected one
                self.plc_status_label.setText(f"PLC: {online}/{len(statuses)} online")
                self.plc_status_label.setStyleSheet("background-color: #78350f; padding: 4px 8px; border-radius: 4px; color: #fbbf24; font-weight: bold;")
            elif online:
                self.plc_status_label.setText("PLC: online")
                self.plc_status_label.setStyleSheet("background-color: #065f46; padding: 4px 8px; border-radius: 4px; color: #34d399; font-weight: bold;")
            else:
                self.plc_status_label.setText("PLC: offline")
                self.plc_status_label.setStyleSheet("background-color: #7f1d1d; padding: 4px 8px; border-radius: 4px; color: #f87171; font-weight: bold;")

    def clear_ui_events(self):
        self.event_list.clear()

    def open_captures_folder(self):
        if os.path.exists(CAPTURES_DIR):
            QDesktopServices.openUrl(QUrl.fromLocalFile(CAPTURES_DIR))
        else:
            QMessageBox.information(self, "Bilgi", "Henüz kaydedilmiş bir görsel bulunamadı.")

    def open_log_window(self):
        from desktop.ui.log_window import LogWindow
        if self.log_window is None:
            self.log_window = LogWindow(self)
        self.log_window.show()
        self.log_window.raise_()
        self.log_window.activateWindow()

    def toggle_sidebar(self):
        self.sidebar.setVisible(not self.sidebar.isVisible())

    def on_event_double_clicked(self, item):
        data = item.data(Qt.UserRole)
        if not data or not isinstance(data, dict):
            return

        if str(data.get("kind") or "").startswith("fault"):
            return  # fault entries have no snapshot
        ts = data.get("ts")
        snap_ts = data.get("snap_ts")
        cam_id = data.get("cam_id")
        from backend.snapshots import find_snapshot, snapshot_path

        cam_cfg = AppState.cameras.get(cam_id)
        folders = [AppState.process_mgr.get_capture_dir(cam_id, cam_cfg)]
        folders.append(os.path.join(CAPTURES_DIR, cam_id))  # legacy: folder named by id
        if snap_ts is not None:
            # The exact frame the event's counts come from
            candidates = (snapshot_path(f, snap_ts) for f in folders)
            filepath = next((p for p in candidates if os.path.exists(p)), None)
        else:
            # Older event: nearest snapshot in time
            filepath = next((p for p in (find_snapshot(f, ts) for f in folders) if p), None)

        if filepath:
            QDesktopServices.openUrl(QUrl.fromLocalFile(filepath))
        else:
            ts_str = QDateTime.fromSecsSinceEpoch(int(ts)).toString("dd.MM.yyyy HH:mm:ss")
            QMessageBox.warning(self, "Hata", f"{ts_str} anına ait görsel bulunamadı.")

    def _event_item(self, camera_id, timestamp, label, kind, snapshot_ts=None):
        cam_name = AppState.cameras.get(camera_id, {}).get("name", camera_id)
        ts = QDateTime.fromSecsSinceEpoch(int(timestamp)).toString("HH:mm:ss")
        if kind == "rule":
            # e.g. "Gövde: Vida < 4 (görülen 2)"
            text = f"[{ts}] {cam_name}\n{label or ''}"
        elif kind == "fault":
            text = f"[{ts}] {cam_name}\n⚠ Kamera arızası: {label or ''}"
        elif kind == "fault_cleared":
            text = f"[{ts}] {cam_name}\nArıza giderildi"
        else:
            text = f"[{ts}] {cam_name}\n{label or 'Nesne'} Tespit Edildi"
        item = QListWidgetItem(text)
        item.setData(Qt.UserRole, {"ts": timestamp, "cam_id": camera_id, "kind": kind,
                                   "snap_ts": snapshot_ts})
        colors = {"fault": "#f59e0b", "fault_cleared": "#34d399"}
        item.setForeground(QColor(colors.get(kind, "#f87171")))
        return item

    def refresh_events(self):
        """Initial load of recent alarms from SQLite."""
        self.event_list.clear()
        for e in AppState.event_store.query(limit=50, only_detected=True):
            self.event_list.addItem(
                self._event_item(e["camera_id"], e["timestamp"], e.get("label"),
                                 e.get("kind"), e.get("snapshot_ts"))
            )

    def populate_cameras(self):
        """Loads cameras from AppState and adds to grid."""
        # The enlarged camera was deleted: back to the grid instead of an
        # empty screen with no card to double-click.
        if self.fullscreen_camera_id not in AppState.cameras:
            self.fullscreen_camera_id = None
        idx = 0
        for cam_id, cam_data in AppState.cameras.items():
            # If in full-screen mode, only show the selected camera
            if self.fullscreen_camera_id and cam_id != self.fullscreen_camera_id:
                continue

            row = idx // 2
            col = idx % 2

            # Pass None for queue; CameraCard.update_ui_state will fetch it from process_mgr
            card = CameraCard(cam_id, None, cam_data)
            card.camera_edited.connect(self.refresh_cameras)
            card.camera_deleted.connect(self.refresh_cameras)
            card.double_clicked.connect(self.on_camera_double_clicked)
            self.grid_layout.addWidget(card, row, col)
            self.camera_cards[cam_id] = card
            # Keep alarm colour / fault badge when the grid is rebuilt
            # (full-screen toggle, edits)
            card.set_alarm_visual(AppState.plc_mgr.get_alarm(cam_id))
            card.set_fault_visual(AppState.plc_mgr.get_fault(cam_id))
            idx += 1

        # Sync PLC queues once all cards are potentially started
        AppState.plc_mgr.set_event_queues(AppState.process_mgr.event_queues)

    def open_camera_form(self):
        dialog = CameraFormDialog(self)
        if dialog.exec():
            # Refresh grid list
            self.refresh_cameras()

    def open_plc_settings(self):
        dialog = PLCManagerDialog(self)
        dialog.exec()

    @Slot(str)
    def on_camera_double_clicked(self, camera_id):
        if self.fullscreen_camera_id == camera_id:
            # Already in full-screen for this camera, go back to grid
            self.fullscreen_camera_id = None
        else:
            # Go full-screen for this camera
            self.fullscreen_camera_id = camera_id

        self.refresh_cameras()

    def refresh_cameras(self):
        for card in self.camera_cards.values():
            card.stop_worker()
            card.setParent(None)
            card.deleteLater()

        self.camera_cards.clear()

        # Clear layout fully
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

        self.populate_cameras()

    def closeEvent(self, event):
        """Shut down camera workers cleanly."""
        for card in self.camera_cards.values():
            card.stop_worker()
        super().closeEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            if self.isFullScreen():
                self.showNormal()
            elif QMessageBox.question(
                self, "Uygulamayı kapat",
                "V-Detect kapatılsın mı?\n\nTespit, alarmlar ve PLC haberleşmesi duracak.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) == QMessageBox.Yes:
                self.close()
        elif event.key() == Qt.Key_F11:
            if self.isFullScreen():
                self.showNormal()
            else:
                self.showFullScreen()
        super().keyPressEvent(event)
