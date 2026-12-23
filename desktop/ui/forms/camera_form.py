from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QLineEdit, QPushButton, QComboBox, QCheckBox, QMessageBox, QGroupBox, QSpinBox,
    QDoubleSpinBox, QTableWidget, QTableWidgetItem, QHeaderView
)
from PySide6.QtCore import Qt

from desktop.ui.color_button import ColorButton
from desktop.core.app_state import AppState
from backend.config import new_id, MODELS_DIR, BUNDLED_MODELS_DIR
from backend.model_meta import read_class_names
from backend.model_paths import missing_model_message, resolve_model
from backend.models import CameraConfig
from backend.process_manager import capture_folder_name
from desktop.ui.forms.validation import format_validation_error
from desktop.ui.class_picker import ClassSelector, parse_class_ids, unknown_ids  # noqa: F401 (parse_class_ids re-exported)


class CameraFormDialog(QDialog):
    def __init__(self, parent=None, camera_id=None):
        super().__init__(parent)
        self.setWindowTitle("Kamera Ayarları")
        self.setMinimumWidth(1200)
        self.camera_id = camera_id
        self.is_adding = camera_id is None

        self.existing_data = {}
        if not self.is_adding and camera_id in AppState.cameras:
            self.existing_data = AppState.cameras[camera_id]

        self.setup_ui()
        self.populate()

    def setup_ui(self):
        layout = QVBoxLayout(self)
        # Four Column Layout
        cols_layout = QHBoxLayout()
        layout.addLayout(cols_layout)

        # Column 1: Connection Group
        conn_group = QGroupBox("Bağlantı Ayarları")
        conn_layout = QGridLayout(conn_group)

        self.name_input = QLineEdit()
        self.ip_input = QLineEdit()
        self.port_input = QSpinBox()
        self.port_input.setRange(1, 65535)
        self.username_input = QLineEdit()
        self.password_input = QLineEdit()
        self.password_input.setEchoMode(QLineEdit.Password)
        self.stream_path_input = QLineEdit()
        self.enabled_check = QCheckBox("Kamera Aktif")
        # Keep names / IPs readable when the AI column widens
        for w in (self.name_input, self.ip_input, self.username_input, self.password_input,
                  self.stream_path_input):
            w.setMinimumWidth(150)
        self.enabled_check.setChecked(True)

        conn_layout.addWidget(QLabel("Adı:"), 0, 0)
        conn_layout.addWidget(self.name_input, 0, 1)
        conn_layout.addWidget(QLabel("IP Adresi:"), 1, 0)
        conn_layout.addWidget(self.ip_input, 1, 1)
        conn_layout.addWidget(QLabel("Port:"), 2, 0)
        conn_layout.addWidget(self.port_input, 2, 1)
        conn_layout.addWidget(QLabel("Kullanıcı Adı:"), 3, 0)
        conn_layout.addWidget(self.username_input, 3, 1)
        conn_layout.addWidget(QLabel("Parola:"), 4, 0)
        conn_layout.addWidget(self.password_input, 4, 1)
        conn_layout.addWidget(QLabel("RTSP Yolu:"), 5, 0)
        conn_layout.addWidget(self.stream_path_input, 5, 1)
        conn_layout.addWidget(self.enabled_check, 6, 0, 1, 2)
        cols_layout.addWidget(conn_group)

        # Column 2: AI Settings Group
        ai_group = QGroupBox("Yapay Zeka Ayarları")
        ai_layout = QGridLayout(ai_group)
        self.model_size_combo = QComboBox()
        self.model_size_combo.addItems(["n", "s", "m", "l", "x"])
        self.custom_model_input = QLineEdit()
        self.custom_model_input.setPlaceholderText("örn. best")
        self.custom_model_input.setToolTip(
            "Dönüştürülmüş model: model klasöründeki ad veya tam yol.\n"
            "best_openvino_model klasörü veya best.onnx dosyası; uzantısız 'best' ikisini de bulur.\n"
            "PyTorch .pt dosyaları doğrudan yüklenmez, önce scripts/prepare_models.py ile dönüştürün.\n"
            "Model klasörü: " + MODELS_DIR
        )
        self.class_selector = ClassSelector()
        self.frame_skip_input = QSpinBox()
        self.frame_skip_input.setRange(0, 100)
        self.confidence_input = QDoubleSpinBox()
        # The detector ignores values below 0.10, so don't offer them
        self.confidence_input.setRange(0.10, 1.0)
        self.confidence_input.setSingleStep(0.05)

        ai_layout.addWidget(QLabel("YOLO Model:"), 0, 0)
        ai_layout.addWidget(self.model_size_combo, 0, 1)
        ai_layout.addWidget(QLabel("Özel Model:"), 1, 0)
        ai_layout.addWidget(self.custom_model_input, 1, 1)
        ai_layout.addWidget(QLabel("Sınıflar:"), 2, 0)
        ai_layout.addWidget(self.class_selector, 2, 1)
        # The class list follows the model chosen above
        self.model_size_combo.currentTextChanged.connect(self.refresh_class_names)
        self.custom_model_input.editingFinished.connect(self.refresh_class_names)
        ai_layout.addWidget(QLabel("Kare Atla:"), 3, 0)
        ai_layout.addWidget(self.frame_skip_input, 3, 1)
        ai_layout.addWidget(QLabel("Güven:"), 4, 0)
        ai_layout.addWidget(self.confidence_input, 4, 1)

        self.roi_btn = QPushButton("Bölge Seç")
        self.roi_btn.clicked.connect(self.open_roi_editor)
        ai_layout.addWidget(self.roi_btn, 5, 0, 1, 2)

        self.rules_btn = QPushButton("Alarm Kuralı Ayarla")
        self.rules_btn.clicked.connect(self.open_alarm_rules)
        ai_layout.addWidget(self.rules_btn, 6, 0, 1, 2)

        cols_layout.addWidget(ai_group)

        # Column 3: Image Settings Group (Görüntü Ayarları)
        img_group = QGroupBox("Görüntü Ayarları")
        img_layout = QVBoxLayout(img_group)

        # Alarm Flash Color Picker
        self.alarm_color_btn = ColorButton("#10B981", "Alarm Rengi Seç")

        flash_layout = QHBoxLayout()
        flash_layout.addWidget(QLabel("Alarm Flash Rengi:"))
        flash_layout.addWidget(self.alarm_color_btn)
        flash_layout.addStretch()
        img_layout.addLayout(flash_layout)

        img_layout.addSpacing(10)

        self.blur_faces_checkbox = QCheckBox("Yüzleri Bulanıklaştır")
        img_layout.addWidget(self.blur_faces_checkbox)

        img_layout.addSpacing(10)

        crop_box = QGroupBox("Görüntü Kırpma (Gizlilik)")
        crop_v = QVBoxLayout(crop_box)
        self.crop_enabled_check = QCheckBox("Kırpmayı Etkinleştir")
        crop_v.addWidget(self.crop_enabled_check)

        crop_grid = QGridLayout()
        self.crop_x_input = QSpinBox(); self.crop_x_input.setRange(0, 10000)
        self.crop_y_input = QSpinBox(); self.crop_y_input.setRange(0, 10000)
        self.crop_w_input = QSpinBox(); self.crop_w_input.setRange(0, 10000)
        self.crop_h_input = QSpinBox(); self.crop_h_input.setRange(0, 10000)

        crop_grid.addWidget(QLabel("X:"), 0, 0); crop_grid.addWidget(self.crop_x_input, 0, 1)
        crop_grid.addWidget(QLabel("Y:"), 0, 2); crop_grid.addWidget(self.crop_y_input, 0, 3)
        crop_grid.addWidget(QLabel("W:"), 1, 0); crop_grid.addWidget(self.crop_w_input, 1, 1)
        crop_grid.addWidget(QLabel("H:"), 1, 2); crop_grid.addWidget(self.crop_h_input, 1, 3)
        crop_v.addLayout(crop_grid)

        self.visual_crop_btn = QPushButton("Görsel Olarak Seç")
        self.visual_crop_btn.clicked.connect(self.open_crop_visualizer)
        crop_v.addWidget(self.visual_crop_btn)

        img_layout.addWidget(crop_box)
        img_layout.addStretch()
        cols_layout.addWidget(img_group)

        # Column 4: PLC Settings Group
        plc_group = QGroupBox("PLC Ayarları")
        plc_layout = QVBoxLayout(plc_group)
        self.plc_table = QTableWidget(0, 6)
        self.plc_table.setHorizontalHeaderLabels(["PLC", "DB", "Alarm\nByte", "Alarm\nBit", "Arıza\nByte", "Arıza\nBit"])
        hdr = self.plc_table.horizontalHeader()
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QHeaderView.Interactive)  # user can still widen it
        self.plc_table.setColumnWidth(0, 110)
        for col in (1, 2, 3, 4, 5):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.plc_table.setMinimumWidth(420)
        self.plc_table.verticalHeader().setVisible(False)
        plc_layout.addWidget(QLabel("Alarm işaretli PLC'lere gönderilir.\n"
                                    "Byte 'Yok' ise o bit kullanılmaz (PLC'nin ortak bitleri yine yazılır)."))
        plc_layout.addWidget(self.plc_table)
        cols_layout.addWidget(plc_group)

        # Bottom Buttons
        btn_layout = QHBoxLayout()
        save_btn = QPushButton("Kaydet")
        save_btn.clicked.connect(self.save)
        cancel_btn = QPushButton("İptal")
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addStretch()
        btn_layout.addWidget(cancel_btn)
        btn_layout.addWidget(save_btn)
        layout.addLayout(btn_layout)

    def populate(self):
        # Merge defaults, prioritizing non-None values from existing_data
        default_obj = CameraConfig(id="tmp", name="Yeni Kamera", ip="0.0.0.0")
        d = default_obj.model_dump()
        for k, v in self.existing_data.items():
            if v is not None:
                d[k] = v

        self.name_input.setText(d.get("name") or "")
        self.ip_input.setText(d.get("ip"))
        self.port_input.setValue(int(d.get("port")))
        self.username_input.setText(d.get("username"))
        self.password_input.setText(d.get("password"))
        self.stream_path_input.setText(d.get("stream_path"))
        self.enabled_check.setChecked(bool(d.get("enabled")))

        self.model_size_combo.setCurrentText(d.get("model_size"))
        self.custom_model_input.setText(d.get("custom_model") or "")
        self.class_selector.set_selected(d.get("detect_classes") or [])
        self.refresh_class_names()
        self.frame_skip_input.setValue(int(d.get("frame_skip")))
        self.confidence_input.setValue(float(d.get("confidence")))
        self.blur_faces_checkbox.setChecked(bool(d.get("blur_faces")))
        self.alarm_color_btn.set_color(d.get("alarm_color") or "#10B981")
        self.update_roi_btn_text()

        self.crop_enabled_check.setChecked(bool(d.get("crop_enabled")))
        self.crop_x_input.setValue(int(d.get("crop_x")))
        self.crop_y_input.setValue(int(d.get("crop_y")))
        self.crop_w_input.setValue(int(d.get("crop_w")))
        self.crop_h_input.setValue(int(d.get("crop_h")))

        # PLC outputs: checkbox per PLC + optional camera-specific bit
        self.plc_table.setRowCount(0)
        outputs = {o.get("plc_id"): o for o in (d.get("plc_outputs") or [])
                   if isinstance(o, dict) and o.get("plc_id")}
        instances = AppState.plc_config.get("instances", {})
        for plc_id, plc_cfg in instances.items():
            row = self.plc_table.rowCount()
            self.plc_table.insertRow(row)
            out = outputs.get(plc_id)
            item = QTableWidgetItem(plc_cfg.get("name", plc_id))
            item.setFlags((item.flags() | Qt.ItemIsUserCheckable) & ~Qt.ItemIsEditable)
            item.setCheckState(Qt.Checked if out else Qt.Unchecked)
            item.setData(Qt.UserRole, plc_id)
            self.plc_table.setItem(row, 0, item)

            db = QSpinBox(); db.setRange(0, 65535); db.setSpecialValueText("PLC")
            db.setToolTip("PLC = PLC ayarlarındaki DB numarası")
            byte = QSpinBox(); byte.setRange(-1, 65535); byte.setSpecialValueText("Yok")
            bit = QSpinBox(); bit.setRange(0, 7)
            if out:
                db.setValue(out.get("db_number") or 0)
                byte.setValue(out["byte_idx"] if out.get("byte_idx") is not None else -1)
                bit.setValue(out.get("bit_idx") or 0)
            else:
                byte.setValue(-1)
            self.plc_table.setCellWidget(row, 1, db)
            self.plc_table.setCellWidget(row, 2, byte)
            self.plc_table.setCellWidget(row, 3, bit)

            fbyte = QSpinBox(); fbyte.setRange(-1, 65535); fbyte.setSpecialValueText("Yok")
            fbit = QSpinBox(); fbit.setRange(0, 7)
            fbyte.setToolTip("Kamera arızası biti (görüntü yok, model yüklenemedi, tetik okunamıyor)")
            if out and out.get("fault_byte_idx") is not None:
                fbyte.setValue(out["fault_byte_idx"])
                fbit.setValue(out.get("fault_bit_idx") or 0)
            else:
                fbyte.setValue(-1)
            self.plc_table.setCellWidget(row, 4, fbyte)
            self.plc_table.setCellWidget(row, 5, fbit)

    def save(self):
        try:
            req_id = self.camera_id or new_id("cam")
            name = self.name_input.text().strip()
            ip = self.ip_input.text().strip()

            if not name:
                raise ValueError("Kamera adı boş olamaz.")
            folder = capture_folder_name(name)
            for cid, other in AppState.cameras.items():
                if cid != req_id and capture_folder_name(other.get("name", "")).lower() == folder.lower():
                    raise ValueError(
                        f"'{other.get('name')}' adında bir kamera zaten var. Kayıtların aynı "
                        "klasöre karışmaması için farklı bir ad verin."
                    )
            if not ip:
                raise ValueError("IP Adresi boş olamaz.")
            if any(c in ip for c in " @/:?#\\"):
                raise ValueError("IP Adresi geçersiz: sadece IP veya host adı girin "
                                 "(port ve yol için ayrı alanları kullanın).")
            if not self.password_input.text().strip():
                raise ValueError("Kamera parolası boş olamaz.")

            custom_model = self.custom_model_input.text().strip() or None
            if custom_model:
                _, exists = resolve_model(custom_model, MODELS_DIR, BUNDLED_MODELS_DIR)
                if not exists:
                    raise ValueError(
                        "Özel model bulunamadı.\n\n"
                        + missing_model_message(custom_model, MODELS_DIR, BUNDLED_MODELS_DIR)
                    )

            ar = self.existing_data.get("alarm_rules") or {}
            rules_on = bool(ar.get("enabled") and ar.get("rules"))
            detect_classes = self.class_selector.selected(allow_empty=rules_on)
            if not self.confirm_classes(detect_classes, ar):
                return

            # Start from the existing record so fields not edited in this form
            # (e.g. data_collection) are preserved instead of reset to defaults.
            cam_data = {k: v for k, v in self.existing_data.items() if k != "url"}
            cam_data.update({
                "id": req_id,
                "name": name,
                "ip": ip,
                "port": self.port_input.value(),
                "username": self.username_input.text(),
                "password": self.password_input.text(),
                "stream_path": self.stream_path_input.text(),
                "model_size": self.model_size_combo.currentText(),
                "frame_skip": self.frame_skip_input.value(),
                "confidence": self.confidence_input.value(),
                "blur_faces": self.blur_faces_checkbox.isChecked(),
                "enabled": self.enabled_check.isChecked(),
                "crop_enabled": self.crop_enabled_check.isChecked(),
                "crop_x": self.crop_x_input.value(),
                "crop_y": self.crop_y_input.value(),
                "crop_w": self.crop_w_input.value(),
                "crop_h": self.crop_h_input.value(),
                "alarm_color": self.alarm_color_btn.color(),
                "detect_classes": detect_classes,
                "custom_model": custom_model,
                "plc_outputs": [],
                "roi": self.existing_data.get("roi", None),
                "zones": self.existing_data.get("zones", None)
            })

            for row in range(self.plc_table.rowCount()):
                item = self.plc_table.item(row, 0)
                if item.checkState() != Qt.Checked:
                    continue
                byte_idx = self.plc_table.cellWidget(row, 2).value()
                fault_byte = self.plc_table.cellWidget(row, 4).value()
                cam_data["plc_outputs"].append({
                    "plc_id": item.data(Qt.UserRole),
                    "db_number": self.plc_table.cellWidget(row, 1).value() or None,
                    "byte_idx": byte_idx if byte_idx >= 0 else None,
                    "bit_idx": self.plc_table.cellWidget(row, 3).value() if byte_idx >= 0 else None,
                    "fault_byte_idx": fault_byte if fault_byte >= 0 else None,
                    "fault_bit_idx": self.plc_table.cellWidget(row, 5).value() if fault_byte >= 0 else None,
                })

            # Validate and generate URL via Pydantic model
            cfg = CameraConfig(**cam_data)
            cam_data = cfg.model_dump()
            cam_data["url"] = cfg.get_rtsp_url()
            AppState.cameras[req_id] = cam_data

            from backend.config import save_cameras
            save_cameras(AppState.cameras)
            AppState.plc_mgr.set_cameras(AppState.cameras)

            old = self.existing_data
            renamed = (not self.is_adding and
                       capture_folder_name(old.get("name", "")) != capture_folder_name(name))
            if renamed:
                # Stop first so no file in the capture folder is open, then
                # move the folder so existing captures follow the new name.
                AppState.process_mgr.stop_camera(req_id)
                AppState.process_mgr.rename_capture_dir(old.get("name", ""), name)

            if self.is_adding or renamed:
                if cam_data["enabled"]:
                    AppState.process_mgr.start_camera(cam_data)
                    AppState.plc_mgr.camera_restarted(req_id)
            else:
                was_enabled = old.get("enabled", True)
                is_enabled = cam_data["enabled"]

                if was_enabled and not is_enabled:
                    AppState.process_mgr.stop_camera(req_id)
                elif not was_enabled and is_enabled:
                    AppState.process_mgr.start_camera(cam_data)
                elif is_enabled:
                    needs_restart = any([
                        old.get("ip") != cam_data["ip"],
                        old.get("port") != cam_data["port"],
                        old.get("username") != cam_data["username"],
                        old.get("password") != cam_data["password"],
                        old.get("stream_path") != cam_data["stream_path"],
                        old.get("model_size") != cam_data["model_size"],
                        old.get("custom_model") != cam_data["custom_model"],
                    ])
                    if needs_restart:
                        AppState.process_mgr.stop_camera(req_id)
                        AppState.process_mgr.start_camera(cam_data)
                        AppState.plc_mgr.camera_restarted(req_id)
                    else:
                        AppState.process_mgr.push_runtime_config(cam_data)
            AppState.plc_mgr.set_event_queues(AppState.process_mgr.event_queues)
            self.accept()
        except Exception as e:
            QMessageBox.warning(self, "Geçersiz Değer", format_validation_error(e))

    def model_input(self) -> str:
        """The model setting as it would be saved: custom model, else YOLO size."""
        return self.custom_model_input.text().strip() or self.model_size_combo.currentText()

    def refresh_class_names(self):
        self.class_selector.set_names(read_class_names(self.model_input(), MODELS_DIR, BUNDLED_MODELS_DIR))

    def confirm_classes(self, detect_classes: list[int], alarm_rules: dict) -> bool:
        """Ask before saving classes (or rules) the chosen model does not have."""
        names = self.class_selector.names
        lines = []
        missing = unknown_ids(detect_classes, names)
        if missing:
            lines.append("Tespit sınıfları: " + ", ".join(f"ID:{c}" for c in missing))
        if alarm_rules.get("enabled"):
            used = [r.get("class_id") for r in alarm_rules.get("rules") or []]
            gate = alarm_rules.get("gate") or {}
            if gate.get("mode") == "anchor":
                used.append(gate.get("class_id"))
            missing_rules = unknown_ids([c for c in used if c is not None], names)
            if missing_rules:
                lines.append("Alarm kuralları: " + ", ".join(f"ID:{c}" for c in missing_rules))
        if not lines:
            return True
        answer = QMessageBox.question(
            self, "Sınıf modelde yok",
            "Seçilen modelde olmayan sınıflar var; bunlar hiç tespit edilmez:\n\n"
            + "\n".join(lines) + "\n\nYine de kaydedilsin mi?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        return answer == QMessageBox.Yes

    def update_roi_btn_text(self):
        d = self.existing_data
        has_roi = bool(d.get("roi"))
        has_zones = bool(d.get("zones"))
        if has_roi or has_zones:
            self.roi_btn.setText("Bölge Düzenle")
        else:
            self.roi_btn.setText("Bölge Seç")
        ar = d.get("alarm_rules") or {}
        if ar.get("enabled") and ar.get("rules"):
            self.rules_btn.setText(f"Alarm Kuralı Ayarla ({len(ar['rules'])} kural aktif)")
        else:
            self.rules_btn.setText("Alarm Kuralı Ayarla")

    def open_roi_editor(self):
        if self.is_adding:
            QMessageBox.information(self, "Bilgi", "Bölge seçimi için önce kamerayı kaydedin.")
            return
        from desktop.ui.forms.roi_form import RoiEditorDialog
        dialog = RoiEditorDialog(self, camera_id=self.camera_id)
        if dialog.exec():
            # Refresh from AppState since RoiEditorDialog saves there
            if self.camera_id in AppState.cameras:
                self.existing_data = AppState.cameras[self.camera_id]
                self.update_roi_btn_text()

    def open_alarm_rules(self):
        if self.is_adding:
            QMessageBox.information(self, "Bilgi", "Alarm kuralı için önce kamerayı kaydedin.")
            return
        from desktop.ui.forms.alarm_rule_form import AlarmRuleDialog
        dialog = AlarmRuleDialog(self, camera_id=self.camera_id, model_input=self.model_input())
        if dialog.exec() and self.camera_id in AppState.cameras:
            self.existing_data = AppState.cameras[self.camera_id]
            self.update_roi_btn_text()

    def open_crop_visualizer(self):
        if self.is_adding:
            QMessageBox.information(self, "Bilgi", "Kırpma için önce kamerayı kaydedin.")
            return
        from desktop.ui.forms.crop_form import CropEditorDialog
        cur = (self.crop_x_input.value(), self.crop_y_input.value(), self.crop_w_input.value(), self.crop_h_input.value())
        dialog = CropEditorDialog(self, camera_id=self.camera_id, current_rect=cur)
        if dialog.exec():
            if dialog.result_rect is None:      # saved without a selection: no crop
                for box in (self.crop_x_input, self.crop_y_input, self.crop_w_input, self.crop_h_input):
                    box.setValue(0)
                self.crop_enabled_check.setChecked(False)
                return
            x, y, w, h = dialog.result_rect
            self.crop_x_input.setValue(x)
            self.crop_y_input.setValue(y)
            self.crop_w_input.setValue(w)
            self.crop_h_input.setValue(h)
