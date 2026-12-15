from PySide6.QtWidgets import QWidget
from PySide6.QtCore import Qt


class PreviewContainer(QWidget):

    RATIOS = {
        "Original": None,
        "16:9": 16 / 9,
        "9:16": 9 / 16,
        "1:1": 1,
        "4:3": 4 / 3,
        "3:4": 3 / 4,
        "4:5": 4 / 5,
        "21:9": 21 / 9
    }

    def __init__(self, player, parent=None):

        super().__init__(parent)

        self.player = player
        self.player.setParent(self)

        self.ratio = "Original"

        self.setMinimumSize(120, 100)

        self.setStyleSheet(
            "background: #252525;"
        )

        self.player.show()

    def set_ratio(self, ratio):

        self.ratio = ratio
        self.update_geometry()

    def resizeEvent(self, event):

        super().resizeEvent(event)
        self.update_geometry()

    def update_geometry(self):

        available_w = max(1, self.width() - 20)
        available_h = max(1, self.height() - 20)

        ratio = self.RATIOS.get(self.ratio)

        if ratio is None:

            w = available_w
            h = available_h

        elif available_w / available_h > ratio:

            h = available_h
            w = int(h * ratio)

        else:

            w = available_w
            h = int(w / ratio)

        x = (self.width() - w) // 2
        y = (self.height() - h) // 2

        self.player.setGeometry(x, y, w, h)