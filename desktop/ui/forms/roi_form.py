import math
import numpy as np
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QWidget, QListWidget, QListWidgetItem,
    QMessageBox, QSplitter, QButtonGroup, QGridLayout
)
from PySide6.QtCore import Qt, Signal, QPointF
from PySide6.QtGui import QPainter, QColor, QPen, QImage, QPolygonF, QPixmap, QIcon

from desktop.core.app_state import AppState
from backend.config import new_id, normalize_zones
from backend.zone_colors import ZONE_PALETTE, zone_color, next_free_color


def _color_icon(hex_color: str, size: int = 14) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(QColor(hex_color))
    return QIcon(pm)

class RoiCanvasWidget(QWidget):
    point_added = Signal(QPointF)
    drawing_completed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = None
        self.zones = []
        self.active_points = []
        self.is_closed = False
        self.hover_point = None
        self.placeholder = "Görüntü bekleniyor..."

        self.setMouseTracking(True)

    def set_image(self, img_bytes):
        if img_bytes:
            # Decode JPEG from raw bytes
            import cv2
            np_arr = np.frombuffer(img_bytes, np.uint8)
            img = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
            if img is not None:
                cv2.cvtColor(img, cv2.COLOR_BGR2RGB, img)
                h, w, ch = img.shape
                bytes_per_line = ch * w
                self.image = QImage(img.data, w, h, bytes_per_line, QImage.Format_RGB888).copy()
                self.setMinimumSize(400, 300)
                self.update()

    def set_zones(self, zones):
        self.zones = zones
        self.update()

    def reset_drawing(self):
        self.active_points = []
        self.is_closed = False
        self.hover_point = None
        self.update()

    def undo_last_point(self):
        if self.active_points and not self.is_closed:
            self.active_points.pop()
            self.update()

    def get_image_coords(self, pos: QPointF):
        if not self.image:
            return None

        # Calculate bounding rect of scaled image
        scaled_img = self.image.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        x_offset = (self.width() - scaled_img.width()) / 2
        y_offset = (self.height() - scaled_img.height()) / 2

        # Filter clicks outside the image bounds
        if pos.x() < x_offset or pos.x() > x_offset + scaled_img.width():
            return None
        if pos.y() < y_offset or pos.y() > y_offset + scaled_img.height():
            return None

        # Scale clicked coordinates back to native image dimensions
        scale_x = self.image.width() / scaled_img.width()
        scale_y = self.image.height() / scaled_img.height()

        nx = (pos.x() - x_offset) * scale_x
        ny = (pos.y() - y_offset) * scale_y

        return QPointF(nx, ny)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            pt = self.get_image_coords(event.position())
            if not pt or self.is_closed:
                return

            if len(self.active_points) >= 3:
                # Check distance to first point to close shape
                fpt = self.active_points[0]
                dist = math.hypot(pt.x() - fpt.x(), pt.y() - fpt.y())
                # Allow 15px radius natively scaled approx
                if dist < (self.image.width() * 0.05):
                    self.is_closed = True
                    self.drawing_completed.emit()
                    self.update()
                    return

            self.active_points.append(pt)
            self.point_added.emit(pt)
            self.update()

    def mouseDoubleClickEvent(self, event):
        if len(self.active_points) >= 3 and not self.is_closed:
            self.is_closed = True
            self.drawing_completed.emit()
            self.update()

    def mouseMoveEvent(self, event):
        if self.is_closed or not self.active_points:
            self.hover_point = None
            return

        pt = self.get_image_coords(event.position())
        self.hover_point = pt
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), Qt.black)

        if not self.image:
            painter.setPen(Qt.white)
            painter.drawText(self.rect(), Qt.AlignCenter, self.placeholder)
            return

        scaled_img = self.image.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        x_offset = (self.width() - scaled_img.width()) / 2
        y_offset = (self.height() - scaled_img.height()) / 2

        painter.drawImage(x_offset, y_offset, scaled_img)

        # Draw coordinate scale logic
        scale_x = scaled_img.width() / self.image.width()
        scale_y = scaled_img.height() / self.image.height()

        def to_view(p):
            return QPointF(x_offset + p.x() * scale_x, y_offset + p.y() * scale_y)

        # Draw Saved Zones
        for zone in self.zones:
            pts = zone.get("points", [])
            if len(pts) < 3:
                continue

            poly = QPolygonF([to_view(QPointF(p["x"], p["y"])) for p in pts])
            color = QColor(zone_color(zone))

            fill_color = QColor(color)
            fill_color.setAlphaF(0.25)

            painter.setPen(QPen(color, 3))
            painter.setBrush(fill_color)
            painter.drawPolygon(poly)

            # Draw Label
            painter.setPen(Qt.white)
            fp = to_view(QPointF(pts[0]["x"], pts[0]["y"]))
            painter.drawText(fp, zone.get("name", "Zone"))

        # Draw Active Zone
        if self.active_points:
            active_color = QColor("#3b82f6")
            painter.setPen(QPen(active_color, 2))

            view_pts = [to_view(p) for p in self.active_points]

            if self.is_closed:
                fill_color = QColor(active_color)
                fill_color.setAlphaF(0.25)
                poly = QPolygonF(view_pts)
                painter.setBrush(fill_color)
                painter.drawPolygon(poly)
            else:
                for i in range(len(view_pts) - 1):
                    painter.drawLine(view_pts[i], view_pts[i+1])

                if self.hover_point:
                    pen = QPen(active_color, 2, Qt.DashLine)
                    painter.setPen(pen)
                    painter.drawLine(view_pts[-1], to_view(self.hover_point))

            # Draw circles for vertices
            for idx, p in enumerate(view_pts):
                if idx == 0 and len(view_pts) >= 3 and not self.is_closed:
                    painter.setBrush(QColor("#fbbf24"))
                    painter.setPen(QColor("#f59e0b"))
                else:
                    painter.setBrush(active_color)
                    painter.setPen(QColor("#2563eb"))
                painter.drawEllipse(p, 6, 6)


