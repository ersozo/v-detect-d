"""Class selection by name for the camera form and the alarm rule editor.

The names come from the camera's model (:func:`backend.model_meta.read_class_names`);
the config still stores class IDs.  When the names cannot be read (model
missing, no metadata) both widgets fall back to typing IDs, as before.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)

from backend.translations import translate_label

MISSING = "modelde yok"


def parse_class_ids(text: str, allow_empty: bool = False) -> list[int]:
    """'0, 2,7' -> [0, 2, 7]; raises ValueError on invalid or (unless allowed) empty input."""
    ids, bad = [], []
    for tok in text.replace(";", ",").split(","):
        tok = tok.strip()
        if not tok:
            continue
        if tok.isdigit():
            ids.append(int(tok))
        else:
            bad.append(tok)
    if bad:
        raise ValueError(f"Sınıf ID geçersiz: {', '.join(bad)} (örnek: 0,2,7)")
    if not ids and not allow_empty:
        raise ValueError("En az bir sınıf ID girilmeli (örnek: 0). Boş bırakılırsa hiçbir şey tespit edilmez.")
    return sorted(set(ids))


def _norm(text: str) -> str:
    """Case-insensitive search key that also matches Turkish İ/I/ı to i."""
    for c in "İIı":
        text = text.replace(c, "i")
    return text.casefold()


def class_name(cid: int, names: dict[int, str] | None) -> str:
    """'İnsan (person)', 'best_part', or 'ID:5 (modelde yok)'."""
    if names and cid in names:
        raw = names[cid]
        tr = translate_label(raw)
        return tr if tr == raw else f"{tr} ({raw})"
    return f"ID:{cid} ({MISSING})" if names else f"ID:{cid}"


def unknown_ids(ids, names: dict[int, str] | None) -> list[int]:
    """IDs that the model does not have (empty if the names are unknown)."""
    if not names:
        return []
    return sorted({int(i) for i in ids} - set(names))


class ClassPickerDialog(QDialog):
    """Searchable checkbox list of the model's classes."""

    def __init__(self, names: dict[int, str], selected, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sınıf Seç")
        self.resize(420, 520)
        lay = QVBoxLayout(self)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Ara (ad veya ID)…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        lay.addWidget(self.search)

        self.list = QListWidget()
        selected = {int(i) for i in selected}
        # Selected IDs the model lacks stay visible (and checked) at the top
        for cid in sorted(selected - set(names)) + sorted(names):
            item = QListWidgetItem(f"{cid} — {class_name(cid, names)}")
            item.setData(Qt.UserRole, cid)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if cid in selected else Qt.Unchecked)
            self.list.addItem(item)
        self.list.itemChanged.connect(self._update_count)
        lay.addWidget(self.list)

        bottom = QHBoxLayout()
        self.count_label = QLabel()
        select_all = QPushButton("Tümünü Seç")
        select_all.setToolTip("Listede görünen sınıfların hepsini işaretler (arama varsa sadece bulunanları).")
        select_all.clicked.connect(self.select_all)
        clear = QPushButton("Seçimi Temizle")
        clear.clicked.connect(self.clear)
        cancel = QPushButton("İptal")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("Tamam")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        bottom.addWidget(self.count_label)
        bottom.addStretch()
        for b in (select_all, clear, cancel, ok):
            bottom.addWidget(b)
        lay.addLayout(bottom)
        self._update_count()

    def _items(self):
        return [self.list.item(i) for i in range(self.list.count())]

    def _filter(self, text: str):
        text = _norm(text.strip())
        for item in self._items():
            item.setHidden(bool(text) and text not in _norm(item.text()))

    def _update_count(self, *_):
        self.count_label.setText(f"{len(self.selected())} sınıf seçili")

    def select_all(self):
        """Check every visible item, so a search narrows what gets selected."""
        for item in self._items():
            if not item.isHidden():
                item.setCheckState(Qt.Checked)

    def clear(self):
        for item in self._items():
            item.setCheckState(Qt.Unchecked)

    def set_checked(self, cid: int, checked: bool = True):
        for item in self._items():
            if item.data(Qt.UserRole) == cid:
                item.setCheckState(Qt.Checked if checked else Qt.Unchecked)

    def selected(self) -> list[int]:
        return sorted(i.data(Qt.UserRole) for i in self._items() if i.checkState() == Qt.Checked)


