import math
from PySide6.QtWidgets import QWidget, QScrollArea, QHBoxLayout, QFrame, QVBoxLayout
from PySide6.QtCore import Qt, Signal, QRectF, QPointF, QRect
from PySide6.QtGui import QPainter, QColor, QPen, QPolygonF, QPainterPath
from utils import fmt
from widgets.thumbs import ThumbCache  

ORDER = ["OV1", "V1", "A1", "A2"]
LABELS = {"OV1": "Overlay", "V1": "Video", "A1": "Audio", "A2": "Music"}
COLORS = {
    "OV1": QColor(214, 140, 40),
    "V1": QColor(59, 111, 212),
    "A1": QColor(47, 158, 107),
    "A2": QColor(150, 90, 200),
}
RULER_H = 26
TRACK_H = 56
GAP = 4
PAD = 10
EDGE = 7        # pixels: grab zone at the left / right end of a clip   

def total_h():
    return RULER_H + GAP + len(ORDER) * (TRACK_H + GAP)

def row_y(track):
    return RULER_H + GAP + ORDER.index(track) * (TRACK_H + GAP)

def color_of(track):
    return COLORS.get(track, COLORS["OV1"])

def label_of(track):
    return LABELS.get(track, "Overlay")


class TrackHeaders(QWidget):
    """Left column: track names + hide/mute buttons. Click a name to select the track."""
    trackToggled = Signal(str)
    trackSelected = Signal(str)
    W = 96

    def __init__(self, project):
        super().__init__()
        self.project = project
        self.selected = None
        self.setFixedSize(self.W, total_h())

    def relayout(self): 
            self.setFixedSize(self.W, total_h()); 
            self.update()

    def btn_rect(self, track):
        return QRectF(self.W - 30, row_y(track) + (TRACK_H - 22) / 2, 22, 22)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(27, 28, 31))
        for track in ORDER:
            y = row_y(track)
            bg = QColor(70, 76, 92) if track == self.selected else QColor(45, 46, 51)
            p.fillRect(QRectF(0, y, self.W - 2, TRACK_H), bg)
            p.fillRect(QRectF(0, y, 4, TRACK_H), color_of(track))
            p.setPen(QColor(215, 217, 221))
            p.drawText(QRectF(12, y, self.W - 44, TRACK_H), Qt.AlignVCenter | Qt.AlignLeft,
                       f"{track}\n{label_of(track)}")
            off = self.project.track_muted[track]
            btn = self.btn_rect(track)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(200, 60, 60) if off else QColor(65, 68, 75))
            p.drawRoundedRect(btn, 4, 4)
            p.setPen(QColor(255, 255, 255))
            p.drawText(btn, Qt.AlignCenter, "H" if (track.startswith("OV") or track == "V1") else "M")

    def mousePressEvent(self, e):
        pos = e.position()
        for track in ORDER:
            if self.btn_rect(track).contains(pos):
                self.trackToggled.emit(track)
                return
            if QRectF(0, row_y(track), self.W, TRACK_H).contains(pos):
                self.trackSelected.emit(track)
                return


