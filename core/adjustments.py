
DEFAULT_ADJUSTMENTS = {
    "temperature": 0,
    "tint": 0,
    "saturation": 0,
    "exposure": 0,
    "contrast": 0,
    "highlights": 0,
    "brilliance": 0,
    "sharpen": 0,
    "clarity": 0,
    "particles": 0,
    "fade": 0,
    "blur": 0,
    "vignette": 0
}

DEFAULT_VIDEO = {
    "scale": 100,
    "x": 0,
    "y": 0,
    "rotation": 0,
    "opacity": 100
}

DEFAULT_AUDIO = {
    "volume": 100,
    "fade_in": 0,
    "fade_out": 0
}


def ensure_settings(clip):

    defaults = {
        "adjustments": DEFAULT_ADJUSTMENTS,
        "video": DEFAULT_VIDEO,
        "audio": DEFAULT_AUDIO
    }

    for group, values in defaults.items():

        settings = clip.setdefault(group, {})

        for key, value in values.items():
            settings.setdefault(key, value)

    clip.setdefault("speed", 1.0)

    return clip
