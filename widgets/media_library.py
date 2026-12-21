"""Thumbnail media bin using the editor's existing asynchronous media cache.

Rows always match project['media']; drag/drop continues to carry the original
row index. No file I/O/FFmpeg calls are performed in the delegate's paint().
"""
from pathlib import Path

from PySide6.QtCore import Qt, QMimeData, QRectF, QSize, QPoint, QTimer
from PySide6.QtGui import QColor, QDrag, QPainter, QPainterPath, QPen, QFont
from PySide6.QtWidgets import (
    QListWidget, QListWidgetItem, QListView, QAbstractItemView,
    QStyledItemDelegate, QStyle,
)

from core.media import media_kind

MEDIA_ROLE = int(Qt.ItemDataRole.UserRole) + 1
TYPE_LABELS = {"video": "VIDEO", "image": "IMAGE", "audio": "AUDIO"}
TYPE_COLORS = {"video": "#76b9cf", "image": "#d3b27b", "audio": "#72d1ad"}


def time_label(ms):
    seconds = max(0, int(ms or 0)) // 1000
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def media_record(media):
    path = str(media.get("path", ""))
    return {
        "path": path,
        "name": str(media.get("name") or Path(path).name),
        "kind": media_kind(media) or "unknown",
        "duration": max(0, int(media.get("duration") or 0)),
    }


