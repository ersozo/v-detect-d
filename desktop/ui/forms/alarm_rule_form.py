"""Per-camera alarm rule editor ("Alarm Kuralı Ayarla")."""

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QMessageBox, QPushButton, QSpinBox, QTableWidget,
    QVBoxLayout, QWidget,
)

from backend.alarm_rules import ALL_ZONES, OP_LABELS
from backend.config import BUNDLED_MODELS_DIR, MODELS_DIR, new_id, save_cameras
from backend.model_meta import read_class_names
from backend.models import AlarmRuleSet
from desktop.core.app_state import AppState
from desktop.ui.class_picker import ClassCombo, unknown_ids

COL_ZONE, COL_CLASS, COL_OP, COL_COUNT, COL_PLC, COL_LIVE = range(6)


class PlcBitEditor(QWidget):
    """PLC + DB + byte + bit selector.  get() returns None when no PLC chosen."""

    def __init__(self, parent=None, allow_none=True):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.plc_combo = QComboBox()
        if allow_none:
            self.plc_combo.addItem("— Yok —", None)
        for plc_id, cfg in AppState.plc_config.get("instances", {}).items():
            self.plc_combo.addItem(cfg.get("name", plc_id), plc_id)
        self.db = QSpinBox(); self.db.setRange(0, 65535); self.db.setSpecialValueText("DB: PLC")
        self.db.setPrefix("DB "); self.db.setToolTip("0 = PLC ayarlarındaki DB numarası")
        self.byte = QSpinBox(); self.byte.setRange(0, 65535); self.byte.setPrefix("Byte ")
        self.bit = QSpinBox(); self.bit.setRange(0, 7); self.bit.setPrefix("Bit ")
        # Compact fixed widths so the table keeps room for the live column
        self.plc_combo.setFixedWidth(130)
        self.db.setFixedWidth(80)
        self.byte.setFixedWidth(80)
        self.bit.setFixedWidth(60)
        for w in (self.plc_combo, self.db, self.byte, self.bit):
            lay.addWidget(w)
        self.plc_combo.currentIndexChanged.connect(self._sync)
        self._sync()

    def _sync(self):
        on = self.plc_combo.currentData() is not None
        for w in (self.db, self.byte, self.bit):
            w.setEnabled(on)

    def set(self, d: dict | None):
        if not d:
            self.plc_combo.setCurrentIndex(0)
            return
        idx = self.plc_combo.findData(d.get("plc_id"))
        if idx < 0:  # PLC was deleted: show it so the user notices
            self.plc_combo.addItem(f"(silinmiş) {d.get('plc_id')}", d.get("plc_id"))
            idx = self.plc_combo.count() - 1
        self.plc_combo.setCurrentIndex(idx)
        self.db.setValue(d.get("db_number") or 0)
        self.byte.setValue(d.get("byte_idx") or 0)
        self.bit.setValue(d.get("bit_idx") or 0)

    def get(self) -> dict | None:
        plc_id = self.plc_combo.currentData()
        if plc_id is None:
            return None
        return {
            "plc_id": plc_id,
            "db_number": self.db.value() or None,
            "byte_idx": self.byte.value(),
            "bit_idx": self.bit.value(),
        }


