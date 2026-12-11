"""Alarm rule dialog and camera form, driven headless (QT_QPA_PLATFORM=offscreen)."""

import json
import os

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("cv2")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402


@pytest.fixture(scope="module")
def ui(tmp_path_factory):
    app = QApplication.instance() or QApplication([])
    import backend.config as bcfg
    from desktop.core.app_state import AppState

    d = tmp_path_factory.mktemp("ui")
    mp = pytest.MonkeyPatch()
    mp.setattr(bcfg, "CAMERAS_DB_FILE", str(d / "cameras_db.json"))
    mp.setattr(bcfg, "PLCS_DB_FILE", str(d / "plcs_db.json"))
    warnings = []
    mp.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: warnings.append(a[2])))
    mp.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: warnings.append(a[2])))

    (d / "cameras_db.json").write_text(json.dumps({"cam_1": {
        "id": "cam_1", "name": "Hat 1", "ip": "10.0.0.5", "password": "x", "enabled": False,
        "data_collection": {"enabled": False, "mode": "video", "interval": 7},
        "zones": [{"id": "z_a", "name": "Gövde", "points": [{"x": 0, "y": 0}, {"x": 9, "y": 0}, {"x": 9, "y": 9}]}],
    }}))
    (d / "plcs_db.json").write_text(json.dumps({"instances": {"p1": {"id": "p1", "name": "Ana PLC"}}}))
    AppState._initialized = False
    AppState.init()  # loads the files written above (lazy state, see #14)
    yield types_ns(app=app, AppState=AppState, load=bcfg.load_cameras, warnings=warnings)
    mp.undo()


def types_ns(**kw):
    import types
    return types.SimpleNamespace(**kw)


def test_alarm_rules_dialog_and_camera_form(ui):
    from desktop.ui.forms.alarm_rule_form import (
        COL_CLASS, COL_COUNT, COL_OP, COL_PLC, COL_ZONE, AlarmRuleDialog)
    from desktop.ui.forms.camera_form import CameraFormDialog

    d = AlarmRuleDialog(camera_id="cam_1")
    d.enabled_check.setChecked(True)
    d.logic_combo.setCurrentIndex(d.logic_combo.findData("or"))
    d.gate_combo.setCurrentIndex(d.gate_combo.findData("anchor"))
    d.anchor_zone.setCurrentIndex(d.anchor_zone.findData("z_a"))
    d.add_row()
    d.add_row()
    t = d.table
    t.cellWidget(0, COL_ZONE).setCurrentIndex(t.cellWidget(0, COL_ZONE).findData("z_a"))
    t.cellWidget(0, COL_CLASS).setValue(3)
    t.cellWidget(0, COL_OP).setCurrentIndex(t.cellWidget(0, COL_OP).findData("<"))
    t.cellWidget(0, COL_COUNT).setValue(4)
    plc = t.cellWidget(0, COL_PLC)
    plc.plc_combo.setCurrentIndex(plc.plc_combo.findData("p1"))
    plc.byte.setValue(3)
    plc.bit.setValue(2)
    t.cellWidget(1, COL_CLASS).setValue(5)
    t.cellWidget(1, COL_OP).setCurrentIndex(t.cellWidget(1, COL_OP).findData("!="))
    t.cellWidget(1, COL_COUNT).setValue(2)
    d.save()
    assert d.result() == 1

    ar = ui.AppState.cameras["cam_1"]["alarm_rules"]
    assert ar["logic"] == "or" and ar["gate"]["mode"] == "anchor" and ar["gate"]["zone_id"] == "z_a"
    assert ar["rules"][0]["plc_output"] == {"plc_id": "p1", "db_number": None, "byte_idx": 3, "bit_idx": 2}
    assert ar["rules"][1]["zone_id"] == "*" and ar["rules"][1]["plc_output"] is None
    assert ui.load()["cam_1"]["alarm_rules"]["rules"][0]["count"] == 4
    ids = [r["id"] for r in ar["rules"]]

    d2 = AlarmRuleDialog(camera_id="cam_1")
    assert d2.table.rowCount() == 2 and d2.collect()["rules"][0]["id"] == ids[0]
    d2.table.setRowCount(0)
    d2.save()
    assert d2.result() != 1 and "en az bir kural" in ui.warnings[-1]

    f = CameraFormDialog(camera_id="cam_1")
    assert "2 kural" in f.rules_btn.text()
    f.plc_table.item(0, 0).setCheckState(Qt.Checked)
    f.plc_table.cellWidget(0, 2).setValue(2)
    f.plc_table.cellWidget(0, 3).setValue(6)
    f.plc_table.cellWidget(0, 4).setValue(2)
    f.plc_table.cellWidget(0, 5).setValue(7)
    f.save()
    cam = ui.load()["cam_1"]
    assert cam["plc_outputs"] == [{"plc_id": "p1", "db_number": None, "byte_idx": 2, "bit_idx": 6,
                                   "fault_byte_idx": 2, "fault_bit_idx": 7}]
    assert cam["alarm_rules"]["rules"][0]["id"] == ids[0]           # preserved
    assert cam["data_collection"] == {"enabled": False, "mode": "video", "interval": 7}

    assert cam["alarm_color"] == "#10B981"                           # default kept

    f2 = CameraFormDialog(camera_id="cam_1")
    assert f2.alarm_color_btn.text() == "#10B981"
    f2.alarm_color_btn.set_color("#ef4444")
    f2.plc_table.cellWidget(0, 2).setValue(-1)  # "Yok"
    f2.save()
    assert ui.load()["cam_1"]["plc_outputs"][0]["byte_idx"] is None
    assert ui.load()["cam_1"]["alarm_color"] == "#EF4444"
    assert ("p1", None, 2, 6) in ui.AppState.plc_mgr._pending_clears


