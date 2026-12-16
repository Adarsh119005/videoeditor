from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QGraphicsPathItem


class OutlinedPathItem(QGraphicsPathItem):
    """Text path with the outline drawn BEHIND the fill.

    The default QGraphicsPathItem strokes on top of the fill, which eats
    into the letters and makes thin text look muddy. Drawing the outline
    first keeps the glyphs full-weight and the edge clean. With no stroke
    nothing but the fill is drawn (no hairline).
    """

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = self.path()
        pen = self.pen()
        if pen.style() != Qt.PenStyle.NoPen and pen.widthF() > 0:
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self.brush())
        painter.drawPath(path)