class AlarmRuleDialog(QDialog):
    def __init__(self, parent=None, camera_id=None, model_input: str | None = None):
        """*model_input*: the camera form's (possibly unsaved) model setting;
        defaults to the saved one.  Its class names fill the class lists."""
        super().__init__(parent)
        self.setWindowTitle("Alarm Kuralı Ayarla")
        self.resize(1100, 600)
        self.camera_id = camera_id
        self.cam = AppState.cameras.get(camera_id, {})
        if model_input is None:
            model_input = self.cam.get("custom_model") or self.cam.get("model_size") or "n"
        self.class_names = read_class_names(model_input, MODELS_DIR, BUNDLED_MODELS_DIR)
        self.zones = [(z.get("id"), z.get("name", "?")) for z in self.cam.get("zones") or [] if z.get("id")]
        self.setup_ui()
        self.populate()

        self.live_timer = QTimer(self)
        self.live_timer.timeout.connect(self.refresh_live)
        self.live_timer.start(500)

    # ------------------------------------------------------------------
    def _zone_combo(self) -> QComboBox:
        cb = QComboBox()
        cb.addItem("Tüm bölgeler / tüm görüntü", ALL_ZONES)
        for zid, name in self.zones:
            cb.addItem(name, zid)
        return cb

    def setup_ui(self):
        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        self.enabled_check = QCheckBox("Alarm kurallarını kullan")
        self.enabled_check.setToolTip(
            "Kapalıyken eski davranış geçerlidir: bölgede herhangi bir tespit alarm üretir."
        )
        top.addWidget(self.enabled_check)
        top.addStretch()
        layout.addLayout(top)

        # --- General ---
        gen = QGroupBox("Genel")
        form = QFormLayout(gen)
        self.logic_combo = QComboBox()
        self.logic_combo.addItem("Tüm kurallar sağlanınca (VE)", "and")
        self.logic_combo.addItem("Herhangi bir kural sağlanınca (VEYA)", "or")
        self.hold_spin = QSpinBox()
        self.hold_spin.setRange(0, 60000)
        self.hold_spin.setSingleStep(100)
        self.hold_spin.setSuffix(" ms")
        self.hold_spin.setToolTip("Koşul bu süre boyunca kesintisiz sağlanırsa alarm oluşur / kalkar.")
        form.addRow("Alarm şartı:", self.logic_combo)
        form.addRow("Kararlılık süresi:", self.hold_spin)
        layout.addWidget(gen)

        # --- Gate ---
        gate = QGroupBox("Değerlendirme koşulu (kurallar ne zaman kontrol edilsin?)")
        gl = QVBoxLayout(gate)
        self.gate_combo = QComboBox()
        self.gate_combo.addItem("Her zaman", "always")
        self.gate_combo.addItem("Ana parça bölgede görüldüğünde", "anchor")
        self.gate_combo.addItem("PLC tetik biti 1 iken", "plc")
        gl.addWidget(self.gate_combo)

        self.anchor_box = QWidget()
        al = QHBoxLayout(self.anchor_box); al.setContentsMargins(0, 0, 0, 0)
        self.anchor_zone = self._zone_combo()
        self.anchor_class = ClassCombo(self.class_names)
        self.anchor_min = QSpinBox(); self.anchor_min.setRange(1, 999)
        al.addWidget(QLabel("Bölge:")); al.addWidget(self.anchor_zone)
        al.addWidget(QLabel("Ana parça sınıfı:")); al.addWidget(self.anchor_class)
        al.addWidget(QLabel("En az adet:")); al.addWidget(self.anchor_min)
        al.addStretch()
        gl.addWidget(self.anchor_box)

        self.trigger_box = QWidget()
        tl = QHBoxLayout(self.trigger_box); tl.setContentsMargins(0, 0, 0, 0)
        self.trigger_edit = PlcBitEditor(allow_none=False)
        tl.addWidget(QLabel("Tetik biti:")); tl.addWidget(self.trigger_edit); tl.addStretch()
        gl.addWidget(self.trigger_box)
        self.gate_combo.currentIndexChanged.connect(self._sync_gate)
        layout.addWidget(gate)

        # --- Rules ---
        rules = QGroupBox("Kurallar  —  \"<Bölge>'de <Sınıf> sayısı <koşul> <Adet>\" ise kural sağlanır")
        rl = QVBoxLayout(rules)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Bölge", "Sınıf", "Koşul", "Adet", "Kurala özel PLC biti (isteğe bağlı)", "Canlı"]
        )
        hdr = self.table.horizontalHeader()
        for c in (COL_ZONE, COL_CLASS, COL_OP, COL_COUNT, COL_PLC):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        # Live status gets the remaining width
        hdr.setSectionResizeMode(COL_LIVE, QHeaderView.Stretch)
        hdr.setMinimumSectionSize(60)
        self.table.verticalHeader().setDefaultSectionSize(34)
        rl.addWidget(self.table)

        rb = QHBoxLayout()
        add_btn = QPushButton("Kural Ekle"); add_btn.clicked.connect(lambda: self.add_row())
        del_btn = QPushButton("Seçili Kuralı Sil"); del_btn.clicked.connect(self.remove_row)
        rb.addWidget(add_btn); rb.addWidget(del_btn); rb.addStretch()
        self.live_label = QLabel("")
        self.live_label.setStyleSheet("color: #6b7280;")
        rb.addWidget(self.live_label)
        rl.addLayout(rb)
        if not self.class_names:
            hint = QLabel("ℹ Modelin sınıf isimleri okunamadı; sınıf ID'lerini elle girin.")
            hint.setStyleSheet("color: #6b7280;")
            rl.addWidget(hint)
        if not self.zones:
            hint = QLabel("ℹ Bu kamerada bölge tanımlı değil; kurallar tüm görüntüye uygulanır. "
                          "Bölge eklemek için 'Bölge Seç' kullanın.")
            hint.setStyleSheet("color: #6b7280;")
            rl.addWidget(hint)
        layout.addWidget(rules, stretch=1)

        btns = QHBoxLayout()
        btns.addStretch()
        cancel = QPushButton("İptal"); cancel.clicked.connect(self.reject)
        save = QPushButton("Kaydet"); save.clicked.connect(self.save)
        btns.addWidget(cancel); btns.addWidget(save)
        layout.addLayout(btns)

    def _sync_gate(self):
        mode = self.gate_combo.currentData()
        self.anchor_box.setVisible(mode == "anchor")
        self.trigger_box.setVisible(mode == "plc")

    # ------------------------------------------------------------------
    def add_row(self, rule: dict | None = None):
        rule = rule or {}
        row = self.table.rowCount()
        self.table.insertRow(row)

        zone = self._zone_combo()
        zid = rule.get("zone_id", ALL_ZONES)
        idx = zone.findData(zid)
        if idx < 0:  # zone was deleted
            zone.addItem("(silinmiş bölge)", zid)
            idx = zone.count() - 1
        zone.setCurrentIndex(idx)
        zone.setProperty("rule_id", rule.get("id") or new_id("r"))

        cls = ClassCombo(self.class_names)
        cls.setValue(int(rule.get("class_id", min(self.class_names or [0]))))
        op = QComboBox()
        for k, label in OP_LABELS.items():
            op.addItem(label, k)
        op.setCurrentIndex(max(0, op.findData(rule.get("op", "<"))))
        count = QSpinBox(); count.setRange(0, 9999); count.setValue(int(rule.get("count", 1)))
        plc = PlcBitEditor()
        plc.set(rule.get("plc_output"))

        self.table.setCellWidget(row, COL_ZONE, zone)
        self.table.setCellWidget(row, COL_CLASS, cls)
        self.table.setCellWidget(row, COL_OP, op)
        self.table.setCellWidget(row, COL_COUNT, count)
        self.table.setCellWidget(row, COL_PLC, plc)
        self.table.setCellWidget(row, COL_LIVE, QLabel("–"))

    def remove_row(self):
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)

    def populate(self):
        ar = self.cam.get("alarm_rules") or {}
        self.enabled_check.setChecked(bool(ar.get("enabled", False)))
        self.logic_combo.setCurrentIndex(max(0, self.logic_combo.findData(ar.get("logic", "and"))))
        self.hold_spin.setValue(int(ar.get("hold_ms", 1000)))
        gate = ar.get("gate") or {}
        self.gate_combo.setCurrentIndex(max(0, self.gate_combo.findData(gate.get("mode", "always"))))
        self.anchor_zone.setCurrentIndex(max(0, self.anchor_zone.findData(gate.get("zone_id", ALL_ZONES))))
        self.anchor_class.setValue(int(gate.get("class_id", 0)))
        self.anchor_min.setValue(int(gate.get("min_count", 1)))
        if gate.get("plc"):
            self.trigger_edit.set(gate["plc"])
        self._sync_gate()
        for r in ar.get("rules", []):
            self.add_row(r)

    def collect(self) -> dict:
        rules = []
        for row in range(self.table.rowCount()):
            zone = self.table.cellWidget(row, COL_ZONE)
            rules.append({
                "id": zone.property("rule_id"),
                "zone_id": zone.currentData(),
                "class_id": self.table.cellWidget(row, COL_CLASS).value(),
                "op": self.table.cellWidget(row, COL_OP).currentData(),
                "count": self.table.cellWidget(row, COL_COUNT).value(),
                "plc_output": self.table.cellWidget(row, COL_PLC).get(),
            })
        mode = self.gate_combo.currentData()
        gate = {
            "mode": mode,
            "zone_id": self.anchor_zone.currentData(),
            "class_id": self.anchor_class.value(),
            "min_count": self.anchor_min.value(),
            "plc": self.trigger_edit.get() if mode == "plc" else None,
        }
        return {
            "enabled": self.enabled_check.isChecked(),
            "logic": self.logic_combo.currentData(),
            "hold_ms": self.hold_spin.value(),
            "gate": gate,
            "rules": rules,
        }

    # ------------------------------------------------------------------
    def refresh_live(self):
        """Show the running engine's counts (for the saved rules)."""
        st = AppState.plc_mgr.get_rule_status(self.camera_id)
        if not st:
            self.live_label.setText("Canlı durum: kurallar etkin değil veya kamera çalışmıyor")
            for row in range(self.table.rowCount()):
                self.table.cellWidget(row, COL_LIVE).setText("–")
            return
        self.live_label.setText(
            "Canlı durum (kayıtlı kurallar): değerlendirme " +
            ("AÇIK" if st["gate_open"] else "KAPALI")
        )
        for row in range(self.table.rowCount()):
            rid = self.table.cellWidget(row, COL_ZONE).property("rule_id")
            lbl = self.table.cellWidget(row, COL_LIVE)
            if rid not in st["counts"]:
                lbl.setText("–")
                continue
            c = st["counts"][rid]
            active = st["rule_states"].get(rid)
            lbl.setText(("⚠ " if active else "") + ("bölge yok" if c is None else f"görülen {c}"))
            lbl.setStyleSheet("color: #ef4444; font-weight: bold;" if active else "")

    def save(self):
        data = self.collect()
        if data["enabled"] and not data["rules"]:
            QMessageBox.warning(self, "Hata", "Kurallar etkinken en az bir kural tanımlanmalı.")
            return
        if data["gate"]["mode"] == "plc" and not data["gate"]["plc"]:
            QMessageBox.warning(self, "Hata", "PLC tetik modu için bir PLC seçin.")
            return
        used = [r["class_id"] for r in data["rules"]]
        if data["gate"]["mode"] == "anchor":
            used.append(data["gate"]["class_id"])
        missing = unknown_ids(used, self.class_names)
        if missing and QMessageBox.question(
            self, "Sınıf modelde yok",
            "Kamera modelinde olmayan sınıflar kullanılıyor; bu kurallar hiç sağlanmaz:\n\n"
            + ", ".join(f"ID:{c}" for c in missing) + "\n\nYine de kaydedilsin mi?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        try:
            validated = AlarmRuleSet(**data).model_dump()
        except Exception as e:
            QMessageBox.warning(self, "Geçersiz kural", str(e))
            return

        cam = AppState.cameras.get(self.camera_id)
        if cam is None:
            self.reject()
            return
        cam["alarm_rules"] = validated
        save_cameras(AppState.cameras)
        AppState.plc_mgr.set_cameras(AppState.cameras)
        if cam.get("enabled", True):
            AppState.process_mgr.push_runtime_config(cam)
        self.accept()

    def done(self, result):
        self.live_timer.stop()
        super().done(result)
