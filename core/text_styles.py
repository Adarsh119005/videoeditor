"""Persist application fonts so both the editor and export worker can use them."""
import hashlib
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QFontDatabase

from config import APP_DATA
from core.text import DEFAULT_TEXT_STYLE

FONTS_DIR = APP_DATA / "Fonts"
FONT_PACK = Path(__file__).resolve().parents[1] / "resources" / "caption_fonts"
FONT_EXTENSIONS = {".ttf", ".otf", ".ttc"}
MAX_FONT_BYTES = 40 * 1024 * 1024

# The original exporter receives these absolute paths and registers them in its
# own QApplication. Keep a stable, editor-owned copy even if Downloads is cleared.
LOADED_FONTS = []
_REGISTERED = {}
_EVENTS = None
_FONT_REVISION = 0

# These are bundled, licensed fonts, not system-font lookalikes or paid assets.
FONT_CATALOG = (
    ("poppins", "Poppins", "Rounded • English / Hinglish"),
    ("montserrat", "Montserrat", "Bold modern • English / Hinglish"),
    ("oswald", "Oswald", "Tall condensed • English / Hinglish"),
    ("bebas-neue", "Bebas Neue", "Headline • English / Hinglish"),
    ("barlow-condensed", "Barlow Condensed", "Compact • English / Hinglish"),
    ("inter", "Inter", "Clean subtitles • English / Hinglish"),
    ("dm-sans", "DM Sans", "Modern • English / Hinglish"),
    ("caveat", "Caveat", "Handwritten • English / Hinglish"),
    ("playfair-display", "Playfair Display", "Cinematic serif • English / Hinglish"),
    ("eczar", "Eczar", "Hindi / English • expressive serif"),
    ("noto-sans-devanagari", "Noto Sans Devanagari", "Hindi (देवनागरी) • clear subtitles"),
    ("noto-serif-devanagari", "Noto Serif Devanagari", "Hindi (देवनागरी) • serif"),
)

class FontEvents(QObject):
    changed = Signal()

def font_events():
    global _EVENTS
    if _EVENTS is None:
        _EVENTS = FontEvents()
    return _EVENTS

def font_families():
    # Qt 6 uses static QFontDatabase APIs.
    try:
        families = QFontDatabase.families()
    except TypeError:
        families = QFontDatabase().families()
    return sorted({str(f) for f in families if f and not str(f).startswith("@")},
                  key=str.casefold)

def font_revision():
    return _FONT_REVISION

def _register(path):
    global _FONT_REVISION
    path = str(Path(path).resolve())
    if path in _REGISTERED:
        return list(_REGISTERED[path])
    font_id = QFontDatabase.addApplicationFont(path)
    if font_id == -1:
        raise ValueError("Could not load font: " + Path(path).name)
    families = list(QFontDatabase.applicationFontFamilies(font_id))
    if not families:
        QFontDatabase.removeApplicationFont(font_id)
        raise ValueError("No valid font family found.")
    _REGISTERED[path] = tuple(families)
    LOADED_FONTS.append(path)
    _FONT_REVISION += 1
    return families

def _font_data(path):
    path = Path(path)
    if path.suffix.lower() not in FONT_EXTENSIONS:
        raise ValueError("Choose a TTF, OTF or TTC font file.")
    if not path.is_file() or not 0 < path.stat().st_size <= MAX_FONT_BYTES:
        raise ValueError("Font file is missing, empty, or larger than 40 MB.")
    data = path.read_bytes()
    if not data or len(data) > MAX_FONT_BYTES:
        raise ValueError("Invalid font file size.")
    return data

def _destination(source, data):
    return FONTS_DIR / (hashlib.sha256(data).hexdigest() + Path(source).suffix.lower())

def import_font(path, *, notify=True):
    """Copy an installed font by content hash and register it once."""
    source = Path(path)
    return _import_bytes(source, _font_data(source), notify=notify)