def test_plc_form_fault_bit(ui):
    from desktop.ui.forms.plc_form import PLCFormDialog

    f = PLCFormDialog(plc_id="p1")
    assert f.fault_byte_input.text() == ""
    f.fault_byte_input.setText("5")
    f.save()
    assert f.result() != 1 and "birlikte" in ui.warnings[-1]   # bit missing
    f.fault_bit_input.setText("3")
    f.save()
    assert f.result() == 1
    inst = ui.AppState.plc_config["instances"]["p1"]
    assert inst["fault_byte"] == 5 and inst["fault_bit"] == 3
    f2 = PLCFormDialog(plc_id="p1")
    assert f2.fault_byte_input.text() == "5" and f2.fault_bit_input.text() == "3"


def test_camera_form_validation_and_rename(ui):
    from desktop.ui.forms.camera_form import CameraFormDialog

    def try_save(dialog):
        n = len(ui.warnings)
        dialog.save()
        return ui.warnings[n] if len(ui.warnings) > n else None

    new = CameraFormDialog()
    new.ip_input.setText("10.0.0.9")
    new.password_input.setText("x")
    new.class_selector.raw_input.setText("0")
    new.name_input.setText("hat 1")                       # same folder as "Hat 1"
    assert "zaten var" in try_save(new)
    new.name_input.setText("Hat 9")
    new.ip_input.setText("10.0.0.9:554")
    assert "IP Adresi geçersiz" in try_save(new)
    new.ip_input.setText("10.0.0.9")
    new.class_selector.raw_input.setText("insan")
    assert "Sınıf ID geçersiz" in try_save(new)
    new.class_selector.raw_input.setText("")
    assert "En az bir sınıf" in try_save(new)
    assert new.confidence_input.minimum() == pytest.approx(0.10)

    # Custom model must exist; a name without extension is resolved
    import backend.config as bcfg
    new.class_selector.raw_input.setText("0")
    new.custom_model_input.setText("yok_model")
    assert "Özel model bulunamadı" in try_save(new)
    # A bare .pt is refused with conversion instructions
    (open(os.path.join(bcfg.MODELS_DIR, "var_model.pt"), "wb")).close()
    new.custom_model_input.setText("var_model.pt")
    msg = try_save(new)
    assert "PyTorch" in msg and "prepare_models.py var_model.pt" in msg
    # ...and accepted once its export sits next to it
    with open(os.path.join(bcfg.MODELS_DIR, "var_model.onnx"), "wb") as f:
        f.write(b"x")
    new.custom_model_input.setText("var_model")
    assert try_save(new) is None and new.result() == 1
    saved = [c for c in ui.AppState.cameras.values() if c.get("name") == "Hat 9"][0]
    assert saved["custom_model"] == "var_model"

    # Rename moves the capture folder
    cap_root = ui.AppState.process_mgr.img_path
    old_dir = os.path.join(cap_root, "Hat 1", "detections")
    os.makedirs(old_dir, exist_ok=True)
    f = CameraFormDialog(camera_id="cam_1")
    f.name_input.setText("Hat 1 Montaj")
    assert try_save(f) is None and f.result() == 1
    assert os.path.isdir(os.path.join(cap_root, "Hat 1 Montaj", "detections"))
    assert not os.path.exists(os.path.join(cap_root, "Hat 1"))


