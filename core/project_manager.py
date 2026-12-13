import json
import os
import uuid
import shutil

from datetime import datetime
from pathlib import Path

from config import (
    PROJECTS_DIR,
    TRASH_DIR,
    DEFAULT_WIDTH,
    DEFAULT_HEIGHT,
    DEFAULT_FPS
)


class ProjectManager:

    @staticmethod
    def now():
        return datetime.now().isoformat(
            timespec="seconds"
        )

    @staticmethod
    def project_path(project_id):
        return PROJECTS_DIR / project_id

    # ---------------- CREATE ----------------

    def create_project(self, name="Untitled"):

        project_id = uuid.uuid4().hex

        folder = self.project_path(project_id)

        folder.mkdir(
            parents=True,
            exist_ok=False
        )

        for subfolder in (
            "proxies",
            "cache",
            "thumbnails",
            "exports"
        ):
            (folder / subfolder).mkdir()

        project = {
            "version": 1,
            "id": project_id,
            "name": name.strip() or "Untitled",

            "created_at": self.now(),
            "updated_at": self.now(),

            "duration": 0.0,
            "playhead": 0.0,

            "resolution": [
                DEFAULT_WIDTH,
                DEFAULT_HEIGHT
            ],

            "fps": DEFAULT_FPS,

            "media": [],
            "tracks": [],
            "clips": [],

            "settings": {
                "ratio": "16:9",
                "preview_quality": "360p",
                "proxy_enabled": True
            }
        }

        self.save_project(project)

        return project

    # ---------------- SAVE ----------------

    def save_project(self, project):

        folder = self.project_path(
            project["id"]
        )

        folder.mkdir(
            parents=True,
            exist_ok=True
        )

        project["updated_at"] = self.now()

        target = folder / "project.json"
        temp = folder / "project.tmp"
        backup = folder / "backup.json"

        # Write temporary file first
        with open(
            temp,
            "w",
            encoding="utf-8"
        ) as f:

            json.dump(
                project,
                f,
                indent=4,
                ensure_ascii=False
            )

            f.flush()
            os.fsync(f.fileno())

        # Preserve previous version
        if target.exists():

            shutil.copy2(
                target,
                backup
            )

        # Atomic replacement
        os.replace(temp, target)

    # ---------------- OPEN ----------------

    def open_project(self, project_id):

        folder = self.project_path(project_id)

        return self.read_project(folder)

    @staticmethod
    def read_project(folder):

        folder = Path(folder)

        for filename in (
            "project.json",
            "backup.json"
        ):

            try:

                with open(
                    folder / filename,
                    "r",
                    encoding="utf-8"
                ) as f:

                    return json.load(f)

            except (
                OSError,
                json.JSONDecodeError
            ):
                continue

        raise ValueError(
            "Project could not be opened."
        )

    # ---------------- LIST ----------------

    def list_projects(self, trash=False):

        directory = (
            TRASH_DIR
            if trash
            else PROJECTS_DIR
        )

        projects = []

        for folder in directory.iterdir():

            if not folder.is_dir():
                continue

            try:

                project = self.read_project(
                    folder
                )

                projects.append(project)

            except (
                ValueError,
                OSError
            ):
                continue

        projects.sort(
            key=lambda p: p.get(
                "updated_at", ""
            ),
            reverse=True
        )

        return projects

    # ---------------- RENAME ----------------

    def rename_project(self, project_id, name):

        project = self.open_project(
            project_id
        )

        name = name.strip()

        if not name:
            return

        project["name"] = name

        self.save_project(project)

    # ---------------- DUPLICATE ----------------

    def duplicate_project(self, project_id):

        project = self.open_project(
            project_id
        )

        old_folder = self.project_path(
            project_id
        )

        new_id = uuid.uuid4().hex

        new_folder = self.project_path(
            new_id
        )

        new_folder.mkdir()

        for subfolder in (
            "proxies",
            "cache",
            "thumbnails",
            "exports"
        ):
            (new_folder / subfolder).mkdir()

        thumbnail = old_folder / "thumbnail.jpg"

        if thumbnail.exists():

            shutil.copy2(
                thumbnail,
                new_folder / "thumbnail.jpg"
            )

        project["id"] = new_id

        project["name"] += " - Copy"

        project["created_at"] = self.now()

        self.save_project(project)

        return project

    # ---------------- DELETE ----------------

    def delete_project(self, project_id):

        source = self.project_path(
            project_id
        )

        destination = TRASH_DIR / project_id

        if source.exists():

            shutil.move(
                str(source),
                str(destination)
            )

    # ---------------- RESTORE ----------------

    def restore_project(self, project_id):

        source = TRASH_DIR / project_id

        destination = self.project_path(
            project_id
        )

        if source.exists():

            shutil.move(
                str(source),
                str(destination)
            )

    # ---------------- PERMANENT DELETE ----------------

    def permanent_delete(self, project_id):

        folder = TRASH_DIR / project_id

        if folder.exists():

            shutil.rmtree(folder)