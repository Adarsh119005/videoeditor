from PySide6.QtWidgets import (
    QWidget,
    QScrollArea,
    QSizePolicy,
    QFrame
)

from PySide6.QtCore import (
    Qt,
    Signal,
    QRectF,
    QRect,
    QSize,
    QPointF
)

from PySide6.QtGui import (
    QPainter,
    QColor,
    QPen,
    QPolygonF
)

from core.editing import duration
from core.keyframes import keyframe_times
from core.tracks import (
    ensure_tracks,
    TRACK_COLORS
)


HEADER_WIDTH = 80
RULER_HEIGHT = 32
TRACK_HEIGHT = 56


class Canvas(QWidget):

    seekRequested = Signal(int)
    editRequested = Signal(object)
    mediaDropped = Signal(int, int)
    overlayDropped = Signal(int, int)
    selected = Signal(str)
    layerSelected = Signal(str)
    layerEdited = Signal(object)

    def __init__(self, project):

        super().__init__()

        self.project = project
        self.t = 0
        self.pps = 60
        self.selection = ""
        self.drag = None

        self.setMinimumHeight(150)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)

    def tracks(self):

        return ensure_tracks(self.project)

    def total_duration(self):

        total = duration(self.project)

        for track in self.tracks():

            for item in track.get("items", []):

                total = max(
                    total,
                    item["start"] + item["duration"]
                )

        return total

    def content_height(self):

        return (
            RULER_HEIGHT
            + len(self.tracks()) * TRACK_HEIGHT
            + 10
        )

    def x(self, t):

        return HEADER_WIDTH + t * self.pps / 1000

    def time_at(self, x):

        return max(
            0,
            min(
                self.total_duration(),
                round(
                    (x - HEADER_WIDTH)
                    * 1000 / self.pps
                )
            )
        )

    def track_y(self, index):

        return RULER_HEIGHT + index * TRACK_HEIGHT

    def track_at(self, y):

        index = int(
            (y - RULER_HEIGHT) // TRACK_HEIGHT
        )

        tracks = self.tracks()

        if 0 <= index < len(tracks):
            return tracks[index]

        return None

    def clips(self):

        start = 0

        for i, clip in enumerate(
            self.project["clips"]
        ):

            end = start + clip["out"] - clip["in"]

            yield i, clip, start, end

            start = end

    def refresh(self):

        self.update()

    def set_time(self, t):

        old = int(self.x(self.t))

        self.t = t

        new = int(self.x(t))

        for x in (old, new):

            self.update(
                QRect(x - 7, 0, 15, self.height())
            )

    # ==========================
    # DRAW TIMELINE
    # ==========================

    def paintEvent(self, event):

        p = QPainter(self)

        p.fillRect(
            event.rect(),
            QColor("#171717")
        )

        r = event.rect()

        self.draw_ruler(p, r)

        for index, track in enumerate(self.tracks()):

            y = self.track_y(index)

            self.draw_track(p, track, y)

            if track["type"] == "video":

                for i, clip, start, end in self.clips():

                    self.draw_clip(
                        p,
                        r,
                        clip,
                        start,
                        end,
                        y,
                        "video"
                    )

            else:

                for item in track.get("items", []):

                    self.draw_clip(
                        p,
                        r,
                        item,
                        item["start"],
                        item["start"] + item["duration"],
                        y,
                        track["type"]
                    )

        # Drag indicator
        if self.drag and self.drag[0] != "seek":

            x = int(self.drag[-1])

            p.setPen(
                QPen(QColor("#FFFFFF"), 2)
            )

            p.drawLine(
                x,
                RULER_HEIGHT,
                x,
                self.height()
            )

        # Playhead
        x = int(self.x(self.t))

        p.setPen(
            QPen(QColor("#EBC451"), 2)
        )

        p.drawLine(
            x, 18, x, self.height()
        )

    def draw_ruler(self, p, r):

        step = next(
            (
                s for s in (
                    1, 2, 5, 10, 15, 30,
                    60, 120, 300, 600, 1800
                )
                if s * self.pps >= 65
            ),
            3600
        )

        first = max(
            0,
            int(
                (r.left() - HEADER_WIDTH)
                / self.pps / step
            ) * step
        )

        last = max(
            0,
            int(
                (r.right() - HEADER_WIDTH)
                / self.pps
            ) + step
        )

        p.setPen(QColor("#888888"))

        for s in range(first, last + 1, step):

            x = int(self.x(s * 1000))

            p.drawText(
                x + 3,
                14,
                f"{s // 60:02d}:{s % 60:02d}"
            )

            p.drawLine(x, 19, x, 27)

    def draw_track(self, p, track, y):

        p.fillRect(
            QRectF(
                0,
                y,
                self.width(),
                TRACK_HEIGHT - 6
            ),
            QColor("#202020")
        )

        p.fillRect(
            QRectF(
                0,
                y,
                HEADER_WIDTH,
                TRACK_HEIGHT - 6
            ),
            QColor("#252525")
        )

        label = track["name"]

        label = label.replace("OVERLAY", "OV")
        label = label.replace("TEXT", "TXT")

        p.setPen(QColor("#AAAAAA"))

        p.drawText(
            8,
            y + 28,
            label
        )

    def draw_clip(
        self,
        p,
        visible_rect,
        clip,
        start,
        end,
        y,
        kind
    ):

        rect = QRectF(
            self.x(start),
            y + 2,
            max(
                1,
                self.x(end) - self.x(start)
            ),
            TRACK_HEIGHT - 10
        )

        if not rect.intersects(
            QRectF(visible_rect)
        ):
            return

        selected = (
            clip["id"] == self.selection
        )

        color = TRACK_COLORS.get(
            kind,
            "#554626"
        )

        border = (
            "#EBC451"
            if selected
            else QColor(color).lighter(150)
        )

        p.setBrush(QColor(color))

        p.setPen(
            QPen(
                QColor(border),
                2 if selected else 1
            )
        )

        p.drawRoundedRect(rect, 3, 3)
        if selected:

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#EBC451"))

            # Left resize handle
            p.drawRoundedRect(
                QRectF(
                    rect.left(),
                    rect.top(),
                    5,
                    rect.height()
                ),
                2,
                2
            )

            # Right resize handle
            p.drawRoundedRect(
                QRectF(
                    rect.right() - 5,
                    rect.top(),
                    5,
                    rect.height()
                ),
                2,
                2
            )

        p.save()
        p.setClipRect(rect)

        p.setPen(QColor("#F1DDA0"))

        name = clip.get(
            "name",
            "Untitled"
        )

        if kind == "text":

            name = "T  " + clip.get(
                "text",
                name
            )

        p.drawText(
            rect.adjusted(7, 0, -7, -12),
            Qt.AlignVCenter,
            name
        )

        # Existing keyframes
        p.setPen(
            QPen(QColor("#171717"), 1)
        )

        p.setBrush(QColor("#EBC451"))

        for local_time in keyframe_times(clip):

            if not 0 <= local_time < end - start:
                continue

            kx = self.x(start + local_time)
            ky = y + 38
            size = 5

            diamond = QPolygonF([
                QPointF(kx, ky - size),
                QPointF(kx + size, ky),
                QPointF(kx, ky + size),
                QPointF(kx - size, ky)
            ])

            p.drawPolygon(diamond)

        p.restore()

    # ==========================
    # MOUSE SELECTION
    # ==========================

    def mousePressEvent(self, event):

        if event.button() != Qt.LeftButton:
            return

        x = event.position().x()
        y = event.position().y()

        track = self.track_at(y)

        if track and x >= HEADER_WIDTH:

            if track["type"] == "video":

                for i, clip, start, end in self.clips():

                    if self.x(start) <= x < self.x(end):

                        self.selection = clip["id"]

                        self.selected.emit(
                            self.selection
                        )

                        mode = self.drag_mode(
                            x, start, end
                        )

                        self.drag = (
                            mode, i, x, x
                        )

                        self.update()
                        return

            else:

                for item in track.get("items", []):

                    start = item["start"]

                    end = (
                        start + item["duration"]
                    )

                    if self.x(start) <= x < self.x(end):

                        self.selection = item["id"]

                        self.layerSelected.emit(
                            self.selection
                        )

                        mode = self.drag_mode(
                            x, start, end
                        )

                        self.drag = (
                            "layer_" + mode,
                            item["id"],
                            x,
                            x
                        )

                        self.update()
                        return

        self.selection = ""

        self.selected.emit("")

        self.drag = ("seek",)

        self.seekRequested.emit(
            self.time_at(x)
        )

        self.update()

    def drag_mode(self, x, start, end):

        edge = min(
            12,
            (self.x(end) - self.x(start)) / 3
        )

        if x - self.x(start) < edge:
            return "left"

        if self.x(end) - x < edge:
            return "right"

        return "move"

    def mouseMoveEvent(self, event):

        x = event.position().x()
        y = event.position().y()

        if self.drag:

            if self.drag[0] == "seek":

                self.seekRequested.emit(
                    self.time_at(x)
                )

            else:

                self.drag = (
                    *self.drag[:3],
                    x
                )

                self.update()

            return

        track = self.track_at(y)

        if not track:

            self.setCursor(Qt.ArrowCursor)
            return

        if track["type"] == "video":

            items = [
                (clip, start, end)
                for i, clip, start, end in self.clips()
            ]

        else:

            items = [
                (
                    item,
                    item["start"],
                    item["start"] + item["duration"]
                )
                for item in track.get("items", [])
            ]

        for item, start, end in items:

            if self.x(start) <= x < self.x(end):

                mode = self.drag_mode(
                    x, start, end
                )

                if mode in ("left", "right"):

                    self.setCursor(
                        Qt.SizeHorCursor
                    )

                else:

                    self.setCursor(
                        Qt.OpenHandCursor
                    )

                return

        self.setCursor(Qt.ArrowCursor)

    def mouseReleaseEvent(self, event):

        d = self.drag

        self.drag = None

        self.update()

        if not d or d[0] == "seek":
            return

        if abs(d[3] - d[2]) < 4:
            return

        delta = round(
            (d[3] - d[2])
            * 1000 / self.pps
        )

        change = (
            d[0],
            d[1],
            delta,
            self.time_at(d[3])
        )

        if d[0].startswith("layer_"):

            self.layerEdited.emit(change)

        else:

            self.editRequested.emit(change)

    # ==========================
    # MEDIA DRAG AND DROP
    # ==========================

    def dragEnterEvent(self, event):

        if event.mimeData().hasFormat(
            "application/x-editor-media"
        ):

            event.acceptProposedAction()

    def dragMoveEvent(self, event):

        self.dragEnterEvent(event)

    def dropEvent(self, event):

        mime = event.mimeData()

        if not mime.hasFormat(
            "application/x-editor-media"
        ):
            return

        index = int(
            bytes(
                mime.data(
                    "application/x-editor-media"
                )
            ).decode()
        )

        t = self.time_at(
            event.position().x()
        )

        track = self.track_at(
            event.position().y()
        )

        if (
            event.position().y() < RULER_HEIGHT
            or (
                track
                and track["type"] in (
                    "overlay", "text"
                )
            )
        ):

            self.overlayDropped.emit(index, t)

        else:

            self.mediaDropped.emit(index, t)

        event.acceptProposedAction()


