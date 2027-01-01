from uuid import uuid4


TRACK_COLORS = {
    "text": "#72402B",
    "overlay": "#4E3D69",
    "video": "#554626",
    "audio": "#234B39"
}


def normalize_text_track(track):
    # Keep existing text and word data; shorten overlapping display intervals.
    items = track.get("items", [])
    items.sort(key=lambda item: item["start"])
    for i in range(1, len(items)):
        previous, current = items[i-1], items[i]
        if current["start"] <= previous["start"]:
            current["start"] = previous["start"] + 1
        previous["duration"] = min(previous["duration"], current["start"] - previous["start"])


def text_edit_bounds(project, item):
    start = item["start"]
    end = start + item["duration"]
    track = get_track(project, item["track"])
    others = [x for x in (track or {}).get("items", []) if x["id"] != item["id"]]
    left = max((x["start"] + x["duration"] for x in others if x["start"] < start), default=0)
    right = min((x["start"] for x in others if x["start"] >= end), default=float("inf"))
    return left, right


def ensure_tracks(project):

    tracks = project.get("tracks")

    if not isinstance(tracks, list):
        tracks = []

    # Preserve existing text and overlay layers
    layers = [
        track for track in tracks
        if track.get("type") in ("text", "overlay")
        and track.get("items")
    ]

    # Restore main video track
    video = next(
        (
            track for track in tracks
            if track.get("type") == "video"
        ),
        {
            "id": "video",
            "name": "VIDEO",
            "type": "video"
        }
    )

    # Restore audio tracks
    audio = [
        track for track in tracks
        if track.get("type") == "audio"
    ]

    if not audio:

        audio = [{
            "id": "audio_1",
            "name": "AUDIO",
            "type": "audio",
            "items": []
        }]

    for track in audio:
        track.setdefault("items", [])

    for track in layers:
        if track["type"] == "text":
            normalize_text_track(track)

    # Maintain correct layer order
    tracks[:] = layers + [video] + audio

    project["tracks"] = tracks

    return tracks

def add_track(project, kind):

    if kind not in ("text", "overlay", "audio"):
        raise ValueError("Invalid track type")

    tracks = ensure_tracks(project)

    number = sum(
        t["type"] == kind
        for t in tracks
    ) + 1

    track = {
        "id": uuid4().hex,
        "name": f"{kind.upper()} {number}",
        "type": kind,
        "items": []
    }

    if kind == "audio":
        tracks.append(track)
    else:
        tracks.insert(0, track)

    return track


def get_track(project, track_id):

    for track in ensure_tracks(project):

        if track["id"] == track_id:
            return track

    return None


def find_free_track(project, kind, start, length):

    end = start + length

    for track in ensure_tracks(project):

        if track["type"] != kind or track.get("auto_caption"):
            continue

        occupied = any(
            start < item["start"] + item["duration"]
            and end > item["start"]
            for item in track.get("items", [])
        )

        if not occupied:
            return track

    return add_track(project, kind)


def add_item(project, kind, start, length, **data):

    start = max(0, int(start))
    length = max(100, int(length))

    track = find_free_track(project, kind, start, length)

    item = {
        **data,
        "id": uuid4().hex,
        "type": kind,
        "start": start,
        "duration": length,
        "track": track["id"]
    }

    track["items"].append(item)

    return item


def get_item(project, item_id):

    for track in ensure_tracks(project):

        for item in track.get("items", []):

            if item["id"] == item_id:
                return item

    return None


def delete_item(project, item_id):

    tracks = ensure_tracks(project)

    for track in tracks:

        if "items" not in track:
            continue

        track["items"][:] = [
            item for item in track["items"]
            if item["id"] != item_id
        ]

    ensure_tracks(project)


def active_items(project, time, kind=None):

    result = []

    for track in ensure_tracks(project):

        if kind and track["type"] != kind:
            continue

        for item in track.get("items", []):

            if (
                item["start"] <= time
                < item["start"] + item["duration"]
            ):
                result.append(item)

    return result


def main_track_muted(project):
    """Audio mute on the main video track; does not hide its picture."""
    return any(t.get("type") == "video" and t.get("muted")
               for t in project.get("tracks", []))


