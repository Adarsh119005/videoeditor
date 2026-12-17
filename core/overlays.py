from pathlib import Path
from core.tracks import add_item, active_items
from core.media import media_kind


DEFAULT_OVERLAY_STYLE = {
    "scale": 50,
    "x": 0,
    "y": 0,
    "rotation": 0,
    "opacity": 100
}


def add_overlay(project, media, start):
    kind=media_kind(media)
    if kind not in ("image","video"):
        raise ValueError("Select an image or video overlay.")

    return add_item(
        project,
        "overlay",
        start,
        media.get("duration", 5000),

        path=media["path"],

        name=Path(media["path"]).name,

        media_type=kind,
        muted=True,  # overlays are visual by default; enable audio explicitly

        style=DEFAULT_OVERLAY_STYLE.copy(),

        source_in=0
    )


def active_overlays(project, time):

    return active_items(
        project, time, "overlay"
    )