def _import_bytes(source, data, *, notify=True):
    if Path(source).suffix.lower() not in FONT_EXTENSIONS or not 0 < len(data) <= MAX_FONT_BYTES:
        raise ValueError("Invalid font file.")
    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    target = _destination(source, data)
    created = not target.exists()
    if created:
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=FONTS_DIR, suffix=".tmp", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(data)
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    try:
        families = _register(target)
    except Exception:
        if created:
            target.unlink(missing_ok=True)
        raise
    if notify:
        font_events().changed.emit()
    return families

def import_font_archive(path, *, notify=True):
    """Read only font members of a downloaded ZIP; never extract its paths."""
    names = []
    try:
        with zipfile.ZipFile(path) as archive:
            entries = [i for i in archive.infolist()
                       if not i.is_dir() and Path(i.filename).suffix.lower() in FONT_EXTENSIONS
                       and "__MACOSX" not in i.filename]
            if not entries:
                raise ValueError("This ZIP contains no TTF, OTF or TTC fonts.")
            if (len(entries) > 60 or
                    sum(i.file_size for i in entries) > 100 * 1024 * 1024 or
                    any(not 0 < i.file_size <= MAX_FONT_BYTES for i in entries)):
                raise ValueError("Font ZIP is too large. Import a smaller archive or individual fonts.")
            for info in entries:
                with archive.open(info) as handle:
                    data = handle.read(MAX_FONT_BYTES + 1)
                for name in _import_bytes(Path(info.filename), data, notify=False):
                    if name not in names:
                        names.append(name)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise ValueError("Could not read the downloaded font ZIP.") from exc
    finally:
        if notify:
            font_events().changed.emit()
    return names

def load_saved_fonts():
    """Call after QApplication exists, before opening a saved project."""
    try:
        FONTS_DIR.mkdir(parents=True, exist_ok=True)
        paths = list(FONTS_DIR.iterdir())
    except OSError as exc:
        print("Font directory unavailable:", exc, file=sys.stderr)
        return
    for path in sorted(paths):
        if path.is_file() and path.suffix.lower() in FONT_EXTENSIONS:
            try:
                _register(path)
            except (ValueError, OSError) as exc:
                print("Skipping saved font:", exc, file=sys.stderr)
    font_events().changed.emit()

def _catalog_folder(key):
    if key not in {entry[0] for entry in FONT_CATALOG}:
        raise ValueError("Unknown font pack entry.")
    return FONT_PACK / key

def _catalog_files(key):
    folder = _catalog_folder(key)
    files = sorted(p for p in folder.iterdir()
                   if p.is_file() and p.suffix.lower() in FONT_EXTENSIONS) if folder.is_dir() else []
    if not files:
        raise ValueError("Font pack files are missing. Re-extract the update ZIP.")
    return files

def catalog_installed(key):
    try:
        return all(str(_destination(p, _font_data(p)).resolve()) in _REGISTERED
                   for p in _catalog_files(key))
    except (ValueError, OSError):
        return False

def install_catalog_font(key, *, notify=True):
    """Install all provided faces (regular/bold/italic) with their license."""
    family_names = []
    folder = _catalog_folder(key)
    for file in _catalog_files(key):
        for name in import_font(file, notify=False):
            if name not in family_names:
                family_names.append(name)
    # Preserve original copyright notices even outside the app installation.
    licenses = FONTS_DIR / "Licenses"
    licenses.mkdir(parents=True, exist_ok=True)
    for file in folder.iterdir():
        if file.is_file() and file.name in ("OFL.txt", "LICENSE.txt"):
            (licenses / (key + "-" + file.name)).write_bytes(file.read_bytes())
    if notify:
        font_events().changed.emit()
    return family_names

def import_style(path):
    with open(path, "r", encoding="utf-8") as file:
        data = json.load(file)
    if not isinstance(data, dict):
        raise ValueError("Invalid text style")
    style = DEFAULT_TEXT_STYLE.copy()
    for key in DEFAULT_TEXT_STYLE:
        if key in data:
            style[key] = data[key]
    return style

def export_style(path, style):
    with open(path, "w", encoding="utf-8") as file:
        json.dump(style, file, indent=4, ensure_ascii=False)