def test_plc_form_turkish_range_error(ui):
    from desktop.ui.forms.plc_form import PLCFormDialog

    f = PLCFormDialog(plc_id="p1")
    f.lb_bit_input.setText("9")
    f.save()
    assert f.result() != 1 and ui.warnings[-1] == "Lifebit Bit: en fazla 7 olmalı"
    f.lb_bit_input.setText("x")
    f.save()
    assert "tam sayı" in ui.warnings[-1]


def test_zone_editor_color_picker(ui, monkeypatch):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import QColorDialog
    from desktop.ui.forms.roi_form import RoiEditorDialog
    from backend.zone_colors import ZONE_PALETTE

    monkeypatch.setattr(RoiEditorDialog, "fetch_preview", lambda self: None)
    sent = []
    monkeypatch.setattr(ui.AppState.process_mgr, "send_command", lambda cid, cmd: sent.append(cmd))
    picked = []  # next colour the (faked) colour dialog returns

    def fake_get_color(initial, parent, title):
        picked.append(initial.name().upper())  # what the dialog opened with
        return QColor(dialog_answer[0])
    dialog_answer = [None]
    monkeypatch.setattr(QColorDialog, "getColor", staticmethod(fake_get_color))

    d = RoiEditorDialog(camera_id="cam_1")
    # the existing zone (no colour in the file) got the default; the next free one is preset
    assert d.zones[0]["color"] == ZONE_PALETTE[0]
    assert d.selected_color() == ZONE_PALETTE[1] and d.color_btn.text() == ZONE_PALETTE[1]

    # any colour can be picked, not only the defaults
    dialog_answer[0] = "#123abc"
    d.color_btn.click()
    assert picked[-1] == ZONE_PALETTE[1] and d.selected_color() == "#123ABC"
    d.canvas.active_points = [QPointF(0, 0), QPointF(5, 0), QPointF(5, 5)]
    d.canvas.is_closed = True
    d.z_name_in.setText("Kapak")
    d.add_current_zone()
    assert d.zones[-1]["color"] == "#123ABC" and "severity" not in d.zones[-1]
    assert d.selected_color() == ZONE_PALETTE[1]  # still unused

    # cancelling the dialog changes nothing
    dialog_answer[0] = None  # QColor(None) is invalid = cancelled
    d.color_btn.click()
    assert d.selected_color() == ZONE_PALETTE[1]

    # recolour an existing zone: select it, pick a colour
    d.zone_list.setCurrentRow(0)
    assert d.selected_color() == ZONE_PALETTE[0]  # button follows the selection
    dialog_answer[0] = "#EF4444"
    d.color_btn.click()
    assert d.zones[0]["color"] == "#EF4444" and d.zone_list.currentRow() == 0
    # starting a new drawing deselects, so the picker no longer recolours that zone
    d.canvas.point_added.emit(QPointF(1, 1))
    assert d.zone_list.selectedItems() == []

    d.save_zones()
    saved = ui.load()["cam_1"]["zones"]
    assert [z["color"] for z in saved] == ["#EF4444", "#123ABC"]
    assert sent[-1]["cmd"] == "set_zones"


