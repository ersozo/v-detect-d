"""Small "i" icon that shows an explanation on hover, click or Space."""

from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QToolButton, QToolTip


class InfoButton(QToolButton):
    """``html`` is rich text.  Click matters on touch screens, which have no hover."""

    def __init__(self, html: str, name: str = "Bilgi", parent=None):
        super().__init__(parent)
        self.setFixedSize(20, 20)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(name)
        self.setToolTip(html)
        # Colours of the dark side panel
        self.setStyleSheet("QToolTip { background-color: #1f2937; color: #f3f4f6;"
                           " border: 1px solid #374151; padding: 8px; }")
        self.clicked.connect(self.show_info)

    def show_info(self) -> None:
        QToolTip.showText(self.mapToGlobal(QPoint(0, self.height() - 8)), self.toolTip(), self)

    def enterEvent(self, event):
        super().enterEvent(event)
        self.show_info()  # without the usual tooltip delay
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        color = QColor("#2563eb" if self.underMouse() or self.hasFocus() else "#9ca3af")
        p.setPen(QPen(color, 1.4))
        p.drawEllipse(QRectF(3, 3, 14, 14))
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawEllipse(QRectF(9.05, 5.9, 1.9, 1.9))
        p.drawRoundedRect(QRectF(9.2, 9, 1.6, 5), 0.8, 0.8)
