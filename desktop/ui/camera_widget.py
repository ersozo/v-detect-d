import time
from queue import Empty
import cv2
import numpy as np

from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QMessageBox, QSizePolicy
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtGui import QImage, QPainter, QPaintEvent
from PySide6.QtCore import Qt, Signal, Slot, QThread

from desktop.core.app_state import AppState


def button_style(bg: str | None = None, fg: str = "white") -> str:
    """Card button look, drawn by Qt instead of the platform style.

    A stylesheet that only sets a background leaves the frame to the native
    style, which on macOS draws coloured buttons inconsistently (square vs.
    rounded) and forces a ~80 px minimum width.  Every card button gets the
    same explicit frame; *bg* None = neutral button.
    """
    if bg is None:
        base = "background-color: #f9fafb; color: #111827; border: 1px solid #d1d5db;"
        hover = "background-color: #e5e7eb;"
    else:
        base = f"background-color: {bg}; color: {fg}; font-weight: bold; border: 1px solid {bg};"
        hover = "border: 1px solid white;"
    return (
        f"QPushButton {{ {base} border-radius: 4px; padding: 3px 10px; }}"
        f"QPushButton:hover {{ {hover} }}"
        "QPushButton:disabled { background-color: #4b5563; color: #9ca3af; border: 1px solid #4b5563; }"
    )


class ElidedLabel(QLabel):
    """QLabel that shrinks with '…' instead of forcing the layout wider."""

    def __init__(self, text=""):
        super().__init__()
        self._full = ""
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(40)
        self.setText(text)

    def setText(self, text):
        self._full = text or ""
        self.setToolTip(self._full)
        self._update_elided()

    def text(self):
        return self._full

    def _update_elided(self):
        shown = self.fontMetrics().elidedText(self._full, Qt.ElideRight, max(0, self.width()))
        super().setText(shown)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_elided()

    def changeEvent(self, event):  # font size changes via stylesheet
        super().changeEvent(event)
        if event.type() in (event.Type.FontChange, event.Type.StyleChange):
            self._update_elided()


class CameraWorker(QThread):
    new_frame = Signal(object, str) # Emits (QImage, camera_id)
    _stuck: list = []  # threads that did not end in time; kept alive on purpose

    def __init__(self, camera_id, queue_getter):
        """*queue_getter()* returns the camera's current frame queue (or None).

        The queue is looked up again whenever it changes or fails, so the
        feed recovers automatically when the camera process is restarted
        (health check, settings change) and gets new queues.
        """
        super().__init__()
        self.camera_id = camera_id
        self.queue_getter = queue_getter
        self.running = True
        # At most one frame is on its way to the UI thread.  Queued signals
        # are unbounded: a busy UI would otherwise pile up decoded frames
        # (~6 MB each at 1080p) until memory runs out.
        self._frame_pending = False
        self.new_frame.connect(self._frame_delivered, Qt.QueuedConnection)

    @Slot(object, str)
    def _frame_delivered(self, _image, _camera_id):
        self._frame_pending = False  # runs in the UI thread

    def run(self):
        q = None
        while self.running:
            current = self.queue_getter()
            if current is not q:
                q = current
            if q is None:
                time.sleep(0.2)
                continue
            try:
                frame_bytes = q.get(timeout=0.2)
                if self._frame_pending:
                    continue  # UI is behind: skip this frame, show a newer one
                # Decode jpeg
                np_arr = np.frombuffer(frame_bytes, np.uint8)
                img = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
                if img is not None:
                    # Convert to QImage
                    h, w, ch = img.shape
                    bytes_per_line = ch * w

                    cv2.cvtColor(img, cv2.COLOR_BGR2RGB, img)
                    qimg = QImage(img.data, w, h, bytes_per_line, QImage.Format_RGB888)

                    self._frame_pending = True
                    self.new_frame.emit(qimg.copy(), self.camera_id)
            except Empty:
                continue
            except (OSError, ValueError, EOFError):
                # Queue closed (camera stopped/restarting): look it up again
                q = None
                time.sleep(0.2)
            except Exception:
                time.sleep(0.5)

    def stop(self):
        self.running = False
        # A camera process killed in the middle of a frame can leave q.get()
        # waiting forever; don't let that freeze the UI.
        if not self.wait(3000):
            CameraWorker._stuck.append(self)

