from pathlib import Path
from core.tracks import add_item, active_items
from core.media import media_kind
from core.keyframes import evaluate_group, interpolate


DEFAULT_OVERLAY_STYLE = {
    "scale": 50,
    "x": 0,
    "y": 0,
    "rotation": 0,
    "opacity": 100,
    "blur": 0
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

def overlay_style(item, time):
    """Overlay keyframes use milliseconds relative to the clip start."""
    local = max(0, min(max(0, item.get("duration", 1)-1), time-item.get("start", 0)))
    return {**DEFAULT_OVERLAY_STYLE, **evaluate_group(item, "style", local)}


def trim_overlay_keyframes(item, offset, length):
    """Preserve the original animation at a trimmed or split clip boundary."""
    animated = item.get("keyframes", {}).get("style", {})
    if not animated:
        return
    end = offset + max(0, length-1)
    for key, frames in animated.items():
        if not frames:
            continue
        left = interpolate(item, "style", key, offset, item.get("style", {}).get(key, DEFAULT_OVERLAY_STYLE.get(key,0)))
        right = interpolate(item, "style", key, end, left)
        kept = [{"time": f["time"]-offset, "value": f["value"]} for f in frames if offset < f["time"] < end]
        frames[:] = [{"time": 0, "value": left}] + kept
        if length > 1:
            frames.append({"time": length-1, "value": right})


def timing_clip(item):
    """Adapt a floating video to the common main-clip source timing API."""
    from core.editing import clip_speed
    start = int(item.get("source_in",0))
    return {**item, "in":start, "out":start+max(1,round(item["duration"]*clip_speed(item))),
            "incoming_transition":"none"}


def overlay_adjustments(item, time):
    """Preserve a moved main clip's grading, including animated settings."""
    from core.keyframes import evaluate_group
    local = max(0,min(item["duration"]-1,time-item["start"]))
    settings = evaluate_group(item,"adjustments",local)
    settings["blur"] = max(settings.get("blur",0),overlay_style(item,time).get("blur",0))
    return {key:value for key,value in settings.items() if value}
