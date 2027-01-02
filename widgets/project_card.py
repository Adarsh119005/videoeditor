from datetime import datetime

from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QHBoxLayout,
    QMenu
)

from PySide6.QtCore import (
    Qt,
    Signal
)

from PySide6.QtGui import QPixmap

from config import PROJECTS_DIR, TRASH_DIR


class ProjectCard(QFrame):

    openRequested = Signal(str)

    renameRequested = Signal(str)

    duplicateRequested = Signal(str)

    deleteRequested = Signal(str)

    restoreRequested = Signal(str)

    permanentDeleteRequested = Signal(str)

    def __init__(self, project, trash=False):

        super().__init__()

        self.project = project
        self.project_id = project["id"]
        self.trash = trash

        self.setObjectName("projectCard")

        self.setFixedSize(230, 210)

        self.setCursor(
            Qt.PointingHandCursor
        )

        layout = QVBoxLayout(self)

        layout.setContentsMargins(
            8, 8, 8, 8
        )

        layout.setSpacing(6)

        # Thumbnail

        self.thumbnail = QLabel("▶")

        self.thumbnail.setAlignment(
            Qt.AlignCenter
        )

        self.thumbnail.setFixedHeight(116)

        self.thumbnail.setStyleSheet("""
            background: #2c2e34;
            color: #777a82;
            font-size: 32px;
            border-radius: 5px;
        """)

        self.load_thumbnail()

        layout.addWidget(self.thumbnail)

        # Project name

        name_row = QHBoxLayout()

        self.name_label = QLabel(
            project["name"]
        )

        self.name_label.setStyleSheet(
            "font-weight: bold;"
        )

        self.menu_btn = QPushButton("⋯")

        self.menu_btn.setFixedSize(28, 24)

        self.menu_btn.clicked.connect(
            self.show_menu
        )

        name_row.addWidget(
            self.name_label,
            1
        )

        name_row.addWidget(self.menu_btn)

        layout.addLayout(name_row)

        # Duration

        duration = int(
            project.get("duration", 0)
        )

        minutes, seconds = divmod(
            duration, 60
        )

        resolution = project.get(
            "resolution",
            [1920, 1080]
        )

        fps = project.get("fps", 30)

        info = QLabel(
            f"{minutes:02d}:{seconds:02d}"
            f"  ·  {resolution[1]}p"
            f"  ·  {fps} FPS"
        )

        info.setObjectName("muted")

        layout.addWidget(info)

        # Last edited

        try:

            date = datetime.fromisoformat(
                project["updated_at"]
            ).strftime("%d %b %Y, %H:%M")

        except (ValueError, KeyError):

            date = "Unknown"

        edited = QLabel(f"Edited: {date}")

        edited.setObjectName("muted")

        layout.addWidget(edited)

        layout.addStretch()

    def load_thumbnail(self):

        root = (
            TRASH_DIR
            if self.trash
            else PROJECTS_DIR
        )

        path = (
            root
            / self.project_id
            / "thumbnail.jpg"
        )

        if not path.exists():
            return

        pixmap = QPixmap(str(path))

        if not pixmap.isNull():

            self.thumbnail.setPixmap(
                pixmap.scaled(
                    212,
                    116,
                    Qt.KeepAspectRatio,
                    Qt.SmoothTransformation
                )
            )

    def mouseDoubleClickEvent(self, event):

        if not self.trash:

            self.openRequested.emit(
                self.project_id
            )

    def show_menu(self):

        menu = QMenu(self)

        if self.trash:

            menu.addAction(
                "Restore",
                lambda: self.restoreRequested.emit(
                    self.project_id
                )
            )

            menu.addAction(
                "Delete permanently",
                lambda: self.permanentDeleteRequested.emit(
                    self.project_id
                )
            )

        else:

            menu.addAction(
                "Open",
                lambda: self.openRequested.emit(
                    self.project_id
                )
            )

            menu.addAction(
                "Rename",
                lambda: self.renameRequested.emit(
                    self.project_id
                )
            )

            menu.addAction(
                "Duplicate",
                lambda: self.duplicateRequested.emit(
                    self.project_id
                )
            )

            menu.addSeparator()

            menu.addAction(
                "Delete",
                lambda: self.deleteRequested.emit(
                    self.project_id
                )
            )

        menu.exec(
            self.menu_btn.mapToGlobal(
                self.menu_btn.rect().bottomLeft()
            )
        )