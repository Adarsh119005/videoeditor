"""The editing data: clips on tracks, and the operations on them (no UI code here)."""
import dataclasses
import itertools
from dataclasses import dataclass, field
import copy
from core.keyframes import KeyframeTrack

# top to bottom on the timeline
TRACKS = ["OV1", "V1", "A1", "A2"]   # OV1 = image overlays, V1 = video, A1 = video's audio, A2 = music
RIPPLE_TRACKS = ("V1", "A1") 

_ids = itertools.count(1)
MIN_PIECE = 0.05  # seconds; no clip may get shorter than this


@dataclass
class Clip:
    kind: str            # "video" | "audio" | "image"
    path: str
    name: str
    track: str
    start: float         # where the clip begins on the timeline (seconds)
    src_in: float        # first second of the source file that is used
    src_out: float       # last second of the source file that is used
    link: int = 0        # clips sharing a link (a video and its audio) move / split / delete together
    src_len: float = 0.0 # full length of the source file (0 = unlimited, used for images)
    muted: bool = False
    # overlay settings (images only)
    scale: int = 40      # % of the video frame width
    x: int = 0           # % offset from the centre
    y: int = 0
    opacity: int = 100
    id: int = field(default_factory=lambda: next(_ids))
    properties: dict = field(default_factory=dict)
    keyframes: dict = field(default_factory=dict)

    @property
    def duration(self):
        return self.src_out - self.src_in

    @property
    def end(self):
        return self.start + self.duration

    
    def get_keyframe_track(self, name):
        if name not in self.keyframes:
            self.keyframes[name] = KeyframeTrack()

        return self.keyframes[name]


    def add_keyframe(self, name, t, value):
        self.get_keyframe_track(name).add(t, value)


    def remove_keyframe(self, name, t):
        track = self.keyframes.get(name)

        if track:
            return track.remove(t)

        return False


    def has_keyframe(self, name, t):
        track = self.keyframes.get(name)

        return track.has(t) if track else False


    def animated_value(self, name, t, default=0):
        base = self.properties.get(name, default)

        track = self.keyframes.get(name)

        if track:
            return track.evaluate(t, base)

        return base


    def keyframe_times(self):
        return sorted({
            k.time
            for track in self.keyframes.values()
            for k in track.frames
        })



