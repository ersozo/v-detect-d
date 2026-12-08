import math
import numpy as np
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QWidget, QListWidget, QListWidgetItem,
    QMessageBox, QSplitter
)
from PySide6.QtCore import Qt, Signal, QPointF
from PySide6.QtGui import QPainter, QColor, QPen, QImage, QPolygonF, QPixmap, QIcon

from desktop.core.app_state import AppState
from backend.alarm_rules import prune_zone_rules
from backend.config import new_id, normalize_zones
from backend.zone_colors import zone_color, next_free_color
from desktop.ui.color_button import ColorButton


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
        self.ghost_index = None  # zone being redrawn: old shape drawn dashed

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
        for zi, zone in enumerate(self.zones):
            pts = zone.get("points", [])
            if len(pts) < 3:
                continue

            poly = QPolygonF([to_view(QPointF(p["x"], p["y"])) for p in pts])
            color = QColor(zone_color(zone))
            if zi == self.ghost_index:
                painter.setPen(QPen(color, 2, Qt.DashLine))
                painter.setBrush(Qt.NoBrush)
                painter.drawPolygon(poly)
                painter.setPen(Qt.white)
                fp = to_view(QPointF(pts[0]["x"], pts[0]["y"]))
                painter.drawText(fp, f"{zone.get('name', 'Zone')} (eski şekil)")
                continue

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
        self.removed_zone_ids: set[str] = set()  # rules using them go on save
        self.redraw_index = None  # zone whose points the next closed drawing replaces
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
        clear_btn.clicked.connect(self.clear_drawing)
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

        # Visual only (editor, video overlay, snapshots). Same picker as the
        # camera's alarm colour.  New zones default to an unused colour.
        self.color_btn = ColorButton(next_free_color(self.zones), "Bölge Rengi Seç")
        self.color_btn.setToolTip("Listede bir bölge seçiliyse onun rengini değiştirir")
        color_row = QHBoxLayout()
        color_row.addWidget(QLabel("Bölge Rengi:"))
        color_row.addWidget(self.color_btn)
        color_row.addStretch()

        add_btn = QPushButton("Listeye Ekle")
        add_btn.clicked.connect(self.add_current_zone)

        sidebar_layout.addWidget(self.z_name_in)
        sidebar_layout.addLayout(color_row)
        sidebar_layout.addWidget(add_btn)

        sidebar_layout.addWidget(QLabel("Mevcut Bölgeler:"))
        self.zone_list = QListWidget()
        self.zone_list.itemSelectionChanged.connect(self._on_zone_selected)
        sidebar_layout.addWidget(self.zone_list)
        # Picking a colour recolours the selected zone; starting a new
        # drawing deselects, so the colour then applies to the new zone.
        self.color_btn.color_picked.connect(self._on_color_picked)
        self.canvas.point_added.connect(self._on_point_added)
        self.canvas.drawing_completed.connect(self._on_drawing_completed)

        self.redraw_btn = QPushButton("Seçili Bölgeyi Yeniden Çiz")
        self.redraw_btn.setToolTip("Bölgenin adı, rengi ve alarm kuralları korunur; sadece şekli değişir.")
        self.redraw_btn.clicked.connect(self.start_redraw)
        sidebar_layout.addWidget(self.redraw_btn)
        self.redraw_label = QLabel()
        self.redraw_label.setWordWrap(True)
        self.redraw_label.setStyleSheet("color: #2563eb; font-weight: bold;")
        self.redraw_label.setVisible(False)
        sidebar_layout.addWidget(self.redraw_label)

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

    # ------------------------------------------------------------------
    # Redraw an existing zone (keeps id, name, colour and its alarm rules)
    # ------------------------------------------------------------------
    def start_redraw(self):
        idx = self._selected_zone_index()
        if idx is None:
            QMessageBox.information(self, "Bilgi", "Önce listeden yeniden çizilecek bölgeyi seçin.")
            return
        self.redraw_index = idx
        self.canvas.reset_drawing()
        self.canvas.ghost_index = idx
        self.canvas.update()
        self.redraw_label.setText(
            f"'{self.zones[idx]['name']}' yeniden çiziliyor: yeni köşeleri tıklayın ve şekli kapatın. "
            "Vazgeçmek için 'Çizimi Temizle'.")
        self.redraw_label.setVisible(True)

    def cancel_redraw(self):
        self.redraw_index = None
        self.canvas.ghost_index = None
        self.redraw_label.setVisible(False)
        self.canvas.update()

    def clear_drawing(self):
        self.cancel_redraw()
        self.canvas.reset_drawing()

    def _on_point_added(self, _pt):
        # A new drawing deselects (the colour then applies to the new zone);
        # while redrawing the zone stays selected.
        if self.redraw_index is None:
            self.zone_list.clearSelection()

    def _on_drawing_completed(self):
        idx = self.redraw_index
        if idx is None:
            return  # new zone: named and added with "Listeye Ekle"
        self.zones[idx]["points"] = [{"x": p.x(), "y": p.y()} for p in self.canvas.active_points]
        self.cancel_redraw()
        self.canvas.reset_drawing()
        self.update_zone_list()
        self.zone_list.setCurrentRow(idx)

    def _on_zone_selected(self):
        if self.redraw_index is not None and self._selected_zone_index() != self.redraw_index:
            self.clear_drawing()  # another zone picked: abandon the redraw
        idx = self._selected_zone_index()
        if idx is None:
            self._select_color(next_free_color(self.zones))
        else:
            self._select_color(zone_color(self.zones[idx]))

    def _on_color_picked(self, color: str):
        idx = self._selected_zone_index()
        if idx is None:
            return
        self.zones[idx]["color"] = color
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
        return self.color_btn.color()

    def _select_color(self, hex_color: str) -> None:
        self.color_btn.set_color(hex_color)

    def remove_zone(self):
        sel = self.zone_list.selectedItems()
        if not sel:
            return
        idx = sel[0].data(Qt.UserRole)
        zone_id = self.zones[idx].get("id")
        if self.redraw_index is not None:
            self.clear_drawing()
        cam = AppState.cameras.get(self.camera_id, {})
        # What saving would do to the rules (zones removed before included)
        before, _, _ = prune_zone_rules(cam.get("alarm_rules"), self.removed_zone_ids)
        after, n_rules, gate_changed = prune_zone_rules(before, self.removed_zone_ids | {zone_id})
        if n_rules or gate_changed:
            lines = []
            if n_rules:
                lines.append(f"Bu bölgeyi kullanan {n_rules} alarm kuralı da silinecek.")
            if gate_changed:
                lines.append("Ana parça koşulu bu bölgede; 'Tüm bölgeler / tüm görüntü' olarak değişecek.")
            if (before or {}).get("enabled") and not (after or {}).get("enabled"):
                lines.append("Hiç kural kalmayacağı için alarm kuralları kapanacak: bölgelerdeki "
                             "herhangi bir tespit alarm üretir.")
            reply = QMessageBox.question(
                self, "Uyarı",
                "\n".join(lines) + "\n\nDeğişiklikler Kaydet'e basınca uygulanır. Bölge silinsin mi?",
                QMessageBox.Yes | QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
        if zone_id:
            self.removed_zone_ids.add(zone_id)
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
        # Rules on deleted zones go with them (confirmed in remove_zone)
        gone = self.removed_zone_ids - {z.get("id") for z in self.zones}
        ar, n_rules, gate_changed = prune_zone_rules(cam.get("alarm_rules"), gone)
        rules_changed = bool(n_rules or gate_changed)
        if rules_changed:
            cam["alarm_rules"] = ar

        from backend.config import save_cameras
        save_cameras(AppState.cameras)

        AppState.process_mgr.send_command(self.camera_id, {"cmd": "set_zones", "zones": self.zones})
        if rules_changed:
            # Clears the PLC bits of deleted rules and updates the engine
            AppState.plc_mgr.set_cameras(AppState.cameras)
            if cam.get("enabled", True):
                AppState.process_mgr.push_runtime_config(cam)
        self.accept()
