from PySide6.QtWidgets import (
    QWidget,
    QScrollArea,
    QSizePolicy,
    QFrame,
    QToolButton,
    QStyle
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

from core.editing import duration,clip_duration,clip_speed
from widgets.timeline_media import TimelineMedia, WAVE_BIN_MS, WAVE_CHUNK_MS
from core.media import media_kind
from core.edit_tools import all_beats, beat_times
from core import manual_fx as mfx
from core.keyframes import keyframe_times
from core.tracks import (
    ensure_tracks,
    TRACK_COLORS
)


HEADER_WIDTH = 116
RULER_HEIGHT = 32
TRACK_HEIGHT = 64
THUMB_TILE = 64
TITLE_HEIGHT = 16


class Canvas(QWidget):

    splitRequested = Signal()
    seekRequested = Signal(int)
    editRequested = Signal(object)
    mediaDropped = Signal(int, int)
    overlayDropped = Signal(int, int)
    selected = Signal(str)
    layerSelected = Signal(str)
    layerEdited = Signal(object)
    trackMuteRequested = Signal(str)
    visualMoveRequested = Signal(object)
    visualTrackMoved = Signal(object)

    def __init__(self, project):

        super().__init__()

        self.project = project
        self.t = 0
        self.pps = 60
        self.selected_ids = set()
        self._selection = ""
        self.anchor = ""
        self.marquee = None
        self.split_mode = False
        self.drag = None
        self.drag_pos = None
        self.drag_origin = None
        self.media_cache = TimelineMedia(self)
        self.media_cache.updated.connect(self.update, Qt.ConnectionType.QueuedConnection)
        cache = self.media_cache
        self.destroyed.connect(lambda *_: cache.close())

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

            end = start + clip_duration(clip)

            yield i, clip, start, end

            start = end

    def refresh(self):

        self.update()

    def set_time(self, t):

        old = int(self.x(self.t))

        self.t = t

        new = int(self.x(t))

        if new == old:
            return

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

        tracks = self.project.get("tracks") or self.tracks()
        for index, track in enumerate(tracks):

            y = self.track_y(index)
            if y+TRACK_HEIGHT<r.top() or y>r.bottom():
                continue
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

        if self.marquee:
            p.setPen(QPen(QColor("#EBC451"), 1))
            p.setBrush(QColor(235,196,81,40))
            p.drawRect(QRectF(*self.marquee).normalized())

        # Playhead
        x = int(self.x(self.t))
        p.setPen(QPen(QColor("#EBC451"), 2))
        p.drawLine(x, 18, x, self.height())
        # Draw the raised card last so it floats above neighboring clips.
        self.draw_drag(p, r)

    def moving_entry(self):
        if not self.drag or self.drag[0] not in ("move", "layer_move") or not self.drag_pos or not self.drag_origin:
            return None
        if abs(self.drag_pos.x()-self.drag_origin.x()) + abs(self.drag_pos.y()-self.drag_origin.y()) < 4:
            return None
        return next((e for e in self.entries()
                     if e[4] == self.drag[1] and
                     (isinstance(e[4], int) == (self.drag[0] == "move"))), None)

    def visual_drop(self, entry, pos):
        """Return an explicit insertion target for a vertical visual move."""
        item,start,end,row,ident=entry
        tracks=self.tracks()
        if tracks[row]["type"] not in ("video","text","overlay"):
            return None
        y=pos.y()
        if y < RULER_HEIGHT:
            return (None,True,0)
        main_row=next(i for i,tr in enumerate(tracks) if tr["type"]=="video")
        target_row=int((y-RULER_HEIGHT)//TRACK_HEIGHT)
        if not 0<=target_row<main_row or target_row==row:
            return None
        target=tracks[target_row]
        # Moving up places the clip ABOVE the target, moving down BELOW it.
        before=target_row<row
        return (target["id"],before,target_row)

    def draw_drag(self, p, visible_rect):
        if not self.drag or self.drag[0] == "seek":
            return
        entry = self.moving_entry()
        if not entry:
            if self.drag[0].endswith(("left", "right")):
                x = int(self.drag[-1])
                p.setPen(QPen(QColor("#EBC451"), 2))
                p.drawLine(x, RULER_HEIGHT, x, self.height())
            return
        item, start, end, row, ident = entry
        kind = self.tracks()[row]["type"]
        # Highlight the actual drop target. The main track still uses the
        # original ripple/insert model; layers retain their free-time moves.
        visual=self.visual_drop(entry,self.drag_pos)
        target_y=None
        if visual:
            target_id,before,target_row=visual
            marker=max(0,start+round((self.drag_pos.x()-self.drag_origin.x())*1000/self.pps))
            target_y=self.track_y(target_row)+(0 if before else TRACK_HEIGHT-4)
            p.setPen(QPen(QColor("#EBC451"),3))
            p.drawLine(HEADER_WIDTH,int(target_y),max(HEADER_WIDTH+1,int(visible_rect.right())),int(target_y))
        elif isinstance(ident, int):
            t = self.time_at(self.drag_pos.x())
            marker = self.total_duration()
            main_end = 0
            for _, _, a, b in self.clips():
                main_end = b
                if t < (a+b)/2:
                    marker = a
                    break
            else:
                marker = main_end
        else:
            marker = max(0, start + round((self.drag_pos.x()-self.drag_origin.x())*1000/self.pps))
        y = self.track_y(visual[2] if visual else row)
        mx = int(self.x(marker))
        p.setPen(QPen(QColor("#EBC451"), 3))
        p.drawLine(mx, y+1, mx, y+TRACK_HEIGHT-8)
        p.setBrush(QColor("#EBC451")); p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([QPointF(mx-5,y+2),QPointF(mx+5,y+2),QPointF(mx,y+8)]))

        width = max(76., min(244., self.x(end)-self.x(start)))
        ratio = min(1., max(0., (self.drag_origin.x()-self.x(start))/max(1.,self.x(end)-self.x(start))))
        rect = QRectF(max(HEADER_WIDTH, self.drag_pos.x()-width*ratio),
                      max(2., self.drag_pos.y()-18.), width, TRACK_HEIGHT-10)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0,0,0,135))
        p.drawRoundedRect(rect.adjusted(3,4,4,5), 5, 5)
        self.draw_clip(p, visible_rect, item, start, end, y, kind, rect_override=rect, ghost=True)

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
        # Explicit, source-linked music markers, scoped to visible time.
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor("#73D9CE"))
        for t in all_beats(self.project,self.time_at(r.left())-100,self.time_at(r.right())+100):
            x=self.x(t)
            if x<HEADER_WIDTH:continue
            p.drawPolygon(QPolygonF([QPointF(x-4,24),QPointF(x+4,24),QPointF(x,31)]))

    def draw_track(self, p, track, y):
        p.fillRect(QRectF(0, y, self.width(), TRACK_HEIGHT - 6), QColor("#202020"))
        self.draw_header(p, track, y)

    @staticmethod
    def draw_header(p, track, y):
        p.fillRect(QRectF(0, y, HEADER_WIDTH, TRACK_HEIGHT - 6), QColor("#252525"))
        p.setPen(QColor("#383838"))
        p.drawLine(HEADER_WIDTH-1, int(y), HEADER_WIDTH-1, int(y+TRACK_HEIGHT-6))
        muted = track.get("muted") and track.get("type") != "text"
        p.setPen(QColor("#EBC451" if muted else "#BBBBBB"))
        label = track.get("name", "").replace("OVERLAY", "OV").replace("TEXT", "TXT")
        label = p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, HEADER_WIDTH-38)
        p.drawText(QRectF(8, y+2, HEADER_WIDTH-38, TRACK_HEIGHT-10), Qt.AlignVCenter, label)

    def draw_filmstrip(self, p, rect, visible, clip, start, end, kind, ghost=False):
        path = clip.get("path")
        if not path or rect.width() < 9:
            return
        still = media_kind(clip) == "image"
        source_in = float(clip.get("in", clip.get("source_in", 0)))
        speed = clip_speed(clip)
        source_out = float(clip.get("out", source_in + (end-start)*speed))
        first = max(0, int((visible.left()-rect.left())//THUMB_TILE))
        last = min(int((rect.width()-0.001)//THUMB_TILE), int((visible.right()-rect.left())//THUMB_TILE))
        if last < first:
            return
        p.fillRect(rect, QColor("#151515"))
        for tile in range(first, last+1):
            left = rect.left()+tile*THUMB_TILE
            tile_w = min(float(THUMB_TILE), rect.right()-left)
            if tile_w <= 0:
                continue
            fraction = (tile*THUMB_TILE+tile_w/2)/max(1.,rect.width())
            at = source_in + fraction*(source_out-source_in)
            # Quantization reuses neighboring source frames when zooming.
            at = int(max(source_in, min(source_out-1, int(at//250)*250)))
            image = self.media_cache.thumbnail(path, at, still, nearest=ghost)
            target = QRectF(left, rect.top(), tile_w, rect.height())
            if image is not None and not image.isNull():
                # Fill each cell with actual frame pixels, keeping aspect ratio.
                scale = max(tile_w/image.width(), rect.height()/image.height())
                sw, sh = tile_w/scale, rect.height()/scale
                src = QRectF((image.width()-sw)/2,(image.height()-sh)/2,sw,sh)
                p.drawImage(target, image, src)
            else:
                p.fillRect(target, QColor("#2A2A2A"))
                p.setPen(QColor("#343434"))
                p.drawLine(int(left),int(rect.bottom()),int(left+tile_w),int(rect.top()))
            if tile:
                p.setPen(QColor(0,0,0,100))
                p.drawLine(int(left),int(rect.top()),int(left),int(rect.bottom()))

    def draw_waveform(self, p, rect, visible, clip, start, end, muted):
        if not clip.get("path") or rect.width() < 4:
            return
        src = max(0.,float(clip.get("source_in", clip.get("in", 0))))
        span = max(1.,(end-start)*clip_speed(clip))
        # Request each visible source chunk once, then paint real peak bins.
        left = max(rect.left(), visible.left())
        right = min(rect.right(), visible.right()+1)
        if right <= left:
            return
        per_px = span/max(1.,rect.width())
        a = src + (left-rect.left())*per_px
        b = src + (right-rect.left())*per_px
        first, last = int(a//WAVE_CHUNK_MS), int(max(a,b-.001)//WAVE_CHUNK_MS)
        data = {n:self.media_cache.wave(clip["path"], clip.get("audio_track",0), n)
                for n in range(first,last+1)}
        center = rect.top()+rect.height()/2
        p.setPen(QPen(QColor("#718B7F" if muted else "#8FD4B4"),1))
        for x in range(int(left), int(right)+1, 2):
            time = src + max(0.,x-rect.left())*per_px
            stop = min(src+span,time+2*per_px)
            peak = 0.
            for chunk in range(int(time//WAVE_CHUNK_MS),int(max(time,stop-.001)//WAVE_CHUNK_MS)+1):
                values = data.get(chunk)
                if values is None:
                    continue
                lo = max(0,int((time-chunk*WAVE_CHUNK_MS)//WAVE_BIN_MS))
                hi = min(len(values),max(lo+1,int((stop-chunk*WAVE_CHUNK_MS)/WAVE_BIN_MS)+1))
                if lo < hi:
                    peak = max(peak,float(values[lo:hi].max()))
            # Mild display gain keeps quieter speech legible; zero is silence.
            size = max(.6,min(1.,peak*2.5)*(rect.height()/2-1))
            p.drawLine(QPointF(x,center-size),QPointF(x,center+size))

    @staticmethod
    def _audio_muted(clip, track):
        return bool(track.get("muted") or clip.get("muted") or clip.get("audio_extracted"))

    def draw_clip(self, p, visible_rect, clip, start, end, y, kind, rect_override=None, ghost=False):
        rect = rect_override or QRectF(self.x(start),y+2,max(1,self.x(end)-self.x(start)),TRACK_HEIGHT-10)
        visible = QRectF(visible_rect)
        if not rect.intersects(visible):
            return
        selected = clip["id"] in self.selected_ids
        color = QColor(TRACK_COLORS.get(kind,"#554626"))
        track = self.track_at(y+1) or {}
        muted = self._audio_muted(clip,track) if kind != "text" else False
        p.save()
        if not ghost and self.drag and self.drag[0] in ("move","layer_move") and self.drag_pos is not None and self.drag_origin is not None:
            dragging_uid = (self.project["clips"][self.drag[1]]["id"]
                            if self.drag[0]=="move" and 0<=self.drag[1]<len(self.project["clips"]) else self.drag[1])
            if dragging_uid == clip["id"] and abs(self.drag_pos.x()-self.drag_origin.x())+abs(self.drag_pos.y()-self.drag_origin.y())>=4:
                p.setOpacity(.45)

        p.setBrush(color)
        p.setPen(QPen(QColor("#F6E8AB") if ghost else QColor("#EBC451") if selected else color.lighter(145),2 if selected or ghost else 1))
        p.drawRoundedRect(rect,4,4)
        inner = rect.adjusted(1,1,-1,-1)
        p.setClipRect(inner,Qt.ClipOperation.IntersectClip)
        name = clip.get("name","Untitled")
        if kind == "text":
            name = "T  " + clip.get("text",name)
        media = kind in ("video","overlay") and media_kind(clip) in ("video","image") and clip.get("path")
        audio = kind=="audio"
        if media or audio:
            body = QRectF(inner.left(),inner.top()+TITLE_HEIGHT,inner.width(),max(1.,inner.height()-TITLE_HEIGHT-1))
            if media:
                self.draw_filmstrip(p,body,visible,clip,start,end,kind,ghost)
            else:
                self.draw_waveform(p,body,visible,clip,start,end,muted)
                p.setPen(QPen(QColor("#75E1D1"),1))
                for t in beat_times(clip,self.time_at(visible.left())-100,self.time_at(visible.right())+100):
                    bx=rect.left()+(t-start)*self.pps/1000
                    p.drawLine(QPointF(bx,body.top()),QPointF(bx,body.bottom()))
                    p.setBrush(QColor("#75E1D1"))
                    p.drawPolygon(QPolygonF([QPointF(bx-3,body.top()),QPointF(bx+3,body.top()),QPointF(bx,body.top()+5)]))

            if muted and media:
                # Muting affects sound, not the displayed video or pictures.
                p.fillRect(body,QColor(0,0,0,38))
            p.fillRect(QRectF(inner.left(),inner.top(),inner.width(),TITLE_HEIGHT),color.darker(115))
            if muted and (audio or media_kind(clip)=="video"):
                name = "Muted  ·  " + name
            text_rect = QRectF(inner.left()+5,inner.top(),max(0.,inner.width()-10),TITLE_HEIGHT)
        else:
            text_rect = inner.adjusted(6,0,-6,-8)
        p.setPen(QColor("#F2E7CA"))
        text = p.fontMetrics().elidedText(name,Qt.TextElideMode.ElideRight,max(0,int(text_rect.width())))
        p.drawText(text_rect,Qt.AlignVCenter|Qt.AlignLeft,text)

        # A thin colour strip reports derived adjustment cache progress,
        # independent of thumbnails, selection, mute and actual source media.
        if kind=="video" and not ghost:
            state=getattr(self,"render_cache_states",{}).get(clip.get("id"))
            if state:
                kind_state,fraction=state
                strip=QRectF(inner.left(),max(inner.top(),inner.bottom()-3),inner.width(),3)
                p.fillRect(strip,QColor("#363936"))
                if kind_state=="ready":
                    p.fillRect(strip,QColor("#60C78A"))
                elif kind_state in ("rendering","paused"):
                    p.fillRect(QRectF(strip.left(),strip.top(),strip.width()*max(0.,min(1.,fraction)),3),
                               QColor("#EBC451"))
                elif kind_state=="failed":
                    p.fillRect(strip,QColor("#B16A63"))
        if kind=="video" and not ghost:
            if mfx.effect(clip)!="none":
                p.fillRect(QRectF(inner.left(),inner.top()+TITLE_HEIGHT,inner.width(),2),QColor("#79c8be"))
            if start>0 and mfx.transition(clip)!="none":
                tw=min(inner.width(),max(3,self.pps*mfx.duration_seconds(clip)))
                p.fillRect(QRectF(inner.left(),inner.top()+TITLE_HEIGHT,tw,7),QColor("#cb9ee9"))
        # Keep keyframe diamonds readable against the thumbnail/waveform.
        if not ghost:
            p.setPen(QPen(QColor("#171717"),1));p.setBrush(QColor("#EBC451"))
            for local_time in keyframe_times(clip):
                if not 0<=local_time<end-start:
                    continue
                kx,ky=self.x(start+local_time),rect.bottom()-6
                p.drawPolygon(QPolygonF([QPointF(kx,ky-4),QPointF(kx+4,ky),QPointF(kx,ky+4),QPointF(kx-4,ky)]))
        p.restore()
        if selected or ghost:
            p.save()
            p.setPen(QPen(QColor("#F7E8B2" if ghost else "#EBC451"),2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect,4,4)
            if not ghost and rect.width()>=12:
                grip = min(4.,rect.width()/4)
                p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor("#EBC451"))
                p.drawRoundedRect(QRectF(rect.left(),rect.top()+2,grip,rect.height()-4),2,2)
                p.drawRoundedRect(QRectF(rect.right()-grip,rect.top()+2,grip,rect.height()-4),2,2)
            p.restore()

    # ==========================
    # MOUSE SELECTION
    # ==========================

    @property
    def selection(self):
        return self._selection

    @selection.setter
    def selection(self, value):
        self._selection = value
        self.selected_ids = {value} if value else set()
        self.anchor = value

    def entries(self):
        for row, track in enumerate(self.tracks()):
            if track['type'] == 'video':
                for i, item, a, b in self.clips():
                    yield item, a, b, row, i
            else:
                for item in track.get('items', []):
                    yield item, item['start'], item['start']+item['duration'], row, item['id']

    def select_ids(self, ids, primary=None):
        entries = list(self.entries())
        self.selected_ids = set(ids) & {e[0]['id'] for e in entries}
        self._selection = primary if primary in self.selected_ids else next((e[0]['id'] for e in entries if e[0]['id'] in self.selected_ids), '')
        if self._selection:
            entry = next(e for e in entries if e[0]['id'] == self._selection)
            (self.selected if isinstance(entry[4], int) else self.layerSelected).emit(self._selection)
        else:
            self.selected.emit('')
        self.update()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        x, y = event.position().x(), event.position().y()
        if x < HEADER_WIDTH and y >= RULER_HEIGHT:
            track = self.track_at(y)
            if track and track.get("type") in ("video","audio","overlay"):
                self.trackMuteRequested.emit(track["id"])
            return
        if y < RULER_HEIGHT:
            self.marquee = None
            self.drag = ("seek",)
            t=self.time_at(x)
            tolerance=max(1,round(6*1000/self.pps))
            beats=all_beats(self.project,t-tolerance,t+tolerance+1)
            if beats:t=min(beats,key=lambda b:abs(b-t))
            self.seekRequested.emit(t)
            return
        mods = event.modifiers()
        entries = list(self.entries())
        for item, a, b, row, ident in entries:
            if self.track_y(row) <= y < self.track_y(row)+TRACK_HEIGHT-6 and self.x(a) <= x < self.x(b):
                uid = item['id']
                if mods & Qt.ControlModifier:
                    self.select_ids(self.selected_ids ^ {uid}, uid)
                    self.anchor = uid
                    return
                if mods & Qt.ShiftModifier:
                    anchor = next((e for e in entries if e[0]['id']==self.anchor and e[3]==row), None)
                    lo, hi = sorted((anchor[1] if anchor else a, a))
                    self.select_ids(self.selected_ids | {e[0]['id'] for e in entries if e[3]==row and lo<=e[1]<=hi}, uid)
                    return
                self.select_ids({uid}, uid)
                self.anchor = uid
                if self.split_mode:
                    self.seekRequested.emit(self.time_at(x))
                    self.splitRequested.emit()
                    return
                mode = self.drag_mode(x,a,b)
                self.drag = (mode if isinstance(ident,int) else 'layer_'+mode, ident,x,x)
                self.drag_origin = event.position()
                self.drag_pos = event.position()
                return
        self.select_ids(set())
        self.anchor = ""
        if y >= RULER_HEIGHT and x >= HEADER_WIDTH:
            self.marquee = (event.position(), event.position())
        else:
            self.drag = ('seek',)
            self.seekRequested.emit(self.time_at(x))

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

        if self.marquee:
            self.marquee = (self.marquee[0], event.position())
            self.update()
            return

        if self.drag:

            if self.drag[0] == "seek":

                self.seekRequested.emit(
                    self.time_at(x)
                )

            else:

                self.drag = (*self.drag[:3], x)
                self.drag_pos = event.position()
                if self.drag[0] in ("move","layer_move"):
                    self.setCursor(Qt.ClosedHandCursor)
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

        if self.marquee:
            a,b = self.marquee
            self.marquee = None
            rect = QRectF(a,b).normalized()
            if rect.width()+rect.height() >= 5:
                self.select_ids({item["id"] for item,start,end,row,_ in self.entries() if rect.intersects(QRectF(self.x(start),self.track_y(row),max(1,self.x(end)-self.x(start)),TRACK_HEIGHT-6))})
            self.update()
            return
        d = self.drag
        if d and d[0] != "seek":
            d = (*d[:3], event.position().x())
        origin=self.drag_origin
        moving=self.moving_entry()
        self.drag = None
        self.drag_pos = None
        self.drag_origin = None
        self.setCursor(Qt.ArrowCursor)

        self.update()

        if not d or d[0] == "seek":
            return

        if d[0] in ("move","layer_move") and origin is not None:
            # A purely vertical drag is a real move even if x did not change.
            entry=moving or next((e for e in self.entries() if e[4]==d[1]),None)
            if entry and abs(event.position().y()-origin.y())>=8:
                target=self.visual_drop(entry,event.position())
                if target:
                    start=max(0,entry[1]+round((d[3]-d[2])*1000/self.pps))
                    self.visualMoveRequested.emit((entry[0]["id"],start,target[0],target[1]))
                    return
                if self.tracks()[entry[3]]["type"] in ("text","overlay") and self.track_at(event.position().y()) is not self.tracks()[entry[3]]:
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

        try:
            index=int(bytes(mime.data("application/x-editor-media")).decode())
            media=self.project.get("media",[])
            if not 0<=index<len(media): return
        except (ValueError,TypeError):
            return
        # Allow dropping layers beyond the current end; the timeline grows.
        t=max(0,round((event.position().x()-HEADER_WIDTH)*1000/self.pps))
        track=self.track_at(event.position().y())
        kind=media_kind(media[index])
        if kind=="audio":
            self.mediaDropped.emit(index,t)
        elif kind in ("video","image"):
            if event.position().y()<RULER_HEIGHT or (track and track["type"] in ("overlay","text")):
                self.overlayDropped.emit(index,t)
            else:
                self.mediaDropped.emit(index,t)
        else:
            return

        event.acceptProposedAction()


# ==========================
# SCROLLABLE TIMELINE
# ==========================

class TrackHeader(QWidget):
    """Pinned track controls; horizontal scroll never hides mute buttons."""
    def __init__(self, timeline):
        super().__init__(timeline.viewport())
        self.timeline = timeline
        self.buttons = {}
        self.drag_track=None
        self.setAutoFillBackground(False)
        self.setToolTip("Drag a text or overlay track label up/down to reorder its entire layer.")

    def sync(self):
        tracks = self.timeline.canvas.tracks()
        ids = {t["id"] for t in tracks if t.get("type") in ("video","audio","overlay")}
        for uid in list(self.buttons):
            if uid not in ids:
                self.buttons.pop(uid).deleteLater()
        offset = self.timeline.verticalScrollBar().value()
        for row,track in enumerate(tracks):
            uid = track["id"]
            if uid not in ids:
                continue
            if uid not in self.buttons:
                b = QToolButton(self)
                b.setCheckable(True)
                b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                b.setIconSize(QSize(16,16))
                b.setStyleSheet("QToolButton {background:#303030; border:1px solid #434343; border-radius:4px;} QToolButton:checked {background:#524628; border-color:#EBC451;} QToolButton:hover {border-color:#EBC451;}")
                b.clicked.connect(lambda _checked=False, tid=uid:self.timeline.canvas.trackMuteRequested.emit(tid))
                self.buttons[uid] = b
            b = self.buttons[uid]
            muted = bool(track.get("muted"))
            b.setChecked(muted)
            b.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaVolumeMuted if muted else QStyle.StandardPixmap.SP_MediaVolume))
            label = ("Unmute " if muted else "Mute ") + track.get("name","track") + " audio"
            b.setToolTip(label)
            b.setAccessibleName(label)
            y = self.timeline.canvas.track_y(row)-offset
            b.setGeometry(HEADER_WIDTH-30,y+16,24,24)
            b.setVisible(y+TRACK_HEIGHT-6 > 0 and y < self.height())
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(event.rect(),QColor("#252525"))
        offset = self.timeline.verticalScrollBar().value()
        for row,track in enumerate(self.timeline.canvas.tracks()):
            y = self.timeline.canvas.track_y(row)-offset
            if y+TRACK_HEIGHT>=event.rect().top() and y<=event.rect().bottom():
                self.timeline.canvas.draw_header(p,track,y)
        p.setPen(QColor("#404040"));p.drawLine(HEADER_WIDTH-1,0,HEADER_WIDTH-1,self.height())

    def mousePressEvent(self,event):
        if event.button()==Qt.LeftButton:
            y=event.position().y()+self.timeline.verticalScrollBar().value()
            tr=self.timeline.canvas.track_at(y)
            if tr and tr.get("type") in ("text","overlay"):
                self.drag_track=(tr["id"],y)
                self.setCursor(Qt.ClosedHandCursor)
        event.accept()

    def mouseReleaseEvent(self,event):
        drag,self.drag_track=self.drag_track,None
        self.unsetCursor()
        if drag:
            y=event.position().y()+self.timeline.verticalScrollBar().value()
            target=self.timeline.canvas.track_at(y)
            if abs(y-drag[1])>=8:
                if y<RULER_HEIGHT:
                    self.timeline.canvas.visualTrackMoved.emit((drag[0],None,True))
                elif target and target.get("type") in ("text","overlay") and target["id"]!=drag[0]:
                    self.timeline.canvas.visualTrackMoved.emit((drag[0],target["id"],y<drag[1]))
        event.accept()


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
        self.header = TrackHeader(self)
        self.header.show()
        self.horizontalScrollBar().valueChanged.connect(self._scrolled)
        self.verticalScrollBar().valueChanged.connect(self._scrolled)
        self.trackMuteRequested = self.canvas.trackMuteRequested

        self.seekRequested = self.canvas.seekRequested

        self.editRequested = self.canvas.editRequested

        self.mediaDropped = self.canvas.mediaDropped

        self.overlayDropped = self.canvas.overlayDropped

        self.selected = self.canvas.selected

        self.layerSelected = self.canvas.layerSelected

        self.layerEdited = self.canvas.layerEdited
        self.visualMoveRequested = self.canvas.visualMoveRequested
        self.visualTrackMoved = self.canvas.visualTrackMoved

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
        self._sync_header()

    def _sync_header(self):
        if hasattr(self,"header"):
            self.header.setGeometry(0,0,HEADER_WIDTH,self.viewport().height())
            self.header.raise_()
            self.header.sync()

    def _scrolled(self, *_):
        self.canvas.media_cache.discard_pending()
        self._sync_header()

    def set_time(self, t):

        self.canvas.set_time(t)

    def refresh(self):

        self.resize_canvas()

        self.canvas.update()

    def set_zoom(self, value):

        self.canvas.media_cache.discard_pending()
        self.canvas.pps = value
        self.refresh()