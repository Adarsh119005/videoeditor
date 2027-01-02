from bisect import bisect_right


def get_keyframes(clip, group, key):

    return (
        clip.get("keyframes", {})
        .get(group, {})
        .get(key, [])
    )


def add_keyframe(clip, group, key, time, value):

    time = max(0, int(time))

    frames = (
        clip.setdefault("keyframes", {})
        .setdefault(group, {})
        .setdefault(key, [])
    )

    for frame in frames:

        if frame["time"] == time:
            frame["value"] = value
            return

    frames.append({
        "time": time,
        "value": value
    })

    frames.sort(key=lambda f: f["time"])


def remove_keyframe(clip, group, key, time):

    frames = get_keyframes(clip, group, key)

    frames[:] = [
        frame for frame in frames
        if frame["time"] != int(time)
    ]


def interpolate(clip, group, key, time, default=0):

    frames = get_keyframes(clip, group, key)

    if not frames:
        return default

    if time <= frames[0]["time"]:
        return frames[0]["value"]

    if time >= frames[-1]["time"]:
        return frames[-1]["value"]

    times = [f["time"] for f in frames]

    index = bisect_right(times, time)

    left = frames[index - 1]
    right = frames[index]

    progress = (
        (time - left["time"])
        / (right["time"] - left["time"])
    )

    return (
        left["value"]
        + (right["value"] - left["value"])
        * progress
    )


def evaluate_group(clip, group, time):

    settings = clip.get(group, {}).copy()

    animated = (
        clip.get("keyframes", {})
        .get(group, {})
    )

    for key in animated:

        settings[key] = interpolate(
            clip,
            group,
            key,
            time,
            settings.get(key, 0)
        )

    return settings


def keyframe_times(clip):

    times = set()

    for group in clip.get("keyframes", {}).values():

        for frames in group.values():

            for frame in frames:

                times.add(frame["time"])

    return sorted(times)

def constant_group(clip, group):
    """Return evaluated settings if the group never changes, else None.

    A single key, or identical keys, is static even when the saved slider
    value differs. Keep genuine animation and the original project intact.
    """
    settings = dict(clip.get(group, {}))
    for key, frames in clip.get("keyframes", {}).get(group, {}).items():
        if not frames:
            settings.setdefault(key, 0)
            continue
        value = frames[0]["value"]
        if any(frame["value"] != value for frame in frames[1:]):
            return None
        settings[key] = value
    return settings
