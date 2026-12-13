from PySide6.QtCore import Qt, QByteArray
from PySide6.QtGui import QIcon, QPixmap, QPainter
from PySide6.QtSvg import QSvgRenderer


ICONS = {
    "play": """
        <path d="M7 4 L20 12 L7 20 Z"
              fill="currentColor" stroke="none"/>
    """,

    "pause": """
        <rect x="6" y="4" width="4" height="16"
              rx="1" fill="currentColor" stroke="none"/>
        <rect x="14" y="4" width="4" height="16"
              rx="1" fill="currentColor" stroke="none"/>
    """,

    "split": """
        <path d="M9 4 H5 V20 H9
                 M15 4 H19 V20 H15
                 M12 2 V22"/>
    """,

    "trim_left": """
        <path d="M14 4 H19 V20 H14
                 M11 3 V21
                 M8 8 L4 12 L8 16
                 M4 12 H11"/>
    """,

    "trim_right": """
        <path d="M10 4 H5 V20 H10
                 M13 3 V21
                 M16 8 L20 12 L16 16
                 M13 12 H20"/>
    """,

    "delete": """
        <path d="M4 6 H20
                 M9 6 V3 H15 V6
                 M6 6 L7 21 H17 L18 6
                 M10 10 V17
                 M14 10 V17"/>
    """,

    "previous": """
        <path d="M6 4 V20"/>
        <path d="M18 4 L8 12 L18 20 Z"
              fill="currentColor" stroke="none"/>
    """,

    "next": """
        <path d="M18 4 V20"/>
        <path d="M6 4 L16 12 L6 20 Z"
              fill="currentColor" stroke="none"/>
    """,

    "undo": """
        <path d="M9 5 L3 11 L9 17
                 M3 11 H15
                 C22 11 22 20 15 20"/>
    """,

    "redo": """
        <path d="M15 5 L21 11 L15 17
                 M21 11 H9
                 C2 11 2 20 9 20"/>
    """,

    "volume": """
        <path d="M3 9 H7 L12 4 V20 L7 15 H3 Z
                 M16 8 Q20 12 16 16
                 M19 4 Q26 12 19 20"/>
    """,

    "import": """
        <path d="M12 4 V20 M4 12 H20"/>
    """
}


def get_icon(name, color="#CCCCCC", size=24):

    content = ICONS.get(name, "")

    svg = f"""
    <svg xmlns="http://www.w3.org/2000/svg"
         width="{size}"
         height="{size}"
         viewBox="0 0 24 24"
         fill="none"
         stroke="{color}"
         stroke-width="1.6"
         stroke-linecap="round"
         stroke-linejoin="round">

        {content.replace("currentColor", color)}

    </svg>
    """

    renderer = QSvgRenderer(
        QByteArray(svg.encode("utf-8"))
    )

    pixmap = QPixmap(size * 2, size * 2)

    pixmap.fill(Qt.transparent)

    painter = QPainter(pixmap)

    renderer.render(painter)

    painter.end()

    pixmap.setDevicePixelRatio(2)

    return QIcon(pixmap)