import os
os.environ["QT_FFMPEG_DECODING_HW_DEVICE_TYPES"] = "d3d11va"
import sys
from PySide6.QtWidgets import QApplication
from ui.main_window import VideoEditor

if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = VideoEditor()
    window.show()
    sys.exit(app.exec())