def _fake_openvino_model(name: str, names: dict[int, str]) -> None:
    """A model folder that resolves and has class names (not loadable)."""
    import backend.config as bcfg
    folder = os.path.join(bcfg.MODELS_DIR, f"{name}_openvino_model")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, f"{name}.xml"), "w") as f:
        f.write("<net/>")
    with open(os.path.join(folder, f"{name}.bin"), "wb") as f:
        f.write(b"\0")
    with open(os.path.join(folder, "metadata.yaml"), "w", encoding="utf-8") as f:
        f.write("names:\n" + "".join(f"  {k}: {v}\n" for k, v in names.items()))


def test_camera_form_class_picker(ui, monkeypatch):
    from desktop.ui.forms.camera_form import CameraFormDialog

    _fake_openvino_model("parca", {0: "govde", 1: "vida", 2: "pul", 3: "person"})
    asked = []
    answer = [QMessageBox.No]
    monkeypatch.setattr(QMessageBox, "question",
                        staticmethod(lambda *a, **k: asked.append(a[2]) or answer[0]))

    f = CameraFormDialog(camera_id="cam_1")
    sel = f.class_selector
    assert not sel.has_names and sel.raw_input.isVisibleTo(f)    # yolo26n not in the test dir
    f.custom_model_input.setText("parca")
    f.custom_model_input.editingFinished.emit()
    assert sel.has_names and not sel.raw_input.isVisibleTo(f)
    assert sel.selected() == [0]                                   # kept across the switch
    assert sel.summary.text().startswith("govde")

    picker = sel.make_picker()
    picker.search.setText("İNSAN")                                 # Turkish name of 'person'
    visible = [i.data(Qt.UserRole) for i in picker._items() if not i.isHidden()]
    assert visible == [3]
    picker.search.setText("v")                                     # 'vida' only
    picker.select_all()
    assert picker.selected() == [0, 1]
    picker.search.setText("")
    picker.select_all()
    assert picker.selected() == [0, 1, 2, 3] and picker.count_label.text() == "4 sınıf seçili"
    picker.clear()
    picker.set_checked(3)
    picker.set_checked(2)
    assert picker.selected() == [2, 3]
    sel.set_selected(picker.selected())
    assert sel.summary.text() == "pul, Insan"
    assert "3 — Insan (person)" in sel.summary.toolTip()

    f.save()                         # rules saved earlier use class 5, which 'parca' lacks
    assert f.result() != 1 and "Alarm kuralları: ID:5" in asked[-1] and "Tespit" not in asked[-1]
    answer[0] = QMessageBox.Yes
    f.save()
    assert f.result() == 1
    answer[0] = QMessageBox.No
    cam = ui.load()["cam_1"]
    assert cam["detect_classes"] == [2, 3] and cam["custom_model"] == "parca"

    # A saved ID the model lacks is shown, flagged and confirmed on save
    f2 = CameraFormDialog(camera_id="cam_1")
    f2.class_selector.set_selected([2, 9])
    assert f2.class_selector.unknown() == [9] and f2.class_selector.hint.text() == "⚠ Modelde yok: ID:9"
    assert "9 — ID:9 (modelde yok)" in [i.text() for i in f2.class_selector.make_picker()._items()]
    f2.save()
    assert "Tespit sınıfları: ID:9" in asked[-1] and f2.result() != 1
    assert ui.load()["cam_1"]["detect_classes"] == [2, 3]
    answer[0] = QMessageBox.Yes
    f2.save()
    assert f2.result() == 1 and ui.load()["cam_1"]["detect_classes"] == [2, 9]

    # Model without readable names: back to typing IDs, selection kept
    f3 = CameraFormDialog(camera_id="cam_1")
    f3.custom_model_input.setText("")
    f3.model_size_combo.setCurrentText("s")
    assert not f3.class_selector.has_names and f3.class_selector.raw_input.text() == "2,9"