# ==========================
# SCROLLABLE TIMELINE
# ==========================

class Timeline(QScrollArea):

    def __init__(self, project):

        super().__init__()

        self.canvas = Canvas(project)

        self.setWidgetResizable(False)

        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )

        self.setSizeAdjustPolicy(
            QScrollArea.SizeAdjustPolicy.AdjustIgnored
        )

        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding
        )

        self.setMinimumWidth(0)
        self.setMinimumHeight(230)

        self.setFrameShape(
            QFrame.Shape.NoFrame
        )

        self.setWidget(self.canvas)

        self.seekRequested = self.canvas.seekRequested

        self.editRequested = self.canvas.editRequested

        self.mediaDropped = self.canvas.mediaDropped

        self.overlayDropped = self.canvas.overlayDropped

        self.selected = self.canvas.selected

        self.layerSelected = self.canvas.layerSelected

        self.layerEdited = self.canvas.layerEdited

        self.refresh()

    def sizeHint(self):

        return QSize(600, 180)

    def minimumSizeHint(self):

        return QSize(0, 170)

    def resizeEvent(self, event):

        super().resizeEvent(event)

        self.resize_canvas()

    def resize_canvas(self):

        content_width = int(
            self.canvas.x(
                self.canvas.total_duration()
            ) + 200
        )

        width = max(
            self.viewport().width(),
            content_width
        )

        height = max(
            150,
            self.viewport().height(),
            self.canvas.content_height()
        )

        self.canvas.setMinimumWidth(0)

        self.canvas.resize(width, height)

    def set_time(self, t):

        self.canvas.set_time(t)

    def refresh(self):

        self.resize_canvas()

        self.canvas.update()

    def set_zoom(self, value):

        self.canvas.pps = value

        self.refresh()