def draw_placeholder(painter, rect, kind):
    """A neutral type icon, never a fabricated media frame or waveform."""
    size = min(22.0, rect.width() * .24, rect.height() * .38)
    x, y = rect.center().x(), rect.center().y()
    painter.setPen(QPen(QColor(TYPE_COLORS.get(kind, "#8b9298")), 1.6))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if kind == "video":
        painter.drawRoundedRect(QRectF(x-size*.7, y-size*.49, size*1.4, size*.98), 3, 3)
        path = QPainterPath()
        path.moveTo(x-size*.19, y-size*.28)
        path.lineTo(x+size*.31, y)
        path.lineTo(x-size*.19, y+size*.28)
        path.closeSubpath()
        painter.fillPath(path, QColor("#76b9cf"))
    elif kind == "image":
        painter.drawRoundedRect(QRectF(x-size*.7, y-size*.49, size*1.4, size*.98), 3, 3)
        path = QPainterPath()
        path.moveTo(x-size*.55, y+size*.30)
        path.lineTo(x-size*.12, y-size*.11)
        path.lineTo(x+size*.12, y+size*.15)
        path.lineTo(x+size*.29, y-size*.04)
        path.lineTo(x+size*.54, y+size*.30)
        painter.drawPath(path)
        painter.drawEllipse(QRectF(x+size*.16, y-size*.30, size*.18, size*.18))
    elif kind == "audio":
        painter.drawLine(QPoint(round(x), round(y-size*.46)), QPoint(round(x), round(y+size*.25)))
        painter.drawLine(QPoint(round(x), round(y-size*.46)), QPoint(round(x+size*.42), round(y-size*.32)))
        painter.setBrush(QColor("#72d1ad"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QRectF(x-size*.38, y+size*.14, size*.45, size*.29))
    else:
        painter.drawRoundedRect(QRectF(x-size*.38, y-size*.53, size*.76, size*1.06), 2, 2)


def draw_waveform(painter, rect, peaks):
    # TimelineMedia returns measured 20ms amplitude bins. Compress the first
    # (up to) 30 seconds into the visible thumbnail without inventing peaks.
    if peaks is None or not len(peaks):
        return False
    area = rect.adjusted(8, 16, -8, -16)
    if area.width() < 4 or area.height() < 4:
        return False
    columns = min(len(peaks), max(1, int(area.width()/2)))
    mid = area.center().y()
    painter.setPen(QPen(QColor("#286152"), 1))
    painter.drawLine(QPoint(round(area.left()), round(mid)), QPoint(round(area.right()), round(mid)))
    painter.setPen(QPen(QColor("#72d1ad"), 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for i in range(columns):
        a, b = i*len(peaks)//columns, (i+1)*len(peaks)//columns
        peak = min(1., max(0., float(max(peaks[a:b]))))
        half = peak * area.height() * .48
        x = area.left() + (i + .5) * area.width()/columns
        painter.drawLine(QPoint(round(x), round(mid-half)), QPoint(round(x), round(mid+half)))
    return True


class MediaCardDelegate(QStyledItemDelegate):
    def __init__(self, view):
        super().__init__(view)
        self.view = view

    def sizeHint(self, option, index):
        return self.view.gridSize()

    def paint(self, painter, option, index):
        info = index.data(MEDIA_ROLE)
        if not info:
            return
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        card = QRectF(option.rect).adjusted(3, 3, -3, -3)
        if card.width() < 12 or card.height() < 24:
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#3a3425" if selected else "#303031" if hovered else "#29292a"))
        painter.drawRoundedRect(card, 6, 6)

        thumb = QRectF(card.left()+2, card.top()+2, card.width()-4, card.height()-25)
        path = QPainterPath()
        path.addRoundedRect(thumb, 4, 4)
        kind = info["kind"]
        cache = self.view.media_cache
        painter.save()
        painter.setClipPath(path)
        painter.fillRect(thumb, QColor({"audio":"#193b34","video":"#202b31","image":"#252529"}.get(kind, "#252529")))
        ready = False
        if cache is not None and kind in ("video", "image"):
            # Pick an early video frame, rather than starting an extra player.
            ms = min(750, max(0, info["duration"]//10)) if kind == "video" else 0
            image = cache.thumbnail(info["path"], ms, kind == "image")
            if image is not None and not image.isNull():
                scale = min(thumb.width()/image.width(), thumb.height()/image.height())
                w, h = image.width()*scale, image.height()*scale
                display = QRectF(thumb.center().x()-w/2, thumb.center().y()-h/2, w, h)
                painter.drawImage(display, image)
                ready = True
        elif cache is not None and kind == "audio":
            ready = draw_waveform(painter, thumb, cache.wave(info["path"], 0, 0))
        if not ready:
            draw_placeholder(painter, thumb, kind)
        painter.restore()

        # Functional media-type label and real length (images have no native duration).
        font = QFont(painter.font())
        font.setPixelSize(9)
        font.setBold(True)
        painter.setFont(font)
        label = TYPE_LABELS.get(kind, "FILE")
        fm = painter.fontMetrics()
        badge = QRectF(thumb.left()+4, thumb.top()+4, fm.horizontalAdvance(label)+9, 14)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(18, 20, 22, 220))
        painter.drawRoundedRect(badge, 3, 3)
        painter.setPen(QColor(TYPE_COLORS.get(kind, "#dddddd")))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)
        if kind in ("video", "audio"):
            label = time_label(info["duration"])
            badge = QRectF(thumb.right()-fm.horizontalAdvance(label)-13,
                           thumb.bottom()-18, fm.horizontalAdvance(label)+9, 14)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(18, 20, 22, 220))
            painter.drawRoundedRect(badge, 3, 3)
            painter.setPen(QColor("#f0f0f0"))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)

        font = QFont(option.font)
        font.setPixelSize(11)
        font.setBold(selected)
        painter.setFont(font)
        painter.setPen(QColor("#f0d16b" if selected else "#e2e2e2"))
        name_rect = QRectF(card.left()+6, thumb.bottom()+2, card.width()-12, card.bottom()-thumb.bottom()-3)
        name = painter.fontMetrics().elidedText(info["name"], Qt.TextElideMode.ElideMiddle, max(0, int(name_rect.width())))
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#ebc451" if selected else "#555557" if hovered else "#383839"), 1.5 if selected else 1.0))
        painter.drawRoundedRect(card.adjusted(.5, .5, -.5, -.5), 6, 6)
        painter.restore()


class MediaList(QListWidget):
    """Responsive, selectable cards; stable index-based timeline drag payload."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.media_cache = None
        self.setObjectName("mediaGrid")
        self.setStyleSheet("""
            QListWidget#mediaGrid { background:#1d1d1d; border:1px solid #303030;
                                    border-radius:4px; outline:none; padding:0; }
            QListWidget#mediaGrid::item { padding:0; margin:0; border:0; background:transparent; }
        """)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setWrapping(True)
        self.setUniformItemSizes(True)
        self.setSpacing(0)
        self.setGridSize(QSize(124, 100))
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setDragEnabled(True)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setMouseTracking(True)
        self.setItemDelegate(MediaCardDelegate(self))
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.timeout.connect(self._fit_grid)

    def set_media_cache(self, cache):
        if self.media_cache is not None:
            self.media_cache.updated.disconnect(self._cache_updated)
        self.media_cache = cache
        if cache is not None:
            cache.updated.connect(self._cache_updated, Qt.ConnectionType.QueuedConnection)
        self.viewport().update()

    def _cache_updated(self):
        if self.isVisible():
            self.viewport().update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resize_timer.start(0)

    def _fit_grid(self):
        # Reserve the scrollbar width even when hidden to prevent reflow
        # oscillation, then evenly divide the media panel into columns.
        reserve = self.verticalScrollBar().sizeHint().width()
        width = max(64, self.contentsRect().width() - reserve - 2)
        columns = max(1, width // 108)
        cell = max(64, width // columns)
        grid = QSize(cell, round((cell-10)*9/16)+33)
        if grid != self.gridSize():
            self.setGridSize(grid)
            self.doItemsLayout()
            self.viewport().update()

    def set_media(self, media):
        records = [media_record(m) for m in media]
        existing = [self.item(i).data(MEDIA_ROLE) for i in range(self.count())]
        if records == existing:
            return
        selected = self.currentItem()
        selected_path = selected.data(MEDIA_ROLE)["path"] if selected is not None else None
        scroll = self.verticalScrollBar().value()
        self.setUpdatesEnabled(False)
        try:
            # Import/probing one file at a time normally only appends a row.
            if records[:len(existing)] != existing:
                self.clear()
                existing = []
            for record in records[len(existing):]:
                item = QListWidgetItem(record["name"])
                item.setData(MEDIA_ROLE, record)
                detail = TYPE_LABELS.get(record["kind"], "FILE").title()
                if record["kind"] in ("audio", "video"):
                    detail += " · " + time_label(record["duration"])
                if record["kind"] == "audio" and record["duration"] > 30000:
                    detail += " · Waveform preview: first 30 seconds"
                item.setToolTip(f"{record['name']}\n{detail}\n{record['path']}")
                self.addItem(item)
            if selected_path is not None:
                row = next((i for i, m in enumerate(records) if m["path"] == selected_path), -1)
                self.setCurrentRow(row)
            self._fit_grid()
        finally:
            self.setUpdatesEnabled(True)
        self.verticalScrollBar().setValue(scroll)
        self.viewport().update()

    def startDrag(self, actions):
        row = self.currentRow()
        if row < 0:
            return
        mime = QMimeData()
        mime.setData("application/x-editor-media", str(row).encode())
        drag = QDrag(self)
        drag.setMimeData(mime)
        rect = self.visualItemRect(self.currentItem()).intersected(self.viewport().rect())
        if not rect.isEmpty():
            preview = self.viewport().grab(rect)
            drag.setPixmap(preview)
            drag.setHotSpot(QPoint(preview.width()//2, preview.height()//2))
        drag.exec(Qt.DropAction.CopyAction)