def test_alarm_rules_class_names(ui, monkeypatch):
    from desktop.ui.forms.alarm_rule_form import COL_CLASS, AlarmRuleDialog

    _fake_openvino_model("parca", {0: "govde", 1: "vida", 2: "pul"})
    asked = []
    monkeypatch.setattr(QMessageBox, "question",
                        staticmethod(lambda *a, **k: asked.append(a[2]) or QMessageBox.No))
    d = AlarmRuleDialog(camera_id="cam_1", model_input="parca")
    d.gate_combo.setCurrentIndex(d.gate_combo.findData("always"))
    d.table.setRowCount(0)
    d.add_row()
    combo = d.table.cellWidget(0, COL_CLASS)
    assert [combo.itemText(i) for i in range(combo.count())] == ["0 — govde", "1 — vida", "2 — pul"]
    combo.setValue(1)
    assert combo.value() == 1

    d.enabled_check.setChecked(True)
    combo.setValue(7)                                              # not in the model
    assert combo.currentText() == "7 — ID:7 (modelde yok)" and combo.value() == 7
    d.save()
    assert "ID:7" in asked[-1] and d.result() != 1

    combo.setValue(2)
    d.save()
    assert d.result() == 1 and ui.load()["cam_1"]["alarm_rules"]["rules"][0]["class_id"] == 2

    # Without names the class cell is an editable ID field
    d2 = AlarmRuleDialog(camera_id="cam_1", model_input="yok_model")
    d2.add_row()
    c2 = d2.table.cellWidget(0, COL_CLASS)
    assert c2.isEditable()
    c2.setValue(12)
    assert c2.value() == 12


def test_deleting_enlarged_camera_returns_to_grid(ui, monkeypatch):
    """Double-click enlarges a camera; deleting it must bring the grid back."""
    import desktop.ui.camera_widget as cw
    from PySide6.QtWidgets import QWidget
    from desktop.ui.main_window import MainWindow

    class PlainVideo(QWidget):  # OpenGL is not available offscreen
        def update_frame(self, *a):
            pass

    monkeypatch.setattr(cw, "OpenGLVideoWidget", PlainVideo)
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    ui.AppState.cameras["cam_x"] = {"id": "cam_x", "name": "Silinecek", "ip": "10.0.0.7",
                                    "password": "x", "enabled": False}
    ui.AppState.cameras["cam_y"] = {"id": "cam_y", "name": "Kalan", "ip": "10.0.0.8",
                                    "password": "x", "enabled": False}
    win = MainWindow()
    win.on_camera_double_clicked("cam_x")
    assert list(win.camera_cards) == ["cam_x"]

    win.camera_cards["cam_x"].delete_camera()
    assert win.fullscreen_camera_id is None
    assert "cam_x" not in win.camera_cards and "cam_y" in win.camera_cards
    assert set(win.camera_cards) == set(ui.AppState.cameras)
    win.close()


