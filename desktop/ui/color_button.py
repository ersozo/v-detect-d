"""Colour picker button shared by the camera form (alarm colour) and the zone editor."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QColorDialog, QPushButton


class ColorButton(QPushButton):
    """Shows the current colour (background + hex); click opens QColorDialog.

    ``color_picked`` is emitted only when the user picks a colour in the
    dialog, not on :meth:`set_color`.
    """

    color_picked = Signal(str)

    def __init__(self, color: str = "#10B981", dialog_title: str = "Renk Seç", parent=None):
        super().__init__(parent)
        self._dialog_title = dialog_title
        self.setFixedWidth(80)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(self.pick)
        self.set_color(color)

    def color(self) -> str:
        return self._color

    def set_color(self, color: str) -> None:
        self._color = QColor(color).name().upper()
        c = QColor(self._color)
        # Contrasting text colour based on background luminance
        lum = (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) / 255
        text_color = "#000000" if lum > 0.5 else "#FFFFFF"
        self.setText(self._color)
        self.setStyleSheet(f"""
            QPushButton {{
                background-color: {self._color};
                color: {text_color};
                border: 1px solid #374151;
                border-radius: 4px;
                font-weight: bold;
                padding: 4px;
            }}
            QPushButton:hover {{
                border: 2px solid #50e3c2;
            }}
        """)

    def pick(self) -> None:
        color = QColorDialog.getColor(QColor(self._color), self, self._dialog_title)
        if color.isValid():
            self.set_color(color.name())
            self.color_picked.emit(self._color)