def main_clip_audio_muted(project, clip):
    return bool(main_track_muted(project) or clip.get("muted") or clip.get("audio_extracted"))


def _fits(track, item, start):
    end = start + item["duration"]
    return not any(x["id"] != item["id"] and start < x["start"] + x["duration"]
                   and end > x["start"] for x in track.get("items", []))


def place_visual_item(project, item, start, target_id=None, before=True, source_track=None):
    """Place one floating visual clip at an explicit vertical layer position.

    Tracks remain homogeneous. Dropping on a different type or occupied
    interval inserts a separate layer beside the target, never deletes or
    truncates the other clip. A drop above all tracks inserts at the top.
    """
    kind = item["type"]
    if kind not in ("text", "overlay"):
        raise ValueError("Not a visual layer")
    start = max(0, int(start))
    tracks = ensure_tracks(project)
    old = next((t for t in tracks if any(x["id"] == item["id"] for x in t.get("items", []))), None)
    target = next((t for t in tracks if t["id"] == target_id and t["type"] in ("text", "overlay")), None)
    if target is not None and target["type"] == kind and bool(target.get("auto_caption")) == bool(item.get("auto_caption")) and _fits(target,item,start):
        destination = target
    else:
        position = (tracks.index(target) + (not before)) if target is not None else 0
        destination = {"id": uuid4().hex, "name": kind.upper(), "type": kind, "items": []}
        settings = old or source_track or {}
        for key in ("volume", "muted", "hidden"):
            if key in settings and (key!="hidden" or settings.get("type")!="video"):
                destination[key] = settings[key]
        if item.get("auto_caption"):
            destination["auto_caption"] = True
        tracks.insert(position, destination)
    if old is not None:
        old["items"].remove(item)
    item["start"], item["track"] = start, destination["id"]
    destination["items"].append(item)
    ensure_tracks(project)
    return item


def move_main_to_overlay(project, clip_id, start=None, target_id=None, before=True):
    """Lift a sequential main-track clip into a non-ripple overlay layer."""
    from copy import deepcopy
    from core.editing import clip_duration, clip_speed
    from core.media import media_kind
    from core.overlays import DEFAULT_OVERLAY_STYLE
    from core.audio_mix import audio_settings
    clips = project["clips"]
    index = next((i for i,c in enumerate(clips) if c["id"] == clip_id), None)
    if index is None:
        return None
    clip = clips[index]
    kind = media_kind(clip)
    if kind not in ("video", "image"):
        return None
    at = sum(clip_duration(c) for c in clips[:index])
    length = clip_duration(clip)
    item = deepcopy(clip)
    item.update(type="overlay", media_type=kind, start=at if start is None else max(0,int(start)),
                duration=length, source_in=int(clip["in"]), speed=clip_speed(clip),
                muted=main_clip_audio_muted(project,clip), audio=audio_settings(clip))
    item.pop("in",None); item.pop("out",None)
    # Main and overlay transforms use different position units (100 vs 200).
    style = {**DEFAULT_OVERLAY_STYLE, "scale":100, **clip.get("video",{})}
    for key in ("x","y"):
        style[key] = 2*style.get(key,0)
    item["style"] = style
    if item.get("keyframes",{}).get("video"):
        keyframes = deepcopy(item["keyframes"]["video"])
        for key in ("x","y"):
            for frame in keyframes.get(key,[]):
                frame["value"] *= 2
        item["keyframes"]["style"] = keyframes
    # The incoming transition refers to the OLD main-track cut, not an
    # adjacent overlay. Undo restores the original main-track transition.
    item.pop("incoming_transition",None)
    main_track = next((t for t in ensure_tracks(project) if t["type"]=="video"),None)
    clips.pop(index)
    place_visual_item(project,item,item["start"],target_id,before,source_track=main_track)
    return item


def resolve_audio_collisions(project, items):
    """A longer slowed audio clip may overlap its neighbours; use a new row."""
    for item in items:
        current = get_track(project,item["track"])
        if current is None or _fits(current,item,item["start"]):
            continue
        target = add_track(project,"audio")
        for key in ("muted","volume"):
            if key in current:
                target[key] = current[key]
        current["items"].remove(item)
        item["track"] = target["id"]
        target["items"].append(item)
