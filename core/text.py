from core.tracks import (
    add_item,
    get_item,
    delete_item,
    active_items
)

DEFAULT_TEXT_STYLE = {
    "font": "Arial",
    "size": 48,
    "color": "#FFFFFF",
    "bold": False,
    "italic": False,
    "underline": False,
    "stroke_color": "#000000",
    "stroke_width": 0,
    "x": 0,
    "y": 0,
    "rotation": 0,
    "opacity": 100,
    "alignment": "center",
    "scale": 100,
    "animation_in": "None",
    "animation_out": "None",
    "animation_loop": "None",
    "animation_duration": 500,
}


def add_text(project, start, length=3000):

    return add_item(
        project,
        "text",
        start,
        length,
        name="Default Text",
        text="Default Text",
        style=DEFAULT_TEXT_STYLE.copy()
    )


def get_text(project, text_id):

    item = get_item(project, text_id)

    if item and item["type"] == "text":
        return item

    return None


def active_texts(project, time):

    return active_items(project, time, "text")


def delete_text(project, text_id):

    if get_text(project, text_id):
        delete_item(project, text_id)