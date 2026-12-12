
from bisect import bisect_left
from dataclasses import dataclass


@dataclass
class Keyframe:
    time: float
    value: float
    easing: str = "linear"


class KeyframeTrack:

    EPSILON = 0.001

    def __init__(self):
        self.frames = []

    def index_at(self, t):
        for i, k in enumerate(self.frames):
            if abs(k.time - t) < self.EPSILON:
                return i
        return -1

    def add(self, t, value, easing="linear"):
        t = max(0.0, float(t))

        i = self.index_at(t)

        if i >= 0:
            self.frames[i].value = value
            self.frames[i].easing = easing
        else:
            self.frames.append(
                Keyframe(t, value, easing)
            )

        self.frames.sort(key=lambda k: k.time)

    def remove(self, t):
        i = self.index_at(t)

        if i >= 0:
            self.frames.pop(i)
            return True

        return False

    def has(self, t):
        return self.index_at(t) >= 0

    def previous(self, t):
        for k in reversed(self.frames):
            if k.time < t - self.EPSILON:
                return k.time
        return None

    def next(self, t):
        for k in self.frames:
            if k.time > t + self.EPSILON:
                return k.time
        return None

    def evaluate(self, t, default=0):

        if not self.frames:
            return default

        if t <= self.frames[0].time:
            return self.frames[0].value

        if t >= self.frames[-1].time:
            return self.frames[-1].value

        times = [k.time for k in self.frames]

        i = bisect_left(times, t)

        a = self.frames[i - 1]
        b = self.frames[i]

        duration = b.time - a.time

        if duration <= 0:
            return b.value

        f = (t - a.time) / duration

        if a.easing == "ease_in":
            f = f * f

        elif a.easing == "ease_out":
            f = 1 - (1 - f) ** 2

        elif a.easing == "ease_in_out":
            f = f * f * (3 - 2 * f)

        elif a.easing == "hold":
            f = 0

        return a.value + (b.value - a.value) * f
