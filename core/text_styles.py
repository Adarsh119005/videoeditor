import json
from pathlib import Path
from PySide6.QtGui import QFontDatabase

from core.text import DEFAULT_TEXT_STYLE


LOADED_FONTS = []


def import_font(path):

    font_id = QFontDatabase.addApplicationFont(
        str(path)
    )

    if font_id == -1:
        raise ValueError("Could not load font")

    if str(path) not in LOADED_FONTS:
        LOADED_FONTS.append(str(path))

    families = QFontDatabase.applicationFontFamilies(
        font_id
    )

    return families


def import_style(path):

    with open(path, "r", encoding="utf-8") as file:

        data = json.load(file)

    if not isinstance(data, dict):
        raise ValueError("Invalid text style")

    style = DEFAULT_TEXT_STYLE.copy()

    for key in DEFAULT_TEXT_STYLE:

        if key in data:
            style[key] = data[key]

    return style


def export_style(path, style):

    with open(path, "w", encoding="utf-8") as file:

        json.dump(
            style,
            file,
            indent=4,
            ensure_ascii=False
        )