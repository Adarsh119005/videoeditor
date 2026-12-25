from uuid import uuid4

from core.tracks import add_track, ensure_tracks, normalize_text_track
from core.text import DEFAULT_TEXT_STYLE


CAPTION_TEMPLATES = {

    "Highlight": {
        "color": "#FFFFFF",
        "active_color": "#FFE135",
        "caption_animation": "highlight"
    },

    "Pop": {
        "color": "#FFFFFF",
        "active_color": "#FFFFFF",
        "caption_animation": "pop"
    },

    "Neon": {
        "color": "#FFFFFF",
        "active_color": "#FF44CC",
        "caption_animation": "highlight"
    },

    "Karaoke": {
        "color": "#FFFFFF",
        "active_color": "#55FF77",
        "caption_animation": "karaoke"
    },

    "Minimal": {
        "color": "#FFFFFF",
        "active_color": "#FFFFFF",
        "caption_animation": "none"
    }
}


def group_words(words, maximum=3):

    groups = []
    current = []

    maximum = max(1, int(maximum))

    for word in words:

        if current:

            gap = (
                word["start"]
                - current[-1]["end"]
            )

            length = (
                word["end"]
                - current[0]["start"]
            )

            if (
                len(current) >= maximum
                or gap > 600
                or length > 3500
            ):

                groups.append(current)
                current = []

        current.append(word.copy())

        if word["text"].endswith(
            (".", "?", "!", "।")
        ):

            groups.append(current)
            current = []

    if current:
        groups.append(current)

    return groups


def create_captions(
    project,
    words,
    maximum=3,
    template="Highlight",
    source_id=None,
    font=None
):

    groups = group_words(words, maximum)

    if not groups:
        return []

    tracks = ensure_tracks(project)

    # Replace only captions previously generated for this source clip.
    if source_id is not None:
        for existing in tracks:
            if "items" in existing:
                existing["items"][:] = [item for item in existing["items"]
                    if not (item.get("auto_caption") and item.get("caption_source_id") == source_id)]
        ensure_tracks(project)

    # Reuse existing text track architecture
    track = add_track(project, "text")

    track["name"] = "CAPTIONS"
    track["auto_caption"] = True

    style = DEFAULT_TEXT_STYLE.copy()

    style.update({
        "font": str(font or "Arial"),
        "size": 36,
        "bold": True,
        "scale": 100,
        "x": 0,
        "y": 65,
        "rotation": 0,
        "opacity": 100,
        "stroke_color": "#000000",
        "stroke_width": 3
    })

    style.update(
        CAPTION_TEMPLATES.get(
            template,
            CAPTION_TEMPLATES["Highlight"]
        )
    )

    items = []

    for group in groups:

        start = group[0]["start"]
        end = max(word["end"] for word in group)

        text = " ".join(
            word["text"]
            for word in group
        )

        item = {
            "id": uuid4().hex,
            "type": "text",
            "auto_caption": True,
            "caption_source_id": source_id,

            "track": track["id"],

            "name": text,
            "text": text,

            "start": start,
            "duration": max(100, end - start),

            "style": style.copy(),

            "words": [
                {
                    "text": word["text"],
                    "start": word["start"] - start,
                    "end": word["end"] - start
                }
                for word in group
            ]
        }

        track["items"].append(item)
        items.append(item)

    normalize_text_track(track)
    return items