class TimelineCanvas(QWidget):
    seekRequested = Signal(float)
    clipSelected = Signal(object)     # Clip or None
    trackSelected = Signal(str)
    clipsChanged = Signal()  
    mediaDropped = Signal(str, float, str)     # path, time, track  (replaces the old 2-arg one)
    zoomRequested = Signal(float, float)      # wheel steps, x position

    def __init__(self, project):
        super().__init__()
        self.project = project
        self.pps = 40.0               # pixels per second (zoom)
        self.time = 0.0
        self.selected_id = None
        self.selected_track = None
        self.mode = None
        self.drag_clip = None
        self.press_x = 0.0
        self.orig_start = 0.0
        self.moved = False
        self.fps = 30
        self.edge = None              # "left" / "right" while resizing a clip
        self.setMouseTracking(True)
        self.setFixedHeight(total_h())
        self.insert_mode = True
        self.thumbs = ThumbCache()
        self.thumbs.ready.connect(self.update)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        t = self.x2t(e.position().x())
        track = self._track_at_y(e.position().y())
        for u in e.mimeData().urls():
            if u.isLocalFile():
                self.mediaDropped.emit(u.toLocalFile(), t, track)
        e.acceptProposedAction()
    # ----- geometry -----
    def t2x(self, t):
        return PAD + t * self.pps

    def x2t(self, x):
        return max(0.0, (x - PAD) / self.pps)

    def clip_rect(self, c):
        return QRectF(self.t2x(c.start), row_y(c.track) + 3, c.duration * self.pps, TRACK_H - 6)

    def fit_width(self, viewport_w):
        content = int(self.t2x(self.project.total_duration() + 20))
        self.setFixedWidth(max(viewport_w, content))

    def set_time(self, t):

        old = int(self.t2x(self.time))

        self.time = t

        new = int(self.t2x(t))

        if old == new:
            return

        self.update(
            QRect(old - 8, 0, 16, self.height())
        )

        self.update(
            QRect(new - 8, 0, 16, self.height())
        )


    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.zoomRequested.emit(e.angleDelta().y() / 120.0, e.position().x())
            e.accept()
        else:
            e.ignore()

    def _track_at_y(self, y):
        for track in ORDER:
            if row_y(track) <= y <= row_y(track) + TRACK_H:
                return track
        return ""

    # ----- drawing -----
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = ev.rect()
        pj = self.project
        p.fillRect(r, QColor(27, 28, 31))
        p.fillRect(QRectF(r.left(), 0, r.width(), RULER_H), QColor(33, 34, 38))

        for track in ORDER:
            y = row_y(track)
            bg = QColor(52, 56, 66) if track == self.selected_track else QColor(34, 35, 39)
            p.fillRect(QRectF(r.left(), y, r.width(), TRACK_H), bg)

        for c in pj.clips:
            rect = self.clip_rect(c)
            if rect.right() < r.left() or rect.left() > r.right():
                continue
            p.setPen(Qt.NoPen)
            p.setBrush(color_of(c.track))
            p.drawRoundedRect(rect, 5, 5)

            is_film = c.kind == "video" and c.track == "V1"
            if is_film:
                p.save()

                path = QPainterPath()
                path.addRoundedRect(rect, 5, 5)
                p.setClipPath(path)

                th = rect.height()
                tw = th * 16 / 9

                # Calculate only visible thumbnail positions
                first = max(
                    0,
                    int((r.left() - rect.left()) / tw)
                )

                last = min(
                    math.ceil(rect.width() / tw),
                    math.ceil((r.right() - rect.left()) / tw) + 1
                )

                for i in range(first, last):
                    x = rect.left() + i * tw

                    src_t = (
                        c.src_in
                        + (x - rect.left()) / self.pps
                    )

                    img = self.thumbs.frame_at(c.path, src_t)

                    if img is not None:
                        p.drawImage(
                            QRectF(x, rect.top(), tw, th),
                            img
                        )

                p.restore()

                p.setPen(Qt.NoPen)
                p.setBrush(QColor(0, 0, 0, 150))

                p.drawRect(
                    QRectF(
                        rect.left(),
                        rect.top(),
                        rect.width(),
                        15
                    )
                )

            if c.id == self.selected_id:
                p.setPen(QPen(QColor(255, 255, 255), 2))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 5, 5)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255))
                for hx in (rect.left() + 2, rect.right() - 6):      # drag handles
                    p.drawRoundedRect(QRectF(hx, rect.top() + 8, 4, rect.height() - 16), 2, 2)

            label = c.name + ("   (muted)" if c.muted and c.kind != "image" else "")
            p.setPen(QColor(255, 255, 255, 235))
            align = (Qt.AlignTop if is_film else Qt.AlignVCenter) | Qt.AlignLeft
            p.drawText(rect.adjusted(8, 0, -4, 0), align,
                    p.fontMetrics().elidedText(label, Qt.ElideRight, max(0, int(rect.width() - 12))))
            for kt in c.keyframe_times():

                if not c.src_in <= kt < c.src_out:
                    continue

                timeline_t = c.start + kt - c.src_in

                kx = self.t2x(timeline_t)

                if not r.left() - 8 <= kx <= r.right() + 8:
                    continue

                ky = rect.bottom() - 10

                d = 5

                diamond = QPolygonF([
                    QPointF(kx, ky - d),
                    QPointF(kx + d, ky),
                    QPointF(kx, ky + d),
                    QPointF(kx - d, ky)
                ])

                p.setPen(QPen(QColor(25, 25, 25), 1))
                p.setBrush(QColor(255, 210, 65))
                p.drawPolygon(diamond)

        for track in ORDER:           # hidden / muted tracks look dimmed
            if pj.track_muted[track]:
                p.fillRect(QRectF(r.left(), row_y(track), r.width(), TRACK_H), QColor(0, 0, 0, 130))

        # ruler
        # ruler: seconds, then frames when zoomed in
        fps = max(1, int(round(self.fps)))
        pps = self.pps
        steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600]
        step = next((s for s in steps if s * pps >= 70), steps[-1])
        show_frames = pps / fps >= 5
        k = next((n for n in (1, 2, 5, 10, 15) if n * pps / fps >= 30), fps)
        normal = p.font()
        small = p.font()
        small.setPixelSize(9)
        s0 = max(0, int(self.x2t(r.left())) - 1)
        s1 = int(self.x2t(r.right() + 80)) + 1
        for s in range(s0, s1 + 1):
            x = self.t2x(s)
            p.setPen(QColor(170, 174, 180))
            if s % step == 0:
                p.drawLine(QPointF(x, RULER_H - 10), QPointF(x, RULER_H - 1))
                p.drawText(QPointF(x + 3, RULER_H - 12), fmt(s))
            else:
                p.drawLine(QPointF(x, RULER_H - 5), QPointF(x, RULER_H - 1))
            if show_frames:
                p.setFont(small)
                p.setPen(QColor(120, 125, 132))
                for f in range(1, fps):
                    fx = self.t2x(s + f / fps)
                    if f % k == 0:
                        p.drawLine(QPointF(fx, RULER_H - 7), QPointF(fx, RULER_H - 1))
                        p.drawText(QPointF(fx + 2, RULER_H - 9), f"{f}f")
                    else:
                        p.drawLine(QPointF(fx, RULER_H - 3), QPointF(fx, RULER_H - 1))
                p.setFont(normal)

        # playhead
        red = QColor(255, 70, 70)
        px = self.t2x(self.time)
        p.setPen(QPen(red, 2))
        p.drawLine(QPointF(px, 8), QPointF(px, self.height()))
        p.setPen(Qt.NoPen)
        p.setBrush(red)
        p.drawPolygon(QPolygonF([QPointF(px - 6, 0), QPointF(px + 6, 0), QPointF(px, 10)]))

    # ----- mouse -----
    def _hit(self, pos):
        """Returns (clip, track, edge). edge is "left", "right" or None (clip body)."""
        for track in ORDER:
            y = row_y(track)
            if not (y <= pos.y() <= y + TRACK_H):
                continue
            best = None
            for c in reversed(self.project.clips):
                if c.track != track:
                    continue
                r = self.clip_rect(c)
                dl, dr = abs(pos.x() - r.left()), abs(pos.x() - r.right())
                if dl <= EDGE and dl <= dr:
                    cand = (dl, c, "left")
                elif dr <= EDGE:
                    cand = (dr, c, "right")
                elif r.left() < pos.x() < r.right():
                    cand = (EDGE + 1, c, None)       # body: lower priority than an edge
                else:
                    continue
                if best is None or cand[0] < best[0]:
                    best = cand
            if best:
                return best[1], track, best[2]
            return None, track, None
        return None, None, None

    def _snap_time(self, t, ignore_ids):
        """Snap a time to the playhead / start / other clips' edges when close."""
        pts = [0.0, self.time]
        for c in self.project.clips:
            if c.id not in ignore_ids:
                pts += [c.start, c.end]
        thr = 8 / self.pps
        near = [p for p in pts if abs(p - t) < thr]
        return min(near, key=lambda p: abs(p - t)) if near else t

    def _snap(self, clip, new_start):
        ids = {c.id for c in self.project.group(clip)}
        a = self._snap_time(new_start, ids)
        b = self._snap_time(new_start + clip.duration, ids) - clip.duration
        return a if abs(a - new_start) <= abs(b - new_start) else b

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        pos = e.position()
        if pos.y() < RULER_H:
            self.mode = "seek"
            self.seekRequested.emit(self.x2t(pos.x()))
            return
        clip, track, edge = self._hit(pos)
        self.selected_track = track
        if track:
            self.trackSelected.emit(track)
        if clip:
            self.selected_id = clip.id
            self.drag_clip = clip
            self.moved = False
            self.clipSelected.emit(clip)
            if edge:                                   # drag an edge: trim / extend
                self.mode = "resize"
                self.edge = edge
            else:                                      # drag the body: move
                self.mode = "drag"
                self.press_x = pos.x()
                self.orig_start = clip.start
                self.seekRequested.emit(self.x2t(pos.x()))   # also puts the playhead here
        else:
            self.selected_id = None
            self.mode = "seek"
            self.clipSelected.emit(None)
            self.seekRequested.emit(self.x2t(pos.x()))
        self.update()

    def mouseMoveEvent(self, e):
        x = e.position().x()
        if self.mode == "seek":
            self.seekRequested.emit(self.x2t(x))
        elif self.mode == "resize" and self.drag_clip:
            c = self.drag_clip
            ids = {g.id for g in self.project.group(c)}
            t = self._snap_time(self.x2t(x), ids)
            self.project.resize(c, self.edge, t)
            self.moved = True
            # show the frame at the edge you are dragging
            self.seekRequested.emit(c.start if self.edge == "left" else max(c.start, c.end - 0.04))
            self.update()
        elif self.mode == "drag" and self.drag_clip:
            dx = x - self.press_x
            if abs(dx) > 3:
                self.moved = True
            if self.moved:
                new = self._snap(self.drag_clip, self.orig_start + dx / self.pps)
                if self.insert_mode:
                    self.project.move_free(self.drag_clip, new)
                else:
                    self.project.move(self.drag_clip, new)
                if self.drag_clip.kind == "image":          # drag overlays between overlay tracks
                    tr = self._track_at_y(e.position().y())
                    if tr.startswith("OV"):
                        self.drag_clip.track = tr
                self.update()
        else:                                          # hovering: resize cursor near clip edges
            _, _, edge = self._hit(e.position())
            self.setCursor(Qt.SizeHorCursor if edge else Qt.ArrowCursor)

    def mouseReleaseEvent(self, e):
        if self.mode == "drag" and self.moved and self.insert_mode and self.drag_clip:
            self._insert_drop(self.drag_clip)
        if self.mode in ("drag", "resize") and self.moved:
            self.clipsChanged.emit()
        self.mode = None
        self.edge = None
        self.drag_clip = None
        self.update()

    def _insert_drop(self, clip):
        pj = self.project
        if clip.track.startswith("OV"):
            return                                   # overlays may overlap freely
        group = pj.group(clip)
        gids = {g.id for g in group}
        dur = clip.duration
        others = sorted((c for c in pj.clips if c.track == clip.track and c.id not in gids),
                        key=lambda c: c.start)
        if not any(c.start < clip.end - 1e-6 and clip.start < c.end - 1e-6 for c in others):
            return
        mid = clip.start + dur / 2
        point = clip.start
        for c in others:
            if mid < c.start + c.duration / 2:
                point = c.start
                break
            point = c.end
        tracks = {g.track for g in group}
        for c in pj.clips:
            if c.id not in gids and c.track in tracks and c.start >= point - 1e-6:
                c.start += dur
        pj.move_free(clip, point)