class OpenGLVideoWidget(QOpenGLWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = None

    @Slot(object, str)
    def update_frame(self, image, cam_id):
        self.image = image
        self.update()

    def paintEvent(self, event: QPaintEvent):
        painter = QPainter(self)
        if self.image:
            # Stretch image to fill the entire widget area (removes black bars)
            painter.drawImage(self.rect(), self.image)
        else:
            painter.fillRect(self.rect(), Qt.black)

    def mouseDoubleClickEvent(self, event):
        # Propagate to parent CameraCard
        if isinstance(self.parent(), QWidget):
            self.parent().mouseDoubleClickEvent(event)


class CameraCard(QWidget):
    """A card that displays the OpenGL feed and some metadata/controls."""
    camera_edited = Signal()
    camera_deleted = Signal()
    double_clicked = Signal(str) # Emits camera_id

    def __init__(self, camera_id, mp_queue, config_data):
        super().__init__()
        self.camera_id = camera_id
        self.mp_queue = mp_queue
        self.config_data = config_data


        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(5, 5, 5, 5)

        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("CameraCard { background-color: #111827; border: 1px solid #374151; border-radius: 6px; }")


        # Header section
        self.header_layout = QHBoxLayout()
        self.name_label = ElidedLabel(self.config_data.get("name", f"Kamera {camera_id}"))
        self.name_label.setStyleSheet("font-weight: bold; font-size: 16px;")

        self.edit_btn = QPushButton("Düzenle")
        self.edit_btn.clicked.connect(self.open_edit)
        self.edit_btn.setStyleSheet(button_style())

        self.delete_btn = QPushButton("Sil")
        self.delete_btn.clicked.connect(self.delete_camera)
        self.delete_btn.setStyleSheet(button_style())

        self.toggle_btn = QPushButton()
        self.toggle_btn.setMinimumWidth(64)
        self.toggle_btn.clicked.connect(self.toggle_camera)

        self.record_btn = QPushButton("Veri Topla")
        self.record_btn.setToolTip("Model eğitimi için kare/video toplamayı başlatır (mod: ⚙)")
        self.record_btn.clicked.connect(self.toggle_record)

        self.record_settings_btn = QPushButton("⚙") # Gear icon for settings
        self.record_settings_btn.setFixedWidth(30)
        self.record_settings_btn.setStyleSheet(button_style().replace("padding: 3px 10px", "padding: 3px 0"))
        self.record_settings_btn.clicked.connect(self.open_record_settings)
        self.record_settings_btn.setToolTip("Veri Toplama Ayarları")

        self.fault_label = QLabel("")
        self.fault_label.setStyleSheet(
            "background-color: #b45309; color: white; font-weight: bold; padding: 2px 6px; border-radius: 4px;"
        )
        self.fault_label.setVisible(False)

        # The name takes the free space and is elided when the card is narrow
        self.header_layout.addWidget(self.name_label, 1)
        self.header_layout.addWidget(self.fault_label)
        self.header_layout.addWidget(self.toggle_btn)
        self.header_layout.addWidget(self.record_settings_btn)
        self.header_layout.addWidget(self.record_btn)
        self.header_layout.addWidget(self.edit_btn)
        self.header_layout.addWidget(self.delete_btn)
        self.main_layout.addLayout(self.header_layout)

        # Video Render
        self.video_widget = OpenGLVideoWidget()
        self.video_widget.setMinimumSize(320, 240)
        self.main_layout.addWidget(self.video_widget, stretch=1)

        # Start/Stop the queue worker based on state
        self.worker = None
        self.update_ui_state()


    def open_edit(self):
        from desktop.ui.forms.camera_form import CameraFormDialog
        dialog = CameraFormDialog(self.window(), camera_id=self.camera_id)
        if dialog.exec():
            self.camera_edited.emit()

    def update_ui_state(self):
        cam_data = AppState.cameras.get(self.camera_id, {})
        is_enabled = cam_data.get("enabled", True)

        if is_enabled:
            self.toggle_btn.setText("Durdur")
            self.toggle_btn.setStyleSheet(button_style("#ef4444"))  # red: stops the camera
            self.name_label.setStyleSheet("font-weight: bold; font-size: 16px; color: #10b981;") # Greenish
            self.record_btn.setEnabled(True)
            self.record_settings_btn.setEnabled(True)

            # Start worker if not running
            if not self.worker:
                frame_queues = AppState.process_mgr.frame_queues
                cam_id = self.camera_id
                self.worker = CameraWorker(cam_id, lambda: frame_queues.get(cam_id))
                self.worker.new_frame.connect(self.video_widget.update_frame)
                self.worker.start()
        else:
            self.toggle_btn.setText("Başlat")
            self.toggle_btn.setStyleSheet(button_style("#10b981"))
            self.name_label.setStyleSheet("font-weight: bold; font-size: 16px; color: #6b7280;") # Gray
            self.record_btn.setEnabled(False)
            self.record_settings_btn.setEnabled(False)

            # Stop worker if running
            if self.worker:
                self.worker.stop()
                self.worker = None

            # Clear frame
            self.video_widget.update_frame(None, self.camera_id)

        # Update record button state
        dc = cam_data.get("data_collection") or {}
        if dc.get("enabled"):
            self.record_btn.setText("Toplamayı Bitir")
            self.record_btn.setStyleSheet(button_style("#ce8106"))  # amber: collection running
        else:
            self.record_btn.setText("Veri Topla")
            self.record_btn.setStyleSheet(button_style())

    def set_alarm_visual(self, active: bool):
        """Changes the card background to signal a detection/alarm."""
        cam_data = AppState.cameras.get(self.camera_id, {})
        if active:
            color = cam_data.get("alarm_color", "#10B981")
            self.setStyleSheet(f"CameraCard {{ background-color: {color}; border: 2px solid {color}; border-radius: 6px; }}")
            self.name_label.setText("")
        else:
            # Revert to default
            self.setStyleSheet("CameraCard { background-color: #111827; border: 1px solid #374151; border-radius: 6px; }")
            name = cam_data.get("name", f"Kamera {self.camera_id}")
            self.name_label.setText(name)

    def set_fault_visual(self, reason: str | None):
        """Show/hide the camera fault badge (reason=None clears it)."""
        if reason:
            # Short badge so the card header never overflows; the reason is
            # in the tooltip, the event list and the Log window.
            self.fault_label.setText("⚠ Arıza")
            self.fault_label.setToolTip(f"Kamera arızası: {reason}")
        self.fault_label.setVisible(bool(reason))

    def toggle_camera(self):
        cam_data = AppState.cameras.get(self.camera_id, {})
        new_state = not cam_data.get("enabled", True)

        # Update AppState
        cam_data["enabled"] = new_state
        AppState.cameras[self.camera_id] = cam_data

        # Perspective: Start or Stop process
        if new_state:
            AppState.process_mgr.start_camera(cam_data)
        else:
            AppState.process_mgr.stop_camera(self.camera_id)

        # Sync PLC
        AppState.plc_mgr.set_event_queues(AppState.process_mgr.event_queues)

        # Save config
        from backend.config import save_cameras
        save_cameras(AppState.cameras)

        self.update_ui_state()

    def toggle_record(self):
        cam_data = AppState.cameras.get(self.camera_id, {})
        dc = cam_data.get("data_collection") or {
            "enabled": False,
            "mode": "frames",
            "interval": 5
        }
        if isinstance(dc, object) and hasattr(dc, 'dict'): dc = dc.dict()

        new_state = not dc.get("enabled", False)
        dc["enabled"] = new_state
        cam_data["data_collection"] = dc

        # Save config
        from backend.config import save_cameras
        save_cameras(AppState.cameras)

        # Send command to process
        AppState.process_mgr.send_command(self.camera_id, {
            "cmd": "update_data_collection",
            "config": dc
        })

        self.update_ui_state()

    def open_record_settings(self):
        from desktop.ui.forms.data_collection_form import DataCollectionFormDialog
        dialog = DataCollectionFormDialog(self.window(), camera_id=self.camera_id)
        if dialog.exec():
            self.update_ui_state()

    def delete_camera(self):
        reply = QMessageBox.question(
            self, "Uyarı",
            f"Kamerayı silmek istediğinizden emin misiniz '{self.config_data.get('name')}'?",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            # Shutdown process and cleanup
            AppState.process_mgr.stop_camera(self.camera_id)
            if self.camera_id in AppState.cameras:
                del AppState.cameras[self.camera_id]

                from backend.config import save_cameras
                save_cameras(AppState.cameras)
                AppState.plc_mgr.set_cameras(AppState.cameras)

                self.camera_deleted.emit()

    def stop_worker(self):
        if self.worker:
            self.worker.stop()

    def mouseDoubleClickEvent(self, event):
        self.double_clicked.emit(self.camera_id)
