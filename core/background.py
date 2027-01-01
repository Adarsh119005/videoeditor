"""Non-destructive background removal cache metadata and source-time mapping."""
from pathlib import Path

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mpeg", ".mpg"}


def is_image(item):
    return item.get("media_type") == "image" or Path(item.get("path", "")).suffix.lower() in IMAGE_EXT


def is_supported(item, overlay=False):
    if not item or not item.get("path"):
        return False
    from core.media import media_kind
    return is_image(item) or media_kind(item) == "video"


def source_range(item, overlay=False):
    if overlay:
        if is_image(item):
            return 0, int(item["duration"])
        from core.editing import clip_speed
        start=int(item.get("source_in",0))
        return start,start+max(1,round(item["duration"]*clip_speed(item)))
    return int(item["in"]), int(item["out"])


def result_state(item, overlay=False):
    bg = item.get("bg_removal")
    if not bg:
        return "off"
    if bg.get("source") != item.get("path"):
        return "stale"
    path = bg.get("path")
    if not path or not Path(path).is_file():
        return "missing"
    start, end = source_range(item, overlay)
    # A still overlay PNG can be reused at any timeline duration.
    if (not overlay or not is_image(item)) and (start < bg.get("in", 0) or end > bg.get("out", 0)):
        return "stale"
    return "ready"


def resolved_clip(clip, strict=False, preview=False):
    """Return (playback path, source position in cache, end position in cache)."""
    state = result_state(clip)
    if state == "ready":
        bg = clip["bg_removal"]
        offset = int(bg["in"])
        path = bg.get("preview_path") if preview else None
        if not path or not Path(path).is_file():
            path=bg["path"]
        return path, int(clip["in"])-offset, int(clip["out"])-offset
    if strict and state != "off":
        raise ValueError("Background removal cache is missing or no longer covers the clip. "
                         "Select the clip and reapply or reset Background Remover: " + clip.get("name", ""))
    return clip["path"], int(clip["in"]), int(clip["out"])


def resolved_overlay(item, strict=False):
    state = result_state(item, True)
    if state == "ready":
        bg=item["bg_removal"]
        # A main-track still may have a flattened video cache plus a PNG cutout.
        if is_image(item) and bg.get("cutout") and Path(bg["cutout"]).is_file():
            return bg["cutout"]
        return bg["path"]
    if strict and state != "off":
        raise ValueError("Overlay background removal needs to be reapplied or reset: " + item.get("name", ""))
    return item["path"]
