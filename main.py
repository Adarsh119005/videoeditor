import sys

from PySide6.QtWidgets import QApplication

from PySide6.QtCore import QObject

from core.project_manager import ProjectManager
from core.text_styles import load_saved_fonts

from ui.home_window import HomeWindow

from ui.editor_window import EditorWindow

from theme import STYLE


class ApplicationController(QObject):

    def __init__(self):

        super().__init__()

        self.manager = ProjectManager()

        self.home = HomeWindow(
            self.manager
        )

        self.editor = None

        self.home.projectOpened.connect(
            self.open_editor
        )

        self.home.show()

    def open_editor(self, project):

        if self.editor is not None:

            return

        self.editor = EditorWindow(
            self.manager,
            project
        )

        self.editor.returnHome.connect(
            self.open_home
        )

        self.editor.show()

        self.home.hide()

    def open_home(self):

        self.home.refresh()

        self.home.show()

        self.home.raise_()

        old_editor = self.editor

        self.editor = None

        if old_editor:

            old_editor.deleteLater()


if __name__ == "__main__":

    app = QApplication(sys.argv)

    app.setApplicationName(
        "Video Editor"
    )

    load_saved_fonts()

    app.setStyle("Fusion")

    app.setStyleSheet(STYLE)

    controller = ApplicationController()

    sys.exit(app.exec())