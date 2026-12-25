from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QFont, QColor, QPen, QPainterPath
)

from PySide6.QtWidgets import QGraphicsItem

from core.text import active_texts
from core.tracks import ensure_tracks
from widgets.outlined_item import OutlinedPathItem
from core.text_styles import font_revision


class TextOverlay:

    def __init__(self, surface):

        self.surface = surface
        self.scene = surface.scene_obj

        self.items = {}
        self.cache = {}
        self.visual = {}

    def update(self, project, time, active=None, order=None):

        texts = [
            item
            for item in (active_texts(project, time) if active is None else active)
            if not item.get("auto_caption")
        ]

        active_ids = {
            text["id"] for text in texts
        }

        for item_id in list(self.items):

            if item_id not in active_ids:

                self.scene.removeItem(
                    self.items.pop(item_id)
                )

                self.cache.pop(item_id, None)
                self.visual.pop(item_id, None)

        width = self.surface.viewport().width()
        height = self.surface.viewport().height()

        if order is None:
            tracks = ensure_tracks(project)
            order = {track["id"]: len(tracks)-index for index, track in enumerate(tracks)}

        for text in texts:

            item_id = text["id"]

            style = text.get("style", {})

            if item_id not in self.items:

                graphics = OutlinedPathItem()

                self.scene.addItem(graphics)

                self.items[item_id] = graphics

            graphics = self.items[item_id]

            signature = (
                font_revision(),
                text.get("text", ""),
                style.get("font", "Arial"),
                style.get("size", 48),
                style.get("bold", False),
                style.get("italic", False),
                style.get("underline", False),
                style.get("color", "#FFFFFF"),
                style.get("stroke_color", "#000000"),
                style.get("stroke_width", 0)
            )

            if self.cache.get(item_id) != signature:

                font = QFont(
                    style.get("font", "Arial")
                )

                font.setPixelSize(
                    max(1, int(style.get("size", 48)))
                )

                font.setBold(
                    style.get("bold", False)
                )

                font.setItalic(
                    style.get("italic", False)
                )

                font.setUnderline(
                    style.get("underline", False)
                )

                path = QPainterPath()

                from PySide6.QtGui import QFontMetricsF

                metrics = QFontMetricsF(font)

                for index, line in enumerate(
                    text.get("text", "").split("\n")
                ):

                    line_width = metrics.horizontalAdvance(line)

                    path.addText(
                        -line_width / 2,
                        index * metrics.lineSpacing(),
                        font,
                        line
                    )

                path.setFillRule(Qt.FillRule.WindingFill)
                graphics.setPath(path)

                graphics.setBrush(
                    QColor(style.get("color", "#FFFFFF"))
                )

                stroke = style.get("stroke_width", 0)

                if stroke > 0:

                    pen = QPen(
                        QColor(
                            style.get(
                                "stroke_color",
                                "#000000"
                            )
                        )
                    )

                    pen.setWidthF(stroke)

                    pen.setJoinStyle(
                        Qt.PenJoinStyle.RoundJoin
                    )

                    graphics.setPen(pen)

                else:

                    graphics.setPen(
                        QPen(Qt.PenStyle.NoPen)
                    )

                self.cache[item_id] = signature
                self.visual.pop(item_id, None)

            bounds = graphics.boundingRect()

            graphics.setTransformOriginPoint(
                bounds.center()
            )

            scale = style.get("scale", 100) / 100

            opacity = style.get("opacity", 100) / 100

            local_time = time - text["start"]

            remaining = text["duration"] - local_time

            anim_duration = max(
                1,
                style.get("animation_duration", 500)
            )

            progress = max(
                0,
                min(1, local_time / anim_duration)
            )

            end_progress = max(
                0,
                min(1, remaining / anim_duration)
            )

            offset_x = 0
            offset_y = 0

            animation_in = style.get(
                "animation_in", "None"
            )

            animation_out = style.get(
                "animation_out", "None"
            )

            if animation_in == "Fade In":
                opacity *= progress

            elif animation_in == "Zoom In":
                scale *= max(0.01, progress)

            elif animation_in == "Slide Left":
                offset_x = -(1 - progress) * width

            elif animation_in == "Slide Right":
                offset_x = (1 - progress) * width

            elif animation_in == "Slide Up":
                offset_y = (1 - progress) * height

            if animation_out == "Fade Out":
                opacity *= end_progress

            elif animation_out == "Zoom Out":
                scale *= max(0.01, end_progress)

            elif animation_out == "Slide Down":
                offset_y += (1 - end_progress) * height

            import math

            loop = style.get(
                "animation_loop", "None"
            )

            phase = local_time / 1000 * math.tau

            if loop == "Pulse":
                scale *= 1 + math.sin(phase) * 0.1

            elif loop == "Blink":
                opacity *= 0.5 + 0.5 * math.cos(phase)

            elif loop == "Bounce":
                offset_y -= abs(math.sin(phase)) * 20

            x = (
                width / 2
                + style.get("x", 0) * width / 200
                - bounds.center().x()
                + offset_x
            )

            y = (
                height / 2
                + style.get("y", 0) * height / 200
                - bounds.center().y()
                + offset_y
            )

            rotation = style.get("rotation", 0)
            z = 100 + order.get(text.get("track"), 0)
            animated = (
                (animation_in != "None" and progress < 1)
                or (animation_out != "None" and end_progress < 1)
                or loop != "None"
            )
            state = (x, y, scale, rotation, opacity, z, animated)
            if self.visual.get(item_id) != state:
                graphics.setPos(x, y)
                graphics.setScale(scale)
                graphics.setRotation(rotation)
                graphics.setOpacity(opacity)
                graphics.setZValue(z)
                # Cache only static preview text; export retains vector rendering.
                if hasattr(self.surface, "set_preview_quality"):
                    graphics.setCacheMode(QGraphicsItem.CacheMode.NoCache if animated
                                          else QGraphicsItem.CacheMode.DeviceCoordinateCache)
                self.visual[item_id] = state