def test_deleting_zone_removes_its_rules(ui, monkeypatch):
    from desktop.ui.forms.roi_form import RoiEditorDialog

    monkeypatch.setattr(RoiEditorDialog, "fetch_preview", lambda self: None)
    sent = []
    monkeypatch.setattr(ui.AppState.process_mgr, "send_command", lambda cid, cmd: sent.append(cmd))
    asked = []
    answer = [QMessageBox.No]
    monkeypatch.setattr(QMessageBox, "question",
                        staticmethod(lambda *a, **k: asked.append(a[2]) or answer[0]))
    cam = ui.AppState.cameras["cam_z"] = {
        "id": "cam_z", "name": "Bölge Testi", "ip": "10.0.0.9", "password": "x", "enabled": True,
        "zones": [{"id": "z_a", "name": "A", "points": [{"x": 0, "y": 0}, {"x": 9, "y": 0}, {"x": 9, "y": 9}]},
                  {"id": "z_b", "name": "B", "points": [{"x": 0, "y": 0}, {"x": 5, "y": 0}, {"x": 5, "y": 5}]}],
        "alarm_rules": {"enabled": True, "logic": "or", "hold_ms": 1000,
                        "gate": {"mode": "anchor", "zone_id": "z_a", "class_id": 0, "min_count": 1},
                        "rules": [{"id": "r1", "zone_id": "z_a", "class_id": 3, "op": "<", "count": 4,
                                   "plc_output": {"plc_id": "p1", "db_number": None, "byte_idx": 6, "bit_idx": 1}},
                                  {"id": "r2", "zone_id": "z_b", "class_id": 5, "op": "<", "count": 2,
                                   "plc_output": None}]},
    }
    ui.AppState.plc_mgr.set_cameras(ui.AppState.cameras)

    def select(d, zone_id):
        d.zone_list.setCurrentRow([z["id"] for z in d.zones].index(zone_id))

    d = RoiEditorDialog(camera_id="cam_z")
    select(d, "z_a")
    d.remove_zone()                                                   # answered No
    assert "1 alarm kuralı da silinecek" in asked[-1] and "Ana parça" in asked[-1]
    assert [z["id"] for z in d.zones] == ["z_a", "z_b"]

    answer[0] = QMessageBox.Yes
    d.remove_zone()
    assert [z["id"] for z in d.zones] == ["z_b"]
    assert cam["alarm_rules"]["rules"][0]["id"] == "r1"               # nothing applied before Kaydet

    select(d, "z_b")                                                  # last rule: rules switch off
    d.remove_zone()
    assert "kapanacak" in asked[-1]
    d.save_zones()
    saved = ui.load()["cam_z"]
    assert saved["zones"] == [] and saved["alarm_rules"]["rules"] == []
    assert saved["alarm_rules"]["enabled"] is False and saved["alarm_rules"]["gate"]["zone_id"] == "*"
    assert ("p1", None, 6, 1) in ui.AppState.plc_mgr._pending_clears  # rule bit reset on the PLC
    assert any(c.get("cmd") == "update_config" and c["rules_mode"] is False for c in sent)

    # Cancelled editor: rules stay
    cam["zones"] = [{"id": "z_c", "name": "C", "points": [{"x": 0, "y": 0}, {"x": 9, "y": 0}, {"x": 9, "y": 9}]}]
    cam["alarm_rules"] = dict(saved["alarm_rules"], enabled=True,
                              rules=[{"id": "r3", "zone_id": "z_c", "class_id": 1, "op": ">", "count": 0}])
    d2 = RoiEditorDialog(camera_id="cam_z")
    select(d2, "z_c")
    d2.remove_zone()
    d2.reject()
    assert cam["alarm_rules"]["rules"][0]["id"] == "r3" and cam["zones"][0]["id"] == "z_c"
    del ui.AppState.cameras["cam_z"]


