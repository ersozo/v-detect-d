"""Regenerate the screenshots in docs/images used by the user manual and README.

    python scripts/make_manual_screenshots.py
    python scripts/build_manual_pdf.py          # then rebuild the PDF

Runs the real dialogs headless (Qt offscreen) with demo data in a temporary
data folder, so nothing in your own data/ is touched.  Camera images are a
synthetic workpiece drawn here (no external pictures), matching the manual's
missing-part example: body plate with 4 screw holes (one screw missing) and
a lid with 2 nut positions (one nut missing).
"""

import json
import logging
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "docs", "images")
DATA = tempfile.mkdtemp(prefix="vdetect-shots-")
os.environ["VSAFE_DATA_DIR"] = DATA
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path[:0] = [ROOT, os.path.join(ROOT, "backend")]

import cv2  # noqa: E402
import numpy as np  # noqa: E402

W, H = 1280, 720
CLS_GOVDE, CLS_VIDA, CLS_SOMUN = 0, 3, 5
CLASS_NAMES = {CLS_GOVDE: "gövde", CLS_VIDA: "vida", CLS_SOMUN: "somun"}
# Classes of the demo custom model "montaj" (metadata.yaml), so the class
# pickers show names as with a real exported model
MODEL_NAMES = {0: "gövde", 1: "kapak", 2: "pul", 3: "vida", 4: "cıvata", 5: "somun"}

# Workpiece geometry (image coordinates)
PLATE = (250, 150, 1010, 590)                       # x1, y1, x2, y2
SCREWS = [(300, 200), (960, 200), (300, 540), (960, 540)]
MISSING_SCREW = 3                                   # index of the empty hole
LID = (640, 250, 930, 490)
NUTS = [(700, 370), (870, 370)]
MISSING_NUT = 1


def _square(x1, y1, x2, y2):
    return [{"x": x1, "y": y1}, {"x": x2, "y": y1}, {"x": x2, "y": y2}, {"x": x1, "y": y2}]


ZONES = [
    {"id": "z_govde", "name": "Gövde", "color": "#EF4444", "points": _square(230, 130, 1030, 610)},
    {"id": "z_kapak", "name": "Kapak", "color": "#10B981", "points": _square(620, 230, 950, 510)},
]


def workpiece_image() -> np.ndarray:
    """Synthetic camera frame: conveyor belt with a body plate, screws and a lid."""
    img = np.zeros((H, W, 3), np.uint8)
    # conveyor belt with rollers and slight vertical gradient
    for y in range(H):
        img[y, :] = (52 + y // 40, 54 + y // 40, 58 + y // 40)
    for x in range(0, W, 64):
        cv2.line(img, (x, 0), (x, H), (44, 46, 50), 2)
    cv2.rectangle(img, (0, 0), (W, 40), (70, 74, 80), -1)
    cv2.rectangle(img, (0, H - 40), (W, H), (70, 74, 80), -1)

    x1, y1, x2, y2 = PLATE
    cv2.rectangle(img, (x1 + 12, y1 + 14), (x2 + 12, y2 + 14), (25, 25, 28), -1)   # shadow
    plate = np.zeros((y2 - y1, x2 - x1, 3), np.uint8)
    for i in range(plate.shape[1]):
        v = 175 + int(25 * np.sin(i / plate.shape[1] * np.pi))
        plate[:, i] = (v, v + 2, v + 6)
    img[y1:y2, x1:x2] = plate
    cv2.rectangle(img, (x1, y1), (x2, y2), (120, 124, 130), 3)

    for i, (cx, cy) in enumerate(SCREWS):
        cv2.circle(img, (cx, cy), 22, (90, 92, 96), -1)                       # countersink
        if i == MISSING_SCREW:
            cv2.circle(img, (cx, cy), 13, (20, 20, 22), -1)                   # empty hole
            continue
        cv2.circle(img, (cx, cy), 17, (205, 208, 212), -1)
        cv2.circle(img, (cx, cy), 17, (130, 132, 136), 2)
        cv2.line(img, (cx - 10, cy), (cx + 10, cy), (95, 97, 100), 3)
        cv2.line(img, (cx, cy - 10), (cx, cy + 10), (95, 97, 100), 3)

    lx1, ly1, lx2, ly2 = LID
    cv2.rectangle(img, (lx1 + 6, ly1 + 8), (lx2 + 6, ly2 + 8), (95, 95, 100), -1)
    cv2.rectangle(img, (lx1, ly1), (lx2, ly2), (165, 110, 45), -1)              # blue lid (BGR)
    cv2.rectangle(img, (lx1, ly1), (lx2, ly2), (120, 75, 25), 3)
    for i, (cx, cy) in enumerate(NUTS):
        if i == MISSING_NUT:
            cv2.circle(img, (cx, cy), 9, (40, 30, 20), -1)                     # bare stud hole
            continue
        hexagon = np.array([[cx + 22 * np.cos(a), cy + 22 * np.sin(a)]
                            for a in np.linspace(0, 2 * np.pi, 7)[:-1]], np.int32)
        cv2.fillPoly(img, [hexagon], (190, 192, 196))
        cv2.polylines(img, [hexagon], True, (110, 112, 116), 2)
        cv2.circle(img, (cx, cy), 8, (120, 122, 126), -1)

    # camera on-screen display
    cv2.putText(img, "CAM 01  2026-12-01 14:32:05", (W - 470, H - 14),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (235, 235, 235), 2, cv2.LINE_AA)
    return img


def annotated_frame(img: np.ndarray) -> np.ndarray:
    """What the camera card shows: zones and detections drawn by the app itself."""
    import camera_process as cp

    frame = img.copy()
    dets = [{"x1": x - 24, "y1": y - 24, "x2": x + 24, "y2": y + 24, "confidence": 0.93 - 0.02 * i,
             "class_id": CLS_VIDA, "in_roi": True} for i, (x, y) in enumerate(SCREWS) if i != MISSING_SCREW]
    dets += [{"x1": x - 26, "y1": y - 26, "x2": x + 26, "y2": y + 26, "confidence": 0.88,
              "class_id": CLS_SOMUN, "in_roi": True} for i, (x, y) in enumerate(NUTS) if i != MISSING_NUT]
    cp._draw_detections(frame, dets, CLASS_NAMES)
    for (_zid, name, color, poly, _bb) in cp._compute_zones(ZONES):
        cp._draw_roi(frame, poly, color=color, label=name)
    return frame


def to_qimage(bgr):
    from PySide6.QtGui import QImage
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    return QImage(rgb.data, rgb.shape[1], rgb.shape[0], 3 * rgb.shape[1], QImage.Format_RGB888).copy()


def write_demo_model():
    """A custom model folder the forms can read class names from (not loadable)."""
    folder = os.path.join(DATA, "models", "montaj_openvino_model")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "montaj.xml"), "w") as f:
        f.write("<net/>")
    with open(os.path.join(folder, "montaj.bin"), "wb") as f:
        f.write(b"\0")
    with open(os.path.join(folder, "metadata.yaml"), "w", encoding="utf-8") as f:
        f.write("names:\n" + "".join(f"  {k}: {v}\n" for k, v in MODEL_NAMES.items()))