class RoiEditorDialog(QDialog):
    def __init__(self, parent=None, camera_id=None):
        super().__init__(parent)
        self.setWindowTitle(f"Bölge Editörü - {camera_id}")
        self.resize(1024, 768)
        self.camera_id = camera_id

        self.zones = []
        cam_data = AppState.cameras.get(self.camera_id, {})
        if cam_data.get("zones"):
            self.zones = [dict(z) for z in cam_data["zones"]]
            normalize_zones(self.zones)
        elif cam_data.get("roi"):
            self.zones = [{
                "id": new_id("z"),
                "name": "Main Zone",
                "points": cam_data["roi"],
                "color": next_free_color([]),
            }]

        self.setup_ui()
        self.fetch_preview()
        self.update_zone_list()

    def setup_ui(self):
        main_layout = QVBoxLayout(self)

        splitter = QSplitter(Qt.Horizontal)

        # Left side Canvas
        canvas_container = QWidget()
        canvas_layout = QVBoxLayout(canvas_container)

        self.canvas = RoiCanvasWidget()
        self.canvas.set_zones(self.zones)
        canvas_layout.addWidget(self.canvas)

        tools_layout = QHBoxLayout()
        undo_btn = QPushButton("Geri Al")
        undo_btn.clicked.connect(self.canvas.undo_last_point)
        clear_btn = QPushButton("Çizimi Temizle")
        clear_btn.clicked.connect(self.canvas.reset_drawing)
        tools_layout.addWidget(undo_btn)
        tools_layout.addWidget(clear_btn)
        canvas_layout.addLayout(tools_layout)

        splitter.addWidget(canvas_container)

        # Right side Details/Zones List
        sidebar = QWidget()
        sidebar_layout = QVBoxLayout(sidebar)

        sidebar_layout.addWidget(QLabel("Yeni Bölge:"))
        self.z_name_in = QLineEdit()
        self.z_name_in.setPlaceholderText("örn. Güvenlik Bölgesi")

        # Colour palette (visual only: editor, video overlay, snapshots)
        palette = QWidget()
        palette_layout = QGridLayout(palette)
        palette_layout.setContentsMargins(0, 0, 0, 0)
        palette_layout.setSpacing(6)
        self.color_group = QButtonGroup(self)
        self.color_group.setExclusive(True)
        per_row = 4
        for i, (hex_color, label) in enumerate(ZONE_PALETTE):
            btn = QPushButton()
            btn.setCheckable(True)
            btn.setFixedSize(32, 26)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setProperty("zone_color", hex_color)
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {hex_color}; border: 2px solid #374151;"
                f" border-radius: 4px; }}"
                f"QPushButton:checked {{ border: 3px solid #2563EB; }}"
            )
            self.color_group.addButton(btn, i)
            btn.setToolTip(f"{label} — listede bir bölge seçiliyse onun rengini değiştirir")
            palette_layout.addWidget(btn, i // per_row, i % per_row)
        self._select_color(next_free_color(self.zones))

        add_btn = QPushButton("Listeye Ekle")
        add_btn.clicked.connect(self.add_current_zone)

        sidebar_layout.addWidget(self.z_name_in)
        sidebar_layout.addWidget(QLabel("Bölge Rengi:"))
        sidebar_layout.addWidget(palette)
        sidebar_layout.addWidget(add_btn)

        sidebar_layout.addWidget(QLabel("Mevcut Bölgeler:"))
        self.zone_list = QListWidget()
        self.zone_list.itemSelectionChanged.connect(self._on_zone_selected)
        sidebar_layout.addWidget(self.zone_list)
        # Clicking a colour recolours the selected zone; starting a new
        # drawing deselects, so the palette then applies to the new zone.
        self.color_group.idClicked.connect(self._on_color_clicked)
        self.canvas.point_added.connect(lambda _p: self.zone_list.clearSelection())

        remove_btn = QPushButton("Seçili Bölgeyi Sil")
        remove_btn.clicked.connect(self.remove_zone)
        sidebar_layout.addWidget(remove_btn)

        splitter.addWidget(sidebar)
        splitter.setSizes([700, 300])
        main_layout.addWidget(splitter)

        # Dialog buttons
        btns = QHBoxLayout()
        btns.addStretch()
        cancel_btn = QPushButton("İptal")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Kaydet")
        save_btn.clicked.connect(self.save_zones)
        btns.addWidget(cancel_btn)
        btns.addWidget(save_btn)

        main_layout.addLayout(btns)

    def _selected_zone_index(self):
        sel = self.zone_list.selectedItems()
        return sel[0].data(Qt.UserRole) if sel else None

    def _on_zone_selected(self):
        idx = self._selected_zone_index()
        if idx is None:
            self._select_color(next_free_color(self.zones))
        else:
            self._select_color(zone_color(self.zones[idx]))

    def _on_color_clicked(self, _btn_id):
        idx = self._selected_zone_index()
        if idx is None:
            return
        self.zones[idx]["color"] = self.selected_color()
        self.update_zone_list()
        self.zone_list.setCurrentRow(idx)

    def update_zone_list(self):
        self.zone_list.blockSignals(True)
        self.zone_list.clear()
        for idx, z in enumerate(self.zones):
            item = QListWidgetItem(_color_icon(zone_color(z)), f"{z['name']} - {len(z['points'])} pts")
            item.setData(Qt.UserRole, idx)
            self.zone_list.addItem(item)
        self.zone_list.blockSignals(False)
        self.canvas.set_zones(self.zones)

    def add_current_zone(self):
        if not self.canvas.is_closed or len(self.canvas.active_points) < 3:
            QMessageBox.warning(self, "Hata", "Lütfen önce geçerli bir bölge (poligon) çizimini tamamlayın.")
            return

        points = [{"x": p.x(), "y": p.y()} for p in self.canvas.active_points]
        name = self.z_name_in.text() or f"Bolge {len(self.zones)+1}"

        self.zones.append({
            "id": new_id("z"),
            "name": name,
            "points": points,
            "color": self.selected_color(),
        })

        self.canvas.reset_drawing()
        self.z_name_in.clear()
        self.update_zone_list()
        self._select_color(next_free_color(self.zones))

    def selected_color(self) -> str:
        btn = self.color_group.checkedButton()
        return btn.property("zone_color") if btn else next_free_color(self.zones)

    def _select_color(self, hex_color: str) -> None:
        for btn in self.color_group.buttons():
            if btn.property("zone_color") == hex_color:
                btn.setChecked(True)
                return

    def remove_zone(self):
        sel = self.zone_list.selectedItems()
        if not sel:
            return
        idx = sel[0].data(Qt.UserRole)
        zone_id = self.zones[idx].get("id")
        cam = AppState.cameras.get(self.camera_id, {})
        rules = (cam.get("alarm_rules") or {}).get("rules", [])
        gate = (cam.get("alarm_rules") or {}).get("gate") or {}
        used = sum(1 for r in rules if r.get("zone_id") == zone_id) + (gate.get("zone_id") == zone_id)
        if used:
            reply = QMessageBox.question(
                self, "Uyarı",
                f"Bu bölge {used} alarm kuralında kullanılıyor. Silinirse bu kurallar "
                "değerlendirilmez (alarm üretmez). Yine de silinsin mi?",
                QMessageBox.Yes | QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
        del self.zones[idx]
        self.update_zone_list()
        self._on_zone_selected()  # nothing selected now: back to next free colour

    def fetch_preview(self):
        import asyncio

        async def do_fetch():
            # Raw frame: zones are drawn by the canvas itself, so deleting a zone
            # removes it from the preview immediately (not burned into the image).
            buf = await AppState.process_mgr.request_frame(self.camera_id, draw=False, timeout=5.0)
            try:
                if buf:
                    self.canvas.set_image(buf)
                else:
                    self.canvas.placeholder = "Görüntü alınamadı.\nKamera durdurulmuş ya da bağlantı kopmuş olabilir."
                    self.canvas.update()
            except RuntimeError:
                pass  # dialog was closed before the frame arrived

        asyncio.create_task(do_fetch())

    def save_zones(self):
        cam = AppState.cameras.get(self.camera_id)
        if not cam:
            return

        cam["zones"] = self.zones
        cam["roi"] = None

        from backend.config import save_cameras
        save_cameras(AppState.cameras)

        AppState.process_mgr.send_command(self.camera_id, {"cmd": "set_zones", "zones": self.zones})
        self.accept()