def test_redraw_zone_keeps_id_name_colour_and_rules(ui, monkeypatch):
    from PySide6.QtCore import QPointF
    from desktop.ui.forms.roi_form import RoiEditorDialog

    monkeypatch.setattr(RoiEditorDialog, "fetch_preview", lambda self: None)
    monkeypatch.setattr(ui.AppState.process_mgr, "send_command", lambda cid, cmd: None)
    rule = {"id": "r1", "zone_id": "z_a", "class_id": 3, "op": "<", "count": 4, "plc_output": None}
    cam = ui.AppState.cameras["cam_r"] = {
        "id": "cam_r", "name": "Yeniden Çiz", "ip": "10.0.0.10", "password": "x", "enabled": False,
        "zones": [{"id": "z_a", "name": "Gövde", "color": "#EF4444",
                   "points": [{"x": 0, "y": 0}, {"x": 9, "y": 0}, {"x": 9, "y": 9}]},
                  {"id": "z_b", "name": "Kapak", "color": "#10B981",
                   "points": [{"x": 1, "y": 1}, {"x": 5, "y": 1}, {"x": 5, "y": 5}]}],
        "alarm_rules": {"enabled": True, "logic": "or", "hold_ms": 1000, "gate": {"mode": "always"},
                        "rules": [rule]},
    }
    d = RoiEditorDialog(camera_id="cam_r")

    def draw(points):
        for x, y in points:
            d.canvas.active_points.append(QPointF(x, y))
            d.canvas.point_added.emit(QPointF(x, y))
        d.canvas.is_closed = True
        d.canvas.drawing_completed.emit()

    d.start_redraw()                                       # nothing selected
    assert "Önce listeden" in ui.warnings[-1] and d.redraw_index is None

    d.zone_list.setCurrentRow(0)
    d.start_redraw()
    assert d.redraw_index == 0 and d.canvas.ghost_index == 0 and "Gövde" in d.redraw_label.text()
    draw([(10, 10), (40, 10), (40, 30), (10, 30)])
    assert d.redraw_index is None and d.canvas.ghost_index is None and not d.canvas.active_points
    z = d.zones[0]
    assert (z["id"], z["name"], z["color"]) == ("z_a", "Gövde", "#EF4444") and len(z["points"]) == 4
    assert z["points"][1] == {"x": 40, "y": 10} and len(d.zones) == 2
    assert d.zone_list.currentRow() == 0                   # still selected

    # Picking another zone or "Çizimi Temizle" abandons a redraw
    d.start_redraw()
    draw_partial = [(1, 1), (2, 2)]
    for x, y in draw_partial:
        d.canvas.active_points.append(QPointF(x, y))
        d.canvas.point_added.emit(QPointF(x, y))
    d.zone_list.setCurrentRow(1)
    assert d.redraw_index is None and not d.canvas.active_points
    d.start_redraw()
    d.clear_drawing()
    assert d.redraw_index is None and len(d.zones[1]["points"]) == 3

    # A normal drawing still makes a new zone (and deselects)
    draw([(50, 50), (60, 50), (60, 60)])
    assert d.zone_list.selectedItems() == [] and len(d.zones) == 2
    d.add_current_zone()
    assert len(d.zones) == 3

    d.save_zones()
    saved = ui.load()["cam_r"]
    assert saved["zones"][0]["id"] == "z_a" and len(saved["zones"][0]["points"]) == 4
    assert saved["alarm_rules"]["rules"] == [rule]          # rules untouched
    del ui.AppState.cameras["cam_r"]


def test_crop_editor_save_without_selection_removes_crop(ui, monkeypatch):
    from PySide6.QtCore import QPointF
    from desktop.ui.forms import crop_form
    from desktop.ui.forms.camera_form import CameraFormDialog
    monkeypatch.setattr(crop_form.CropEditorDialog, "fetch_preview", lambda self: None)

    # dialog: no selection -> closes with result None; a selection -> its rect
    d = crop_form.CropEditorDialog(camera_id="cam_1", current_rect=(0, 0, 0, 0))
    d.accept_crop()
    assert d.result() == d.DialogCode.Accepted and d.result_rect is None
    d = crop_form.CropEditorDialog(camera_id="cam_1", current_rect=(10, 20, 100, 50))
    d.clear_selection()
    d.accept_crop()
    assert d.result_rect is None
    d = crop_form.CropEditorDialog(camera_id="cam_1")
    d.canvas.start_point, d.canvas.end_point = QPointF(110, 70), QPointF(10, 20)
    d.accept_crop()
    assert d.result_rect == (10, 20, 100, 50)

    # camera form: saving "no crop" clears the values and the checkbox
    f = CameraFormDialog(camera_id="cam_1")
    f.crop_enabled_check.setChecked(True)
    for box, v in ((f.crop_x_input, 10), (f.crop_y_input, 20), (f.crop_w_input, 100), (f.crop_h_input, 50)):
        box.setValue(v)

    class NoCrop:
        def __init__(self, *a, **k):
            self.result_rect = None

        def exec(self):
            return True
    monkeypatch.setattr(crop_form, "CropEditorDialog", NoCrop)
    f.open_crop_visualizer()
    assert not f.crop_enabled_check.isChecked()
    assert [b.value() for b in (f.crop_x_input, f.crop_y_input, f.crop_w_input, f.crop_h_input)] == [0, 0, 0, 0]