class Project:
    def __init__(self):
        self.clips = []
        self.ov_count = 1
        self.track_muted = {t: False for t in TRACKS}

    def order(self):
        """Track rows top to bottom."""
        return [f"OV{i}" for i in range(self.ov_count, 0, -1)] + ["V1", "A1", "A2"]

    def add_overlay_track(self):
        self.ov_count += 1
        self.track_muted[f"OV{self.ov_count}"] = False
        return self.ov_count

    def move_free(self, clip, new_start):
        """Move without clamping against neighbours (used for drag-and-insert)."""
        delta = max(0.0, new_start) - clip.start
        for c in self.group(clip):
            c.start += delta

    # ---------- queries ----------
    def total_duration(self):
        return max((c.end for c in self.clips), default=0.0)

    def clips_on(self, track):
        return sorted((c for c in self.clips if c.track == track), key=lambda c: c.start)

    def clip_at(self, track, t):

        active = None

        for c in self.clips:

            if c.track != track:
                continue

            if c.start <= t < c.end:

                if active is None or c.start < active.start:
                    active = c

        return active

    def get(self, clip_id):
        return next((c for c in self.clips if c.id == clip_id), None)

    def group(self, clip):
        """The clip plus everything linked to it."""
        if not clip.link:
            return [clip]
        return [c for c in self.clips if c.link == clip.link]

    # ---------- adding ----------
    def free_start(self, track, start, duration):
        """First free spot on a track at or after `start`."""
        moved = True
        while moved:
            moved = False
            for c in self.clips_on(track):
                if start < c.end - 1e-6 and start + duration > c.start + 1e-6:
                    start = c.end
                    moved = True
        return start

    def delete(self, clip, ripple=True):
        grp = self.group(clip)
        ids = {c.id for c in grp}
        main = [c for c in grp if c.track in RIPPLE_TRACKS]
        self.clips = [c for c in self.clips if c.id not in ids]
        if not ripple or not main:
            return
        start = min(c.start for c in main)
        end = max(c.end for c in main)
        dur = end - start
        tracks = {c.track for c in main}
        for c in self.clips:
            if c.track in tracks and c.start >= end - 1e-6:
                c.start -= dur            # pull later clips left to fill the hole
    def add_video(self, path, name, duration):
        """Video goes at the end of V1, its audio on A1 (linked)."""
        start = max((c.end for c in self.clips_on("V1")), default=0.0)
        link = next(_ids)
        v = Clip("video", path, name, "V1", start, 0.0, duration, link=link, src_len=duration)
        a = Clip("audio", path, name, "A1", start, 0.0, duration, link=link, src_len=duration)
        self.clips += [v, a]
        return v, a

    def add_audio(self, path, name, duration, at):
        start = self.free_start("A2", at, duration)
        c = Clip("audio", path, name, "A2", start, 0.0, duration, src_len=duration)
        self.clips.append(c)
        return c

    def add_image(self, path, name, duration, at, track="OV1"):
        start = self.free_start(track, at, duration)
        c = Clip("image", path, name, track, start, 0.0, duration)
        self.clips.append(c)
        return c

    # ---------- editing ----------
    def split(self, t, clip=None, track=None):
        """Cut at time t. Nothing is removed. Returns the list of new right-hand pieces."""
        if clip is not None:
            targets = self.group(clip)
        elif track is not None:
            c = self.clip_at(track, t)
            targets = self.group(c) if c else []
        else:
            targets = [c for c in self.clips if c.start < t < c.end]

        new_links = {}
        pieces = []
        for c in list(targets):
            if not (c.start + MIN_PIECE < t < c.end - MIN_PIECE):
                continue
            cut = c.src_in + (t - c.start)
            link = 0
            if c.link:
                link = new_links.setdefault(c.link, next(_ids))
            right = dataclasses.replace(
                c,
                id=next(_ids),
                start=t,
                src_in=cut,
                link=link,
                properties=copy.deepcopy(c.properties),
                keyframes=copy.deepcopy(c.keyframes)
            )
            c.src_out = cut
            self.clips.append(right)
            pieces.append(right)
        return pieces

    def trim_left(self, clip, t):
        """Remove everything before t."""
        done = False
        for c in self.group(clip):
            if c.start < t < c.end - MIN_PIECE:
                c.src_in += t - c.start
                c.start = t
                done = True
        return done

    def trim_right(self, clip, t):
        """Remove everything after t."""
        done = False
        for c in self.group(clip):
            if c.start + MIN_PIECE < t < c.end:
                c.src_out = c.src_in + (t - c.start)
                done = True
        return done

    def delete(self, clip):
        ids = {c.id for c in self.group(clip)}
        self.clips = [c for c in self.clips if c.id not in ids]

    def toggle_clip_mute(self, clip):
        state = not clip.muted
        for c in self.group(clip):
            c.muted = state
        return state

    def move(self, clip, new_start):
        """Move a clip (and its linked clips). It cannot overlap neighbours (except overlays)."""
        grp = self.group(clip)
        new_start = max(0.0, new_start)
        if not clip.track.startswith("OV"):
            ids = {c.id for c in grp}
            others = [c for c in self.clips_on(clip.track) if c.id not in ids]
            prev_end = max((c.end for c in others if c.end <= clip.start + 1e-6), default=0.0)
            next_start = min((c.start for c in others if c.start >= clip.end - 1e-6),
                             default=float("inf"))
            new_start = max(new_start, prev_end)
            new_start = min(new_start, next_start - clip.duration)
        delta = new_start - clip.start
        for c in grp:
            c.start += delta

    def resize(self, clip, edge, t):
        """Drag the "left" or "right" edge of a clip to timeline time t.

        Video / audio: shrinking hides footage, stretching brings it back, but never
        beyond the start or end of the original file. Images can be any length.
        Clips on the same track can't be pushed over their neighbours (overlays excepted).
        """
        grp = self.group(clip)
        ids = {c.id for c in grp}
        if clip.track.startswith("OV"):
            others = []
        else:
            others = [c for c in self.clips_on(clip.track) if c.id not in ids]

        if edge == "left":
            lo = max((c.end for c in others if c.end <= clip.start + 1e-6), default=0.0)
            if clip.src_len:                       # can't reveal footage before the file starts
                lo = max(lo, clip.start - clip.src_in)
            hi = clip.end - MIN_PIECE
            new_start = max(lo, min(t, hi))
            delta = new_start - clip.start
            for c in grp:
                if c.src_len:
                    c.src_in += delta              # video/audio: reveal or hide the beginning
                else:
                    c.src_out -= delta             # image: just longer / shorter
                c.start += delta
        else:
            lo = clip.start + MIN_PIECE
            hi = min((c.start for c in others if c.start >= clip.end - 1e-6),
                     default=float("inf"))
            if clip.src_len:                       # can't reveal footage after the file ends
                hi = min(hi, clip.start + (clip.src_len - clip.src_in))
            new_end = max(lo, min(t, hi))
            for c in grp:
                c.src_out = c.src_in + (new_end - c.start)
