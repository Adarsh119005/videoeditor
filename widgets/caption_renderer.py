import math

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QFont,
    QFontMetricsF,
    QColor,
    QPainterPath,
    QPen
)

from PySide6.QtWidgets import QGraphicsItem

from core.tracks import active_items, ensure_tracks
from widgets.outlined_item import OutlinedPathItem
from core.text_styles import font_revision


class CaptionRenderer:

    def __init__(self, surface):

        self.surface = surface
        self.scene = surface.scene_obj

        self.items = {}
        self.cache = {}
        self.metrics = {}
        self.visual = {}

    def remove_caption(self, item_id):

        for graphics in self.items.pop(item_id, []):

            self.scene.removeItem(graphics)

        self.cache.pop(item_id, None)
        self.metrics.pop(item_id, None)
        self.visual.pop(item_id, None)

    def update(self, project, time, active=None, order=None):

        captions = [
            item
            for item in (active_items(project, time, "text") if active is None else active)
            if item.get("auto_caption")
        ]

        active_ids = {
            item["id"]
            for item in captions
        }

        for item_id in list(self.items):

            if item_id not in active_ids:

                self.remove_caption(item_id)

        if order is None:
            tracks=ensure_tracks(project)
            order={tr["id"]:len(tracks)-i for i,tr in enumerate(tracks)}
        for caption in captions:
            self.draw_caption(caption,time,100+order.get(caption.get("track"),0))

    def draw_caption(self, caption, time, z=100):

        item_id = caption["id"]

        style = caption.get("style", {})

        words = caption.get("words", [])

        if not words:
            self.remove_caption(item_id)
            return

        local = time - caption["start"]

        width = self.surface.viewport().width()
        height = self.surface.viewport().height()

        signature = (
            font_revision(),
            style.get("font", "Arial"),
            style.get("size", 36),
            style.get("bold", True),
            style.get("italic", False),
            style.get("underline", False),
            tuple(word["text"] for word in words),
            style.get("stroke_width", 3),
            style.get("stroke_color", "#000000")
        )

        if self.cache.get(item_id) != signature:

            self.remove_caption(item_id)
            font = QFont(style.get("font", "Arial"))
            font.setPixelSize(max(1, int(style.get("size", 36))))
            font.setBold(style.get("bold", True))
            font.setItalic(style.get("italic", False))
            font.setUnderline(style.get("underline", False))
            metrics = QFontMetricsF(font)
            widths = [metrics.horizontalAdvance(word["text"]) for word in words]
            spacing = metrics.horizontalAdvance(" ")
            self.metrics[item_id] = (spacing, widths, sum(widths)+spacing*(len(words)-1))
            self.visual[item_id] = {}
            graphics_items = []

            for word in words:

                path = QPainterPath()

                path.addText(
                    0, 0,
                    font,
                    word["text"]
                )

                # Hindi and some decorative faces contain overlapping glyph
                # contours. Odd-even fill punches holes in joined letters.
                path.setFillRule(Qt.FillRule.WindingFill)
                graphics = OutlinedPathItem(path)

                stroke = float(style.get("stroke_width",3))
                if stroke <= 0:
                    # Qt treats width=0 as a visible cosmetic 1-pixel pen.
                    pen = QPen(Qt.PenStyle.NoPen)
                else:
                    pen = QPen(QColor(style.get("stroke_color","#000000")))
                    pen.setWidthF(stroke)
                    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)

                graphics.setPen(pen)

                graphics.setZValue(z)

                graphics.setTransformOriginPoint(
                    graphics.boundingRect().center()
                )

                self.scene.addItem(graphics)

                graphics_items.append(graphics)

            self.items[item_id] = graphics_items
            self.cache[item_id] = signature

        graphics_items = self.items[item_id]

        animation = style.get(
            "caption_animation", "highlight"
        )

        base_color = style.get(
            "color", "#FFFFFF"
        )

        active_color = style.get(
            "active_color", "#FFE135"
        )

        active_index = -1

        for index, word in enumerate(words):

            if word["start"] <= local < word["end"]:

                active_index = index
                break

        spacing, widths, total_width = self.metrics[item_id]

        scale = style.get("scale", 100) / 100

        # Prevent captions from overflowing preview

        scale = min(
            scale,
            width * 0.90 / max(1, total_width)
        )

        center_x = (
            width / 2
            + style.get("x", 0) * width / 200
        )

        center_y = (
            height / 2
            + style.get("y", 65) * height / 200
        )

        x = center_x - total_width * scale / 2

        for index, graphics in enumerate(
            graphics_items
        ):

            word = words[index]

            active = index == active_index

            color = base_color

            word_scale = scale

            visible = True

            if animation == "highlight":

                if active:
                    color = active_color

            elif animation == "karaoke":

                if local >= word["start"]:
                    color = active_color

            elif animation == "pop":

                visible = active

                if active:

                    progress = min(
                        1,
                        max(
                            0,
                            (local - word["start"])
                            / 180
                        )
                    )

                    word_scale *= (
                        1 + math.sin(
                            progress * math.pi
                        ) * 0.25
                    )

            bounds = graphics.boundingRect()

            center = bounds.center()

            if animation == "pop":

                word_x = center_x

            else:

                word_x = (
                    x + widths[index] * scale / 2
                )

            pos_x, pos_y = word_x - center.x(), center_y - center.y()
            opacity = style.get("opacity", 100) / 100
            rotation = style.get("rotation", 0)
            state = (visible, color, word_scale, opacity, pos_x, pos_y, rotation, animation, z)
            if self.visual[item_id].get(index) != state:
                graphics.setVisible(visible)
                graphics.setBrush(QColor(color))
                graphics.setScale(word_scale)
                graphics.setOpacity(opacity)
                graphics.setPos(pos_x, pos_y)
                graphics.setRotation(rotation)
                graphics.setZValue(z)
                if hasattr(self.surface, "set_preview_quality"):
                    graphics.setCacheMode(QGraphicsItem.CacheMode.NoCache if animation == "pop"
                                          else QGraphicsItem.CacheMode.DeviceCoordinateCache)
                self.visual[item_id][index] = state

            x += (
                widths[index] + spacing
            ) * scale