class TimelineView(QWidget):
    """Track headers on the left + a horizontally scrolling canvas."""
    seekRequested = Signal(float)
    clipSelected = Signal(object)
    trackSelected = Signal(str)
    trackToggled = Signal(str)
    clipsChanged = Signal()
    mediaDropped = Signal(str, float, str)
    zoomChanged = Signal(int)

    def __init__(self, project):
        super().__init__()
        self.project = project
        ORDER[:] = project.order()
        self.headers = TrackHeaders(project)
        self.canvas = TimelineCanvas(project)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.canvas)
        self.scroll.setWidgetResizable(False)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        body = QWidget()
        bl = QHBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        bl.addWidget(self.headers, 0, Qt.AlignTop)
        bl.addWidget(self.scroll, 1)
        self.vscroll = QScrollArea()                 # scrolls up/down when there are many tracks
        self.vscroll.setWidgetResizable(True)
        self.vscroll.setFrameShape(QFrame.NoFrame)
        self.vscroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.vscroll.setWidget(body)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.vscroll)
        self.setMinimumHeight(150)
        self.relayout()

        self.canvas.seekRequested.connect(self.seekRequested)
        self.canvas.clipSelected.connect(self.clipSelected)
        self.canvas.clipsChanged.connect(self.clipsChanged)
        self.canvas.mediaDropped.connect(self.mediaDropped)
        self.canvas.zoomRequested.connect(self.zoom_at)
        self.canvas.trackSelected.connect(self._set_track)
        self.headers.trackSelected.connect(self._set_track)
        self.headers.trackSelected.connect(self.trackSelected)
        self.canvas.trackSelected.connect(self.trackSelected)
        self.headers.trackToggled.connect(self.trackToggled)

    def _set_track(self, track):
        self.canvas.selected_track = track
        self.headers.selected = track
        self.headers.update()
        self.canvas.update()

    # ----- API used by the main window -----
    def selected_clip(self):
        return self.project.get(self.canvas.selected_id)

    def selected_track(self):
        return self.canvas.selected_track

    def select_clip(self, clip):
        self.canvas.selected_id = clip.id if clip else None
        if clip:
            self._set_track(clip.track)
        self.canvas.update()
    
    def relayout(self):
        self.scroll.setFixedHeight(total_h() + 16)
        self.canvas.setFixedHeight(total_h())
        self.headers.relayout()

    def add_overlay_track(self):
        n = self.project.add_overlay_track()
        ORDER[:] = self.project.order()
        self.relayout()
        self.refresh()
        return n

    def zoom_at(self, steps, x):
        """Ctrl+wheel: zoom around the mouse position."""
        old = self.canvas.pps
        new = max(8.0, min(1200.0, old * (1.2 ** steps)))
        if abs(new - old) < 1e-6:
            return
        t = self.canvas.x2t(x)
        vx = x - self.scroll.horizontalScrollBar().value()
        self.canvas.pps = new
        self.refresh()
        self.scroll.horizontalScrollBar().setValue(int(self.canvas.t2x(t) - vx))
        self.zoomChanged.emit(int(new))

    def set_time(self, t, follow=False):
        self.canvas.set_time(t)

        if not follow:
            return

        bar = self.scroll.horizontalScrollBar()

        x = int(self.canvas.t2x(t))
        left = bar.value()
        width = self.scroll.viewport().width()
        right = left + width

        if x >= right - 80 or x < left:
            bar.setValue(max(0, x - 80))

    def set_zoom(self, pps):
        center = self.canvas.time
        self.canvas.pps = float(pps)
        self.refresh()
        self.scroll.horizontalScrollBar().setValue(int(self.canvas.t2x(center) - self.scroll.viewport().width() / 2))

    def refresh(self):
        self.canvas.fit_width(self.scroll.viewport().width())
        self.canvas.update()
        self.headers.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.refresh()
