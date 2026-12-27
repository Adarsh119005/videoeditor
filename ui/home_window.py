from PySide6.QtWidgets import (
    QMainWindow,
    QWidget,
    QFrame,
    QLabel,
    QPushButton,
    QLineEdit,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QScrollArea,
    QInputDialog,
    QMessageBox,
    QComboBox
)
from theme import ACCENT
from PySide6.QtCore import Qt, Signal

from widgets.project_card import ProjectCard


class HomeWindow(QMainWindow):

    projectOpened = Signal(object)

    def __init__(self, manager):

        super().__init__()

        self.manager = manager

        self.trash_mode = False

        self.setWindowTitle("Video Editor")

        self.resize(1200, 750)

        self.setMinimumSize(800, 500)

        root = QWidget()

        self.setCentralWidget(root)

        main = QHBoxLayout(root)

        main.setContentsMargins(0, 0, 0, 0)

        main.setSpacing(0)

        # ---------------- SIDEBAR ----------------

        sidebar = QFrame()

        sidebar.setObjectName("sidebar")

        sidebar.setFixedWidth(185)

        side_layout = QVBoxLayout(sidebar)

        side_layout.setContentsMargins(
            12, 20, 12, 12
        )

        logo = QLabel("VIDEO EDITOR")

        logo.setStyleSheet("""
            font-size: 17px;
            font-weight: bold;
            color: {ACCENT};
        """)

        side_layout.addWidget(logo)

        side_layout.addSpacing(25)

        self.home_btn = QPushButton("⌂   Home")

        self.projects_btn = QPushButton(
            "▣   Projects"
        )

        self.trash_btn = QPushButton(
            "♲   Trash"
        )

        for btn in (
            self.home_btn,
            self.projects_btn,
            self.trash_btn
        ):

            btn.setObjectName("sidebarButton")

            btn.setCheckable(True)

            btn.setAutoExclusive(True)

            side_layout.addWidget(btn)

        self.home_btn.setChecked(True)

        self.home_btn.clicked.connect(
            self.show_home
        )

        self.projects_btn.clicked.connect(
            self.show_projects
        )

        self.trash_btn.clicked.connect(
            self.show_trash
        )

        self.upscale_btn = QPushButton("↑   Video Upscaler")
        self.upscale_btn.setObjectName("sidebarButton")
        self.upscale_btn.clicked.connect(self.open_upscaler)
        side_layout.addWidget(self.upscale_btn)
        self.auto_edit_btn=QPushButton("✦   AI / Auto Edit")
        self.auto_edit_btn.setObjectName("sidebarButton")
        self.auto_edit_btn.clicked.connect(self.open_auto_edit)
        side_layout.addWidget(self.auto_edit_btn)
        self.badass_edit_btn = QPushButton("⚡   Badass Auto Edit")
        self.badass_edit_btn.setObjectName("sidebarButton")
        self.badass_edit_btn.clicked.connect(self.open_badass_edit)
        side_layout.addWidget(self.badass_edit_btn)
        self.animation_btn = QPushButton("✧   AI Animation")
        self.animation_btn.setObjectName("sidebarButton")
        self.animation_btn.clicked.connect(self.open_animation_studio)
        side_layout.addWidget(self.animation_btn)

        side_layout.addStretch()

        version = QLabel("Version 1.0.0")

        version.setObjectName("muted")

        side_layout.addWidget(version)

        main.addWidget(sidebar)

        # ---------------- CONTENT ----------------

        content = QWidget()

        content_layout = QVBoxLayout(content)

        content_layout.setContentsMargins(
            28, 24, 28, 20
        )

        content_layout.setSpacing(18)

        heading = QLabel("Welcome back")

        heading.setObjectName("heading")

        content_layout.addWidget(heading)

        # Create project button

        self.create_btn = QPushButton(
            "＋  Create project"
        )

        self.create_btn.setObjectName(
            "primary"
        )

        self.create_btn.setFixedHeight(95)

        self.create_btn.setStyleSheet("""
            font-size: 20px;
            font-weight: bold;
        """)

        self.create_btn.clicked.connect(
            self.create_project
        )

        content_layout.addWidget(
            self.create_btn
        )

        # Project toolbar

        toolbar = QHBoxLayout()

        self.section_title = QLabel(
            "Recent projects"
        )

        self.section_title.setObjectName(
            "sectionTitle"
        )

        self.search = QLineEdit()

        self.search.setPlaceholderText(
            "Search projects..."
        )

        self.search.setFixedWidth(200)

        self.search.textChanged.connect(
            self.refresh
        )

        self.sort_box = QComboBox()

        self.sort_box.addItems([
            "Last edited",
            "Name",
            "Date created"
        ])

        self.sort_box.currentIndexChanged.connect(
            self.refresh
        )

        toolbar.addWidget(
            self.section_title
        )

        toolbar.addStretch()

        toolbar.addWidget(self.search)

        toolbar.addWidget(self.sort_box)

        content_layout.addLayout(toolbar)

        # ---------------- PROJECT GRID ----------------

        self.scroll = QScrollArea()

        self.scroll.setWidgetResizable(True)

        self.scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarAlwaysOff
        )

        self.grid_widget = QWidget()

        self.grid = QGridLayout(
            self.grid_widget
        )

        self.grid.setContentsMargins(
            0, 0, 0, 0
        )

        self.grid.setSpacing(12)

        self.grid.setAlignment(
            Qt.AlignTop | Qt.AlignLeft
        )

        self.scroll.setWidget(
            self.grid_widget
        )

        content_layout.addWidget(
            self.scroll,
            1
        )

        main.addWidget(content, 1)

        self.refresh()

    # ---------------- NAVIGATION ----------------

    def open_upscaler(self):
        from widgets.upscale_dialog import UpscaleDialog
        dialog = UpscaleDialog(self)
        dialog.exec()

    def open_auto_edit(self):
        from widgets.auto_edit_dialog import AutoEditDialog
        dialog=AutoEditDialog(self.manager,self)
        if dialog.exec() and dialog.project:
            self.projectOpened.emit(dialog.project)

    def open_badass_edit(self):
        from widgets.badass_edit_dialog import BadassEditDialog
        BadassEditDialog(self).exec()

    def open_animation_studio(self):
        from widgets.animation_dialog import AnimationStudioDialog
        dialog = AnimationStudioDialog(self.manager, self)
        if dialog.exec() and dialog.project:
            self.projectOpened.emit(dialog.project)

    def show_home(self):

        self.trash_mode = False

        self.create_btn.show()

        self.section_title.setText(
            "Recent projects"
        )

        self.refresh()

    def show_projects(self):

        self.trash_mode = False

        self.create_btn.hide()

        self.section_title.setText(
            "All projects"
        )

        self.refresh()

    def show_trash(self):

        self.trash_mode = True

        self.create_btn.hide()

        self.section_title.setText(
            "Deleted projects"
        )

        self.refresh()

    # ---------------- REFRESH ----------------

    def refresh(self, *_):

        while self.grid.count():

            item = self.grid.takeAt(0)

            widget = item.widget()

            if widget:

                widget.hide()

                widget.deleteLater()

        projects = self.manager.list_projects(
            trash=self.trash_mode
        )

        query = self.search.text().lower()

        projects = [

            p for p in projects

            if query in p["name"].lower()
        ]

        sort_mode = self.sort_box.currentText()

        if sort_mode == "Name":

            projects.sort(
                key=lambda p: p["name"].lower()
            )

        elif sort_mode == "Date created":

            projects.sort(
                key=lambda p: p["created_at"],
                reverse=True
            )

        width = self.scroll.viewport().width()

        columns = max(
            1,
            (width + 12) // 242
        )

        if not projects:

            empty = QLabel(
                "No projects found"
            )

            empty.setObjectName("muted")

            empty.setAlignment(Qt.AlignCenter)

            self.grid.addWidget(empty, 0, 0)

            return

        for i, project in enumerate(projects):

            card = ProjectCard(
                project,
                self.trash_mode
            )

            card.openRequested.connect(
                self.open_project
            )

            card.renameRequested.connect(
                self.rename_project
            )

            card.duplicateRequested.connect(
                self.duplicate_project
            )

            card.deleteRequested.connect(
                self.delete_project
            )

            card.restoreRequested.connect(
                self.restore_project
            )

            card.permanentDeleteRequested.connect(
                self.permanent_delete
            )

            row = i // columns

            column = i % columns

            self.grid.addWidget(
                card,
                row,
                column
            )

    # ---------------- CREATE ----------------

    def create_project(self):

        name, ok = QInputDialog.getText(
            self,
            "Create project",
            "Project name:",
            text="Untitled"
        )

        if not ok:
            return

        try:

            project = self.manager.create_project(
                name
            )

            self.projectOpened.emit(project)

        except Exception as e:

            QMessageBox.critical(
                self,
                "Error",
                str(e)
            )

    # ---------------- OPEN ----------------

    def open_project(self, project_id):

        try:

            project = self.manager.open_project(
                project_id
            )

            self.projectOpened.emit(project)

        except Exception as e:

            QMessageBox.critical(
                self,
                "Error",
                str(e)
            )

    # ---------------- RENAME ----------------

    def rename_project(self, project_id):

        project = self.manager.open_project(
            project_id
        )

        name, ok = QInputDialog.getText(
            self,
            "Rename project",
            "New name:",
            text=project["name"]
        )

        if ok and name.strip():

            self.manager.rename_project(
                project_id,
                name
            )

            self.refresh()

    # ---------------- DUPLICATE ----------------

    def duplicate_project(self, project_id):

        self.manager.duplicate_project(
            project_id
        )

        self.refresh()

    # ---------------- DELETE ----------------

    def delete_project(self, project_id):

        answer = QMessageBox.question(
            self,
            "Delete project",
            "Move this project to Trash?"
        )

        if answer == QMessageBox.Yes:

            self.manager.delete_project(
                project_id
            )

            self.refresh()

    # ---------------- RESTORE ----------------

    def restore_project(self, project_id):

        self.manager.restore_project(
            project_id
        )

        self.refresh()

    def permanent_delete(self, project_id):

        answer = QMessageBox.question(
            self,
            "Permanent delete",
            "This project cannot be recovered."
            "\nDo you want to continue?"
        )

        if answer == QMessageBox.Yes:

            self.manager.permanent_delete(
                project_id
            )

            self.refresh()

    def resizeEvent(self, event):

        super().resizeEvent(event)

        if hasattr(self, "grid"):

            self.refresh()