class ClassSelector(QWidget):
    """Summary of the selected classes + "Seç…" button; ID text field as fallback."""

    changed = Signal()
    SUMMARY_NAMES = 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.names: dict[int, str] | None = None
        self._selected: list[int] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)

        self.pick_box = QWidget()
        pl = QHBoxLayout(self.pick_box)
        pl.setContentsMargins(0, 0, 0, 0)
        self.summary = QLabel()
        self.pick_btn = QPushButton("Seç…")
        self.pick_btn.clicked.connect(self.open_picker)
        pl.addWidget(self.summary, 1)
        pl.addWidget(self.pick_btn)
        lay.addWidget(self.pick_box)

        self.raw_input = QLineEdit()
        self.raw_input.setPlaceholderText("örn. 0,2,7")
        self.raw_input.textChanged.connect(self.changed)
        lay.addWidget(self.raw_input)

        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #6b7280;")
        lay.addWidget(self.hint)
        self.set_names(None)

    @property
    def has_names(self) -> bool:
        return bool(self.names)

    def set_names(self, names: dict[int, str] | None):
        """Switch to the given model's classes (None = enter IDs by hand)."""
        if not self.has_names:  # keep what was typed
            try:
                self._selected = parse_class_ids(self.raw_input.text(), allow_empty=True)
            except ValueError:
                pass
        self.names = names or None
        self.pick_box.setVisible(self.has_names)
        self.raw_input.setVisible(not self.has_names)
        if not self.has_names:
            self.raw_input.setText(",".join(map(str, self._selected)))
            self.hint.setText("Modelin sınıf isimleri okunamadı; sınıf ID'lerini virgülle girin.")
            self.hint.setStyleSheet("color: #6b7280;")
            self.hint.setVisible(True)
        self._refresh_summary()

    def set_selected(self, ids):
        self._selected = sorted({int(i) for i in ids or []})
        self.raw_input.setText(",".join(map(str, self._selected)))
        self._refresh_summary()
        self.changed.emit()

    def selected(self, allow_empty: bool = False) -> list[int]:
        """Selected IDs; raises ValueError like :func:`parse_class_ids`."""
        if not self.has_names:
            return parse_class_ids(self.raw_input.text(), allow_empty=allow_empty)
        if not self._selected and not allow_empty:
            raise ValueError("En az bir sınıf seçilmeli. Seçim boşsa hiçbir şey tespit edilmez.")
        return list(self._selected)

    def unknown(self) -> list[int]:
        return unknown_ids(self._selected, self.names) if self.has_names else []

    def _refresh_summary(self):
        if not self.has_names:
            return
        labels = [class_name(c, self.names) for c in self._selected]
        short = [translate_label(self.names[c]) if c in self.names else f"ID:{c}" for c in self._selected]
        if not labels:
            text = "Seçili sınıf yok"
        else:
            shown = ", ".join(short[: self.SUMMARY_NAMES])
            more = len(labels) - self.SUMMARY_NAMES
            text = shown + (f" +{more}" if more > 0 else "")
            if more > 0:
                text += f"  ({len(labels)} sınıf)"
        self.summary.setText(text)
        missing = self.unknown()
        self.hint.setVisible(bool(missing))
        if missing:
            self.hint.setText("⚠ Modelde yok: " + ", ".join(f"ID:{c}" for c in missing))
            self.hint.setStyleSheet("color: #ef4444;")
        self.summary.setToolTip("\n".join(f"{c} — {l}" for c, l in zip(self._selected, labels)))

    def make_picker(self) -> ClassPickerDialog:
        return ClassPickerDialog(self.names, self._selected, self)

    def open_picker(self):
        dlg = self.make_picker()
        if dlg.exec():
            self.set_selected(dlg.selected())


class ClassCombo(QComboBox):
    """One class by name; editable ID field when the names are unknown.

    ``value()`` / ``setValue()`` mirror the QSpinBox it replaces.
    """

    def __init__(self, names: dict[int, str] | None, parent=None):
        super().__init__(parent)
        self.names = names or None
        self.setMaxVisibleItems(20)
        # Compact in the rule table; the popup still shows full names
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(14)
        if self.names:
            for cid in sorted(self.names):
                self.addItem(f"{cid} — {class_name(cid, self.names)}", cid)
            self.view().setMinimumWidth(self.view().sizeHintForColumn(0) + 30)
        else:
            self.setEditable(True)
            self.setValidator(QIntValidator(0, 9999, self))
            self.setToolTip("Sınıf ID (modelin sınıf isimleri okunamadı)")
            self.setMinimumWidth(80)

    def setValue(self, cid: int):
        cid = int(cid)
        if not self.names:
            self.setEditText(str(cid))
            return
        idx = self.findData(cid)
        if idx < 0:  # the model has no such class: keep it visible
            self.insertItem(0, f"{cid} — {class_name(cid, self.names)}", cid)
            idx = 0
        self.setCurrentIndex(idx)

    def value(self) -> int:
        if not self.names:
            text = self.currentText().strip()
            return int(text) if text.isdigit() else 0
        data = self.currentData()
        return int(data) if data is not None else 0
