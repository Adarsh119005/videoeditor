from pathlib import Path

APP_NAME = "Video Editor"
APP_VERSION = "1.0.0"

APP_DATA = Path.home() / "VideoEditor"

PROJECTS_DIR = APP_DATA / "Projects"
TRASH_DIR = APP_DATA / "Trash"
CACHE_DIR = APP_DATA / "Cache"

DEFAULT_WIDTH = 1920
DEFAULT_HEIGHT = 1080
DEFAULT_FPS = 30

AUTOSAVE_INTERVAL = 3000

for folder in (
    APP_DATA,
    PROJECTS_DIR,
    TRASH_DIR,
    CACHE_DIR
):
    folder.mkdir(
        parents=True,
        exist_ok=True
    )