def write_demo_config():
    cams = {
        "cam_1": {"id": "cam_1", "name": "Hat 1 Montaj", "ip": "192.168.10.21", "password": "x",
                  "enabled": True, "custom_model": "montaj", "detect_classes": [0, 3, 5],
                  "alarm_color": "#EF4444", "zones": ZONES,
                  "plc_outputs": [{"plc_id": "plc_ana", "byte_idx": 2, "bit_idx": 0,
                                   "fault_byte_idx": 2, "fault_bit_idx": 1}],
                  "alarm_rules": {"enabled": True, "logic": "or", "hold_ms": 1000,
                                  "gate": {"mode": "anchor", "zone_id": "z_govde", "class_id": CLS_GOVDE,
                                           "min_count": 1},
                                  "rules": [{"id": "r1", "zone_id": "z_govde", "class_id": CLS_VIDA, "op": "<",
                                             "count": 4,
                                             "plc_output": {"plc_id": "plc_ana", "byte_idx": 3, "bit_idx": 0}},
                                            {"id": "r2", "zone_id": "z_kapak", "class_id": CLS_SOMUN,
                                             "op": "<", "count": 2}]}},
        "cam_2": {"id": "cam_2", "name": "Hat 2 Paketleme", "ip": "192.168.10.22", "password": "x",
                  "enabled": True},
    }
    with open(os.path.join(DATA, "cameras_db.json"), "w", encoding="utf-8") as f:
        json.dump(cams, f, ensure_ascii=False)
    with open(os.path.join(DATA, "plcs_db.json"), "w", encoding="utf-8") as f:
        json.dump({"instances": {"plc_ana": {"id": "plc_ana", "name": "Ana PLC", "enabled": True,
                                             "ip": "192.168.10.1", "fault_byte": 0, "fault_bit": 2}}}, f)


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    write_demo_model()
    write_demo_config()

    from PySide6.QtGui import QPainter
    from PySide6.QtWidgets import QApplication, QWidget
    app = QApplication(sys.argv[:1])

    # OpenGL cannot render offscreen: show the video through a plain widget
    import desktop.ui.camera_widget as cw

    class PlainVideoWidget(QWidget):
        def __init__(self, parent=None):
            super().__init__(parent)
            self.image = None

        def update_frame(self, image, cam_id):
            self.image = image
            self.update()

        def paintEvent(self, event):
            p = QPainter(self)
            if self.image is not None:
                p.drawImage(self.rect(), self.image)
            else:
                p.fillRect(self.rect(), cw.Qt.black)

        def mouseDoubleClickEvent(self, event):
            pass

    cw.OpenGLVideoWidget = PlainVideoWidget

    from backend.config import LOGS_DIR
    from backend.logging_setup import setup_main_logging
    ml = setup_main_logging(LOGS_DIR, console=False)
    from desktop.core.app_state import AppState
    AppState.init(ml)

    def shot(widget, name, size=None):
        if size:
            widget.resize(*size)
        widget.show()
        for _ in range(5):
            app.processEvents()
            time.sleep(0.05)
        path = os.path.join(OUT, name)
        pix = widget.grab()
        if name.endswith(".jpg"):
            pix.save(path, "JPG", 85)
        else:
            pix.save(path)
        widget.close()
        print("saved", os.path.relpath(path, ROOT))

    from desktop.ui.forms.alarm_rule_form import AlarmRuleDialog
    from desktop.ui.forms.camera_form import CameraFormDialog
    from desktop.ui.forms.data_collection_form import DataCollectionFormDialog
    from desktop.ui.forms.plc_form import PLCFormDialog, PLCManagerDialog
    from desktop.ui.forms.roi_form import RoiEditorDialog
    from desktop.ui.log_window import LogWindow
    from desktop.ui.main_window import MainWindow

    raw = workpiece_image()

    form = CameraFormDialog(camera_id="cam_1")
    hint = form.sizeHint()  # the offscreen screen is small: use the full natural width
    shot(form, "kamera_ayarlari.png", (max(hint.width(), form.minimumWidth()), hint.height()))
    picker = form.class_selector.make_picker()
    shot(picker, "sinif_secimi.png", (420, 330))
    shot(AlarmRuleDialog(camera_id="cam_1"), "alarm_kurali.png", (1100, 560))
    shot(PLCManagerDialog(), "plc_yonetimi.png")
    shot(PLCFormDialog(plc_id="plc_ana"), "plc_ayarlari.png")
    shot(DataCollectionFormDialog(camera_id="cam_1"), "veri_toplama.png")

    RoiEditorDialog.fetch_preview = lambda self: None   # no live camera
    roi = RoiEditorDialog(camera_id="cam_1")
    roi.canvas.set_image(cv2.imencode(".jpg", raw)[1].tobytes())
    shot(roi, "bolge_editoru.jpg", (1100, 640))

    log = logging.getLogger

    def cam_log(level, msg):
        log("capture").handle(logging.makeLogRecord({
            "name": "capture", "msg": msg, "levelno": level,
            "levelname": logging.getLevelName(level), "camera_id": "cam_1"}))

    # Start from an empty buffer and show Windows paths, not this temp folder
    win_data = r"C:\Users\operator\AppData\Roaming\VDetect"
    ml.buffer._entries.clear()
    type(ml).log_file = property(lambda self: win_data + r"\logs\vdetect.log")
    log("event_store").info("Event store ready: %s", win_data + r"\events.db")
    log("vdetect").info("Loaded 2 cameras from database")
    log("vdetect").info("Starting V-Detect Application v2.0.0")
    cam_log(logging.INFO, "Process started (v2.0.0) – rtsp://admin:x@192.168.10.21:554/stream1")
    cam_log(logging.INFO, "Loaded openvino model: " + win_data + r"\models\montaj_openvino_model "
                          "(input 640x640, 6 classes)")
    cam_log(logging.WARNING, "Failed to connect: rtsp://admin:x@192.168.10.21:554/stream1")
    cam_log(logging.INFO, "Reconnecting to rtsp://admin:x@192.168.10.21:554/stream1 ...")
    cam_log(logging.INFO, "Connected: rtsp://admin:x@192.168.10.21:554/stream1")
    cam_log(logging.INFO, "First frame captured and queued")
    log("plc_manager").warning("Camera cam_2 FAULT: Kameradan görüntü alınamıyor")
    log("plc_manager").error("PLC plc_ana I/O error: Connection timed out")
    time.sleep(0.3)
    shot(LogWindow(), "log_penceresi.png", (1000, 360))

    # Main window: Hat 1 in rule alarm (missing screw), Hat 2 faulted (no images)
    win = MainWindow()
    win.resize(1600, 560)  # wide enough that cards are close to the 16:9 video
    win.camera_cards["cam_1"].video_widget.update_frame(to_qimage(annotated_frame(raw)), "cam_1")
    win.on_alert_received({"camera_id": "cam_1", "is_detected": True, "timestamp": time.time(),
                           "kind": "rule", "label": "Gövde: vida < 4 (görülen 3); Kapak: somun < 2 (görülen 1)"})
    win.on_fault_changed("cam_2", True, "Kameradan görüntü alınamıyor")
    for _ in range(10):
        app.processEvents()
        time.sleep(0.05)
    shot(win, "ana_pencere.png")

    ml.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
