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
