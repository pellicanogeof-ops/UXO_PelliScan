# -*- coding: utf-8 -*-
"""
UXO_DP_dialog.py
Main window of the UXO_PelliScan plugin (UXO Clearance & Removal - DP).

Tabs
  1. Import XYZ      - QGIS "Add Delimited Text Layer" -> editable layers,
                       max coil strength pop-up, merge, save .xyz (+ header)
  2. Interpolate     - QGIS Processing interpolation (IDW / TIN) and
     & Smooth          smoothing (GRASS r.neighbors or built-in Gaussian);
                       results are TEMPORARY layers until you save them
  3. Export & Chart  - map view to GeoTIFF / PDF / PNG with resolution
                       options, Layout Manager and a ready chart layout

Nothing is written to disk unless you ask: imported / merged points and
interpolated / smoothed grids are temporary layers; "Save .xyz" and
"Save raster as GeoTIFF..." ask where to save (starting in the last folder
you saved to).

All point and raster results are styled with the inverted Magma ramp,
except ALTITUDE data (file/layer name contains "alt" or "altitude"), which
is classified Good / Reasonable / Bad (green / yellow / red).

Folder Sync: mirrors a folder on the PC as layer groups in the QGIS Layers
panel (groups only - no files are loaded or changed).

"""

import math
import os
import re
import tempfile
from functools import partial

from qgis.PyQt.QtCore import Qt, QSize, QTimer, QUrl, QUrlQuery
from qgis.PyQt.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter
from qgis.PyQt.QtWidgets import (
    QAction,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qgis.core import (
    Qgis,
    QgsMessageLog,
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsColorRampShader,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsFeatureRequest,
    QgsExpression,
    QgsFieldProxyModel,
    QgsGeometry,
    QgsGradientColorRamp,
    QgsGradientStop,
    QgsGraduatedSymbolRenderer,
    QgsLayerTreeGroup,
    QgsLayerTreeLayer,
    QgsLayoutItemLabel,
    QgsLayoutItemLegend,
    QgsLayoutItemMap,
    QgsLayoutItemPage,
    QgsLayoutItemPicture,
    QgsLayoutItemScaleBar,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsMapLayerProxyModel,
    QgsMapRendererTask,
    QgsMapSettings,
    QgsMarkerSymbol,
    QgsPointXY,
    QgsPrintLayout,
    QgsProcessingFeedback,
    QgsProcessingUtils,
    QgsProject,
    QgsProviderRegistry,
    QgsRasterBandStats,
    QgsRasterLayer,
    QgsRasterShader,
    QgsRendererCategory,
    QgsRendererRange,
    QgsScaleCalculator,
    QgsSettings,
    QgsSingleBandPseudoColorRenderer,
    QgsStyle,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.gui import (
    QgsFieldComboBox,
    QgsFileWidget,
    QgsMapLayerComboBox,
    QgsProjectionSelectionWidget,
    QgsScaleWidget,
)

try:
    from qgis import processing
except ImportError:  # older QGIS 3.x
    import processing

from .raster_smooth import gaussian_smooth_file



def log_skipped(what, exc):
    """Record an optional step that could not run in the QGIS log
    (View > Panels > Log Messages, tab "UXO_PelliScan") instead of
    hiding the error. The plugin carries on without that step."""
    QgsMessageLog.logMessage("{} skipped: {}".format(what, exc),
                             "UXO_PelliScan", Qgis.Info)

SETTINGS_KEY = "UXO_PelliScan/"

INTERP_METHODS = [
    ("IDW (Inverse Distance Weighting)", "qgis:idwinterpolation", None),
    ("TIN - Linear", "qgis:tininterpolation", 0),
    ("TIN - Clough-Tocher (cubic)", "qgis:tininterpolation", 1),
]

# GRASS provider was renamed grass7 -> grass in QGIS 3.36
GRASS_NEIGHBORS_IDS = ("grass:r.neighbors", "grass7:r.neighbors")
BUILTIN_SMOOTH = "builtin"

EXPORT_FORMATS = [
    ("GeoTIFF (*.tif + *.tfw)", "tif", "GeoTIFF (*.tif *.tiff)"),
    ("PDF (*.pdf)", "PDF", "PDF (*.pdf)"),
    ("PNG (*.png)", "png", "PNG (*.png)"),
]

PAGE_SIZES = [
    ("A4 landscape", "A4", QgsLayoutItemPage.Landscape),
    ("A3 landscape", "A3", QgsLayoutItemPage.Landscape),
    ("A4 portrait", "A4", QgsLayoutItemPage.Portrait),
    ("A3 portrait", "A3", QgsLayoutItemPage.Portrait),
]

XYZ_SEPARATORS = [
    ("Tab", "\t"),
    ("Space", " "),
    ("Comma ( , )", ","),
    ("Semicolon ( ; )", ";"),
]

# custom properties stored on layers
PROP_SOURCE = "uxo/source_path"   # original imported file
PROP_XYZ = "uxo/xyz_path"         # last saved .xyz
PROP_MERGED = "uxo/merged"
PROP_KIND = "uxo/kind"            # "altitude" for altitude data
PROP_HINT_DIR = "uxo/hint_dir"    # folder to suggest when saving

# ---- altitude above seabed classes (m): (from, to, colour, label) ----
ALT_CLASSES = [
    (0.1, 1.0, "#33a02c", "Good"),
    (1.0, 1.5, "#ffd92f", "Reasonable"),
    (1.5, 3.0, "#e31a1c", "Bad"),
]
ALT_OUT_COLOUR = "#b0b0b0"        # outside 0.1 - 3 m
ALT_NAME_RE = re.compile(r"(?<![a-z])alt(itude)?(?![a-z])")

XYZ_MEMORY_URI = ("Point?field=X:double&field=Y:double&field=Z:double"
                  "&field=Source:string(254)&index=yes")

VALUES_PER_COLOUR = 3     # categorized points: 3 values share one colour
MAX_CATEGORIES = 2000     # above this, more values per colour (speed)

MAX_CELLS = 25_000_000
MAX_EXPORT_PX = 20000

# Magma (matplotlib) already reversed: light yellow -> black
_MAGMA_INV = ["#fcfdbf", "#fec287", "#fb8761", "#e55064", "#b5367a",
              "#812581", "#4f127b", "#1c1044", "#000004"]

Z_NAME_HINTS = ("intensity", "coil", "signal", "strength", "amplitude",
                "value", "z")
NOT_Z_NAMES = {"x", "y", "e", "n", "east", "north", "easting", "northing",
               "lon", "lat", "longitude", "latitude", "fid", "id"}


# =========================================================================
# Styling helpers
# =========================================================================
def inverted_magma():
    """Return a new inverted Magma colour ramp."""
    ramp = QgsStyle.defaultStyle().colorRamp("Magma")
    if ramp is not None and hasattr(ramp, "invert"):
        ramp.invert()
        return ramp
    n = len(_MAGMA_INV) - 1
    stops = [QgsGradientStop(i / n, QColor(c))
             for i, c in enumerate(_MAGMA_INV[1:-1], start=1)]
    return QgsGradientColorRamp(QColor(_MAGMA_INV[0]),
                                QColor(_MAGMA_INV[-1]), False, stops)


def style_points(layer, field, per_colour=VALUES_PER_COLOUR):
    """Categorized renderer on `field` (the Z column) with inverted Magma.
    Sorted unique values are grouped `per_colour` at a time, each group
    being one category (one colour)."""
    idx = layer.fields().indexOf(field)
    pairs = []
    for v in layer.uniqueValues(idx):
        num = None if isinstance(v, bool) else to_float(v)
        if num is not None:
            pairs.append((num, v))
    if not pairs:
        return 0
    pairs.sort(key=lambda p: p[0])
    per = max(per_colour, int(math.ceil(len(pairs) / float(MAX_CATEGORIES))))
    groups = [pairs[i:i + per] for i in range(0, len(pairs), per)]

    base = QgsMarkerSymbol.createSimple({
        "name": "circle",
        "size": "1.8",
        "outline_color": "35,35,35,120",
        "outline_width": "0.1",
    })
    ramp = inverted_magma()
    n = len(groups)
    cats = []
    for i, grp in enumerate(groups):
        sym = base.clone()
        sym.setColor(ramp.color(i / (n - 1) if n > 1 else 0.0))
        if len(grp) == 1:
            value, label = grp[0][1], "{:.2f}".format(grp[0][0])
        else:
            value = [p[1] for p in grp]
            label = "{:.2f} - {:.2f}".format(grp[0][0], grp[-1][0])
        cats.append(QgsRendererCategory(value, sym, label))

    renderer = QgsCategorizedSymbolRenderer(field, cats)
    renderer.setSourceSymbol(base.clone())
    renderer.setSourceColorRamp(inverted_magma())
    layer.setRenderer(renderer)
    layer.triggerRepaint()
    return n


def _alt_label(lo, hi, text):
    return "{}  {:.2f} - {:.2f} m".format(text, lo, hi)


def style_altitude_points(layer, field):
    """Graduated: Good / Reasonable / Bad + grey outside the range.
    The first matching class wins, so 1.0 m is Good and 1.5 m Reasonable."""
    base = QgsMarkerSymbol.createSimple({
        "name": "circle",
        "size": "1.8",
        "outline_color": "35,35,35,120",
        "outline_width": "0.1",
    })
    lo_all, hi_all = ALT_CLASSES[0][0], ALT_CLASSES[-1][1]
    ranges = []
    for lo, hi, colour, text in ALT_CLASSES:
        sym = base.clone()
        sym.setColor(QColor(colour))
        ranges.append(QgsRendererRange(lo, hi, sym, _alt_label(lo, hi, text)))
    for lo, hi, text in (
            (-1e9, lo_all, "Out of range  < {:.2f} m".format(lo_all)),
            (hi_all, 1e9, "Out of range  > {:.2f} m".format(hi_all))):
        sym = base.clone()
        sym.setColor(QColor(ALT_OUT_COLOUR))
        ranges.append(QgsRendererRange(lo, hi, sym, text))

    expr = "to_real({})".format(QgsExpression.quotedColumnRef(field))
    renderer = QgsGraduatedSymbolRenderer(expr, ranges)
    renderer.setSourceSymbol(base.clone())
    layer.setRenderer(renderer)
    layer.setCustomProperty(PROP_KIND, "altitude")
    layer.triggerRepaint()
    return len(ALT_CLASSES)


def style_altitude_raster(layer):
    lo_all, hi_all = ALT_CLASSES[0][0], ALT_CLASSES[-1][1]
    Item = QgsColorRampShader.ColorRampItem
    items = [Item(math.nextafter(lo_all, -math.inf), QColor(ALT_OUT_COLOUR),
                  "Out of range  < {:.2f} m".format(lo_all))]
    for lo, hi, colour, text in ALT_CLASSES:
        items.append(Item(hi, QColor(colour), _alt_label(lo, hi, text)))
    items.append(Item(math.inf, QColor(ALT_OUT_COLOUR),
                      "Out of range  > {:.2f} m".format(hi_all)))

    fn = QgsColorRampShader(lo_all, hi_all)
    fn.setColorRampType(QgsColorRampShader.Discrete)
    fn.setColorRampItemList(items)
    shader = QgsRasterShader()
    shader.setRasterShaderFunction(fn)

    prov = layer.dataProvider()
    renderer = QgsSingleBandPseudoColorRenderer(prov, 1, shader)
    renderer.setClassificationMin(lo_all)
    renderer.setClassificationMax(hi_all)
    layer.setRenderer(renderer)
    layer.setCustomProperty(PROP_KIND, "altitude")
    layer.triggerRepaint()
    stats = prov.bandStatistics(
        1, QgsRasterBandStats.Min | QgsRasterBandStats.Max)
    return stats.minimumValue, stats.maximumValue


def is_altitude_layer(layer):
    """Altitude data: flagged by the plugin, or 'alt'/'altitude' as a word
    in the layer name or its file name (e.g. TSS_Altitude.xyz)."""
    if layer is None:
        return False
    if layer.customProperty(PROP_KIND) == "altitude":
        return True
    names = [layer.name()]
    for prop in (PROP_SOURCE, PROP_XYZ):
        p = layer.customProperty(prop)
        if p:
            names.append(os.path.basename(p))
    return any(ALT_NAME_RE.search(n.lower()) for n in names if n)


def set_two_decimal_legend(fn):
    """Continuous (gradient) raster legends: numbers with 2 decimals."""
    try:
        from qgis.core import (QgsBasicNumericFormat,
                               QgsColorRampLegendNodeSettings)
        nf = QgsBasicNumericFormat()
        nf.setNumberDecimalPlaces(2)
        nf.setShowTrailingZeros(True)
        ls = QgsColorRampLegendNodeSettings()
        ls.setNumericFormat(nf)
        fn.setLegendSettings(ls)
    except Exception as exc:       # older QGIS: item labels are enough
        log_skipped("Two-decimal legend format (older QGIS)", exc)


def style_raster(layer):
    prov = layer.dataProvider()
    stats = prov.bandStatistics(
        1, QgsRasterBandStats.Min | QgsRasterBandStats.Max)
    vmin, vmax = stats.minimumValue, stats.maximumValue

    fn = QgsColorRampShader(vmin, vmax, inverted_magma())
    fn.classifyColorRamp(10)
    items = fn.colorRampItemList()
    for it in items:                       # labels with 2 decimals
        it.label = "{:.2f}".format(it.value)
    fn.setColorRampItemList(items)
    set_two_decimal_legend(fn)
    shader = QgsRasterShader()
    shader.setRasterShaderFunction(fn)

    renderer = QgsSingleBandPseudoColorRenderer(prov, 1, shader)
    renderer.setClassificationMin(vmin)
    renderer.setClassificationMax(vmax)
    layer.setRenderer(renderer)
    layer.triggerRepaint()
    return vmin, vmax


# =========================================================================
# Layer helpers
# =========================================================================
def layer_file_path(layer):
    """Path of the file behind a layer (works for delimited text, ogr, gdal)."""
    try:
        parts = QgsProviderRegistry.instance().decodeUri(
            layer.providerType(), layer.source())
        path = parts.get("path") or ""
        if path.startswith("file:"):
            path = QUrl(path).toLocalFile()
        if path:
            return path
    except Exception as exc:
        log_skipped("Reading the file path from the layer source", exc)
    src = layer.source().split("|")[0]
    if src.startswith("file:"):
        src = QUrl(src).toLocalFile()
    return src


def layer_dir_and_base(layer):
    path = layer_file_path(layer)
    if path and os.path.isdir(os.path.dirname(path)):
        return os.path.dirname(path), os.path.splitext(os.path.basename(path))[0]
    return tempfile.gettempdir(), layer.name()


def remove_layers_with_file(path):
    """Unload layers that use `path` (Windows locks open files)."""
    target = os.path.normcase(os.path.abspath(path))
    for lyr in list(QgsProject.instance().mapLayers().values()):
        p = layer_file_path(lyr)
        if p and os.path.normcase(os.path.abspath(p)) == target:
            QgsProject.instance().removeMapLayer(lyr.id())


def to_float(v):
    try:
        return float(str(v).strip().replace(",", ".")) if isinstance(v, str) \
            else float(v)
    except (TypeError, ValueError):
        return None


def field_is_numberlike(layer, idx):
    """True if the field is numeric or its first values parse as numbers
    (delimited text layers may hold numbers as text)."""
    if layer.fields()[idx].isNumeric():
        return True
    req = QgsFeatureRequest().setSubsetOfAttributes([idx]).setLimit(5)
    vals = [to_float(f[idx]) for f in layer.getFeatures(req)]
    return bool(vals) and all(v is not None for v in vals)


def delimited_xy_names(layer):
    if layer.providerType() != "delimitedtext":
        return "", ""
    q = QUrlQuery(QUrl(layer.source()))
    return q.queryItemValue("xField"), q.queryItemValue("yField")


def guess_z_field(layer):
    """Z = 3rd column when possible, otherwise the first number-like
    column that is not X / Y."""
    if layer.fields().indexOf("Z") >= 0 and layer.providerType() == "memory":
        return "Z"
    x_name, y_name = delimited_xy_names(layer)
    names = [f.name() for f in layer.fields()]
    cands = [i for i, n in enumerate(names)
             if n not in (x_name, y_name) and n.lower() not in NOT_Z_NAMES
             and field_is_numberlike(layer, i)]
    if 2 in cands:
        return names[2]
    for hint in Z_NAME_HINTS:
        for i in cands:
            if hint in names[i].lower():
                return names[i]
    return names[cands[0]] if cands else None


def _split_line(line, delim):
    return line.split() if delim is None else \
        [s.strip() for s in line.split(delim)]


def read_xyz_file(path, x_col=0, y_col=1, z_col=None):
    """Read X/Y/Z straight from a text file (header lines are skipped).
    Returns (rows, z_col, skipped)."""
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        lines = [ln.strip() for ln in fh if ln.strip()]
    if not lines:
        return [], z_col, 0
    first = lines[0]
    delim = "\t" if "\t" in first else ";" if ";" in first else \
        "," if "," in first else None

    if z_col is None:
        ncols = len(_split_line(lines[-1], delim))
        others = [i for i in range(ncols) if i not in (x_col, y_col)]
        z_col = 2 if 2 in others else (others[0] if others else None)
    if z_col is None:
        return [], None, len(lines)

    rows, skipped = [], 0
    need = max(x_col, y_col, z_col)
    for ln in lines:
        tok = _split_line(ln, delim)
        if len(tok) <= need:
            skipped += 1
            continue
        x, y, z = to_float(tok[x_col]), to_float(tok[y_col]), to_float(tok[z_col])
        if None in (x, y, z):
            skipped += 1
            continue
        rows.append((x, y, z))
    return rows, z_col, skipped


X_NAMES = {"x", "e", "east", "easting", "x_coord", "xcoord", "lon", "longitude"}
Y_NAMES = {"y", "n", "north", "northing", "y_coord", "ycoord", "lat", "latitude"}


def detect_xyz_columns(path):
    """Guess the X, Y, Z columns of a text file. Header names are used when
    present (X / E / Easting, Y / N / Northing, Z / intensity / ...),
    otherwise columns 1, 2, 3. Returns (x, y, z, has_header) or None."""
    lines = []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for ln in fh:
            if ln.strip():
                lines.append(ln.strip())
            if len(lines) >= 20:
                break
    if not lines:
        return None
    first = lines[0]
    delim = "\t" if "\t" in first else ";" if ";" in first else \
        "," if "," in first else None
    tok = _split_line(first, delim)
    has_header = any(to_float(s) is None for s in tok[:3])
    ncols = len(_split_line(lines[-1], delim))

    x, y, z = 0, 1, None
    if has_header:
        names = [s.strip().strip('"').lower() for s in tok]
        xi = next((i for i, n in enumerate(names) if n in X_NAMES), None)
        yi = next((i for i, n in enumerate(names) if n in Y_NAMES), None)
        if xi is not None and yi is not None:
            x, y = xi, yi
        others = [i for i in range(len(names)) if i not in (x, y)]
        for hint in Z_NAME_HINTS:
            z = next((i for i in others
                      if (names[i] == hint if len(hint) == 1
                          else hint in names[i])), None)
            if z is not None:
                break
    if z is None:
        others = [i for i in range(ncols) if i not in (x, y)]
        z = 2 if 2 in others else (others[0] if others else None)
    if z is None:
        return None
    return x, y, z, has_header


# ---------------- folder sync ----------------
MAX_SYNC_FOLDERS = 2000
PROP_GROUP_FOLDER = "uxo/folder"    # folder a layer group mirrors


PROP_BASE_NAME = "uxo/base_name"    # original file name of an imported layer
# words shortened in layer names (TSS_Altitude -> TSS_ALT); others kept
FILE_WORD_CODES = {"altitude": "ALT"}
_FOLDER_SPLIT = re.compile(r"[\s_\-\.]+")


def folder_code(name):
    """Group / folder name -> code: Target_A1 -> TA1, As-Found -> AF.
    Words with numbers and short acronyms are kept, others give their
    initial; a separate number joins the word before (Target 7 -> T7)."""
    codes = []
    for w in (w for w in _FOLDER_SPLIT.split(name) if w):
        if w.isdigit() and codes:
            codes[-1] += w
        elif any(c.isdigit() for c in w) or (w.isupper() and len(w) <= 5):
            codes.append(w.upper())
        else:
            codes.append(w[0].upper())
    return "".join(codes)


def file_code(base):
    """File name -> code: TSS_Altitude -> TSS_ALT, TSS_Coil1 -> TSS_Coil1."""
    words = [w for w in re.split(r"[\s_]+", base) if w]
    return "_".join(FILE_WORD_CODES.get(w.lower(), w) for w in words)


def safe_filename(name):
    return re.sub(r'[<>:"/\\|?*]', "_", name).strip() or "result"


# ---------------- colour bar image ----------------
def render_colorbar(path, title, dpi=300, vertical=True, transparent=False,
                    continuous=None, classes=None, n_ticks=6):
    """Draw a colour bar and save it as TIFF.
    continuous = (vmin, vmax, color_at) where color_at(t) -> QColor, t 0..1
    classes    = [(label, QColor), ...] (top to bottom / left to right)."""
    px = lambda cm: max(1, int(round(cm / 2.54 * dpi)))
    pt = lambda p: max(1, int(round(p * dpi / 72.0)))

    font = QFont("Arial")
    font.setPixelSize(pt(9))
    tfont = QFont("Arial")
    tfont.setPixelSize(pt(10))
    tfont.setBold(True)
    fm, tfm = QFontMetrics(font), QFontMetrics(tfont)

    def tw(fmetrics, s):
        return fmetrics.horizontalAdvance(s) if hasattr(
            fmetrics, "horizontalAdvance") else fmetrics.width(s)

    m = px(0.3)                      # margin
    thick = px(0.6)                  # bar thickness
    length = px(8.0)                 # bar length
    tick = px(0.15)
    gap = px(0.1)

    if continuous is not None:
        vmin, vmax, color_at = continuous
        vals = [vmin + (vmax - vmin) * i / (n_ticks - 1) for i in range(n_ticks)]
        labels = ["{:.2f}".format(v) for v in vals]
    else:
        labels = [c[0] for c in classes]
    lab_w = max(tw(fm, s) for s in labels)
    title_w, title_h = tw(tfm, title), tfm.height() if title else 0

    if vertical:
        if continuous is not None:
            w = m + thick + tick + gap + lab_w + m
            h = m + title_h + gap * 2 + fm.height() // 2 + length + \
                fm.height() // 2 + m
        else:
            box = thick
            w = m + box + gap * 2 + lab_w + m
            h = m + title_h + gap * 2 + len(classes) * (box + gap) + m
        w = max(w, m + title_w + m)
    else:
        if continuous is not None:
            w = m + lab_w // 2 + length + lab_w // 2 + m
            h = m + title_h + gap * 2 + thick + tick + gap + fm.height() + m
        else:
            box = thick
            cell = max(box, lab_w) + gap * 3
            w = m + cell * len(classes) + m
            h = m + title_h + gap * 2 + box + gap + fm.height() + m
        w = max(w, m + title_w + m)

    img = QImage(int(w), int(h), QImage.Format_ARGB32)
    img.fill(QColor(0, 0, 0, 0) if transparent else QColor("white"))
    dpm = int(round(dpi / 0.0254))
    img.setDotsPerMeterX(dpm)
    img.setDotsPerMeterY(dpm)

    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    p.setPen(QColor("black"))
    y0 = m
    if title:
        p.setFont(tfont)
        p.drawText(m, y0 + tfm.ascent(), title)
        y0 += title_h + gap * 2
    p.setFont(font)

    if continuous is not None:
        if vertical:
            top = y0 + fm.height() // 2
            for i in range(length):
                t = 1.0 - i / float(length - 1)      # top = maximum
                p.fillRect(m, top + i, thick, 1, color_at(t))
            p.setPen(QColor("black"))
            p.drawRect(m, top, thick - 1, length - 1)
            for v, s in zip(vals, labels):
                t = (v - vmin) / (vmax - vmin) if vmax > vmin else 0.0
                yy = top + int(round((1.0 - t) * (length - 1)))
                p.drawLine(m + thick, yy, m + thick + tick, yy)
                p.drawText(m + thick + tick + gap,
                           yy + fm.ascent() // 2 - 1, s)
        else:
            left = m + lab_w // 2
            for i in range(length):
                p.fillRect(left + i, y0, 1, thick, color_at(i / float(length - 1)))
            p.setPen(QColor("black"))
            p.drawRect(left, y0, length - 1, thick - 1)
            for v, s in zip(vals, labels):
                t = (v - vmin) / (vmax - vmin) if vmax > vmin else 0.0
                xx = left + int(round(t * (length - 1)))
                p.drawLine(xx, y0 + thick, xx, y0 + thick + tick)
                p.drawText(xx - tw(fm, s) // 2,
                           y0 + thick + tick + gap + fm.ascent(), s)
    else:
        for i, (s, col) in enumerate(classes):
            if vertical:
                bx, by = m, y0 + i * (box + gap)
                p.fillRect(bx, by, box, box, col)
                p.drawRect(bx, by, box - 1, box - 1)
                p.drawText(bx + box + gap * 2,
                           by + box // 2 + fm.ascent() // 2 - 1, s)
            else:
                cx = m + i * cell + cell // 2
                p.fillRect(cx - box // 2, y0, box, box, col)
                p.drawRect(cx - box // 2, y0, box - 1, box - 1)
                p.drawText(cx - tw(fm, s) // 2, y0 + box + gap + fm.ascent(), s)
    p.end()
    if not img.save(path, "TIFF"):
        raise IOError("Could not write {}".format(path))
    return int(w), int(h)


def write_world_file(img_path, x_left, y_top, px_x, px_y, crs=None):
    """Write the world file (.tfw / .pgw) and a .prj next to an image.
    x_left / y_top = outer corner of the upper-left pixel."""
    base, ext = os.path.splitext(img_path)
    wext = {".tif": ".tfw", ".tiff": ".tfw", ".png": ".pgw",
            ".jpg": ".jgw"}.get(ext.lower(), ".wld")
    with open(base + wext, "w", encoding="ascii", newline="\n") as f:
        f.write("\n".join("{:.10f}".format(v) for v in (
            px_x, 0.0, 0.0, -px_y, x_left + px_x / 2.0, y_top - px_y / 2.0))
            + "\n")
    if crs is not None and crs.isValid():
        try:
            from qgis.core import QgsCoordinateReferenceSystem as _C
            wkt = crs.toWkt(_C.WKT1_ESRI)
        except Exception:
            wkt = crs.toWkt()
        with open(base + ".prj", "w", encoding="utf-8") as f:
            f.write(wkt)
    return base + wext


def is_under(path, root):
    if not path or not root:
        return False
    p = os.path.normcase(os.path.abspath(path))
    r = os.path.normcase(os.path.abspath(root)).rstrip("\\/")
    return p == r or p.startswith(r + os.sep)


def rel_dirs_of(path, root):
    rel = os.path.relpath(os.path.dirname(path), root)
    return [] if rel in (".", "") else [d for d in re.split(r"[\\/]", rel) if d]


def norm_path(path):
    return os.path.normcase(os.path.abspath(path)) if path else ""


class HeaderEdit(QPlainTextEdit):
    """Header box: Shift+Enter adds a new line, Enter alone does nothing."""

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self.setPlainText(text)
        self.setTabChangesFocus(True)
        self.setFixedHeight(self.fontMetrics().lineSpacing() * 3 + 12)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if event.modifiers() & Qt.ShiftModifier:
                self.insertPlainText("\n")
            event.accept()
            return
        super().keyPressEvent(event)


def is_point_layer(layer):
    return (isinstance(layer, QgsVectorLayer)
            and layer.geometryType() == QgsWkbTypes.PointGeometry)


def is_xyz_memory_layer(layer):
    names = [f.name() for f in layer.fields()]
    return layer.providerType() == "memory" and \
        names[:4] == ["X", "Y", "Z", "Source"]


def layer_output_base(layer):
    """Folder + base name for files derived from `layer`:
    the saved .xyz first, then the original imported file."""
    if layer is not None:
        for prop in (PROP_XYZ, PROP_SOURCE):
            p = layer.customProperty(prop)
            if p and os.path.isdir(os.path.dirname(p)):
                return (os.path.dirname(p),
                        os.path.splitext(os.path.basename(p))[0])
    return layer_dir_and_base(layer)


def new_xyz_memory_layer(crs, name):
    lyr = QgsVectorLayer(XYZ_MEMORY_URI, name, "memory")
    lyr.setCrs(crs)
    return lyr


def copy_points_xyz(src, dst, z_field, source_name, transform=None):
    """Append the points of `src` to an X/Y/Z/Source memory layer."""
    z_idx = src.fields().indexOf(z_field)
    s_idx = src.fields().indexOf("Source")
    feats = []
    for f in src.getFeatures():
        g = f.geometry()
        if g is None or g.isEmpty():
            continue
        z = to_float(f[z_idx])
        if z is None:
            continue
        if transform is not None:
            g = QgsGeometry(g)
            g.transform(transform)
        pt = g.asPoint() if not g.isMultipart() else g.centroid().asPoint()
        name = source_name
        if s_idx >= 0:
            v = f[s_idx]
            if v and str(v) != "NULL":
                name = str(v)
        nf = QgsFeature(dst.fields())
        nf.setGeometry(QgsGeometry.fromPointXY(pt))
        nf.setAttributes([pt.x(), pt.y(), z, name])
        feats.append(nf)
    dst.dataProvider().addFeatures(feats)
    dst.updateExtents()
    return len(feats)


class MaxZDialog(QDialog):
    """Small pop-up with the X, Y, Z of the maximum - selectable / copyable."""

    def __init__(self, x, y, z, dec, layer_name, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Maximum Z - " + layer_name)
        self._text = "{1:.{0}f}\t{2:.{0}f}\t{3:.2f}".format(dec, x, y, z)

        lay = QFormLayout(self)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.Monospace)
        mono.setPointSize(11)
        for label, val in (("X", "{:.{d}f}".format(x, d=dec)),
                           ("Y", "{:.{d}f}".format(y, d=dec)),
                           ("Z", "{:.2f}".format(z))):
            ed = QLineEdit(val)
            ed.setReadOnly(True)
            ed.setFont(mono)
            ed.setMinimumWidth(180)
            lay.addRow(label + ":", ed)

        row = QHBoxLayout()
        self.btn_copy = QPushButton("Copy XYZ")
        self.btn_copy.setDefault(True)
        self.btn_copy.clicked.connect(self._copy)
        btn_ok = QPushButton("Close")
        btn_ok.clicked.connect(self.accept)
        row.addWidget(self.btn_copy)
        row.addWidget(btn_ok)
        lay.addRow(row)

    def _copy(self):
        QApplication.clipboard().setText(self._text)
        self.btn_copy.setText("Copied")


# =========================================================================
# Dialog
# =========================================================================
class UXO_DPDialog(QDialog):

    def __init__(self, iface, parent=None):
        super().__init__(parent or iface.mainWindow())
        self.iface = iface
        self.settings = QgsSettings()
        self._waiting_import = False
        self._tasks = []

        self.setWindowTitle("UXO Automation PRO - Data Processing")
        self.setMinimumWidth(600)

        main = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_import_tab(), "Import XYZ")
        self.tabs.addTab(self._build_interp_tab(), "Interpolate && Smooth")
        self.tabs.addTab(self._build_export_tab(), "Export && Charting")
        self.tabs.addTab(self._build_structure_tab(), "Folder Sync")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        main.addWidget(self.tabs)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(140)
        main.addWidget(self.log)

        btns = QHBoxLayout()
        btn_clear = QPushButton("Clear log")
        btn_clear.clicked.connect(self.log.clear)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.close)
        btns.addWidget(btn_clear)
        btns.addStretch()
        btns.addWidget(btn_close)
        main.addLayout(btns)

        self._restore_settings()
        self._refresh_smooth_methods()
        QgsProject.instance().layerTreeRoot().addedChildren.connect(
            self._on_tree_added)

    # ---------------------------------------------------------------------
    # common
    # ---------------------------------------------------------------------
    def _log(self, msg):
        self.log.appendPlainText(msg)
        QApplication.processEvents()

    def _error(self, msg):
        self._log("ERROR: " + msg)
        QMessageBox.warning(self, "UXO Automation", msg)

    def cleanup(self):
        """Called by the plugin on unload."""
        self._stop_waiting_import()
        try:
            QgsProject.instance().layerTreeRoot().addedChildren.disconnect(
                self._on_tree_added)
        except TypeError:
            pass

    def _restore_settings(self):
        s = self.settings
        g = lambda k, d, t: s.value(SETTINGS_KEY + k, d, type=t)
        self.chk_popup.setChecked(g("popup", True, bool))
        self.cmb_xyz_sep.setCurrentIndex(g("xyz_sep", 0, int))
        self.sp_xyz_dec.setValue(g("xyz_dec", 2, int))
        self.chk_xyz_header.setChecked(g("xyz_header", False, bool))
        self.ed_xyz_header.setEnabled(self.chk_xyz_header.isChecked())
        self.ed_xyz_header.setPlainText(g("xyz_header_text", "X,Y,Z", str))
        crs_id = g("import_crs", "", str)
        crs = QgsCoordinateReferenceSystem(crs_id) if crs_id else \
            QgsProject.instance().crs()
        if crs.isValid():
            self.crs_import.setCrs(crs)
        self.chk_autosave.setChecked(g("autosave", True, bool))
        self.chk_rename_groups.setChecked(g("rename_in_groups", True, bool))
        self.sp_cb_dpi.setValue(g("cb_dpi", 300, int))
        self.cmb_cb_orient.setCurrentIndex(g("cb_orient", 0, int))
        self.chk_cb_transparent.setChecked(g("cb_transparent", False, bool))
        self.chk_cb_add.setChecked(g("cb_add", True, bool))
        root = g("struct_root", "", str)
        if root and os.path.isdir(root):
            self.root_dir.setFilePath(root)
        self.cmb_method.setCurrentIndex(g("method", 0, int))
        self.sp_power.setValue(g("power", 2.0, float))
        self.sp_pixel.setValue(g("pixel", 0.1, float))
        self.sp_radius.setValue(g("smooth_radius", 2, int))
        self.sp_sigma.setValue(g("smooth_sigma", 1.0, float))
        self.sp_dpi.setValue(g("dpi", 300, int))
        self.cmb_format.setCurrentIndex(g("format", 0, int))

    def _save_settings(self):
        s = self.settings
        for key, val in (
            ("popup", self.chk_popup.isChecked()),
            ("xyz_sep", self.cmb_xyz_sep.currentIndex()),
            ("xyz_dec", self.sp_xyz_dec.value()),
            ("xyz_header", self.chk_xyz_header.isChecked()),
            ("xyz_header_text", self.ed_xyz_header.toPlainText()),
            ("import_crs", self.crs_import.crs().authid()),
            ("struct_root", self.root_dir.filePath().strip()),
            ("autosave", self.chk_autosave.isChecked()),
            ("rename_in_groups", self.chk_rename_groups.isChecked()),
            ("cb_dpi", self.sp_cb_dpi.value()),
            ("cb_orient", self.cmb_cb_orient.currentIndex()),
            ("cb_transparent", self.chk_cb_transparent.isChecked()),
            ("cb_add", self.chk_cb_add.isChecked()),
            ("method", self.cmb_method.currentIndex()),
            ("power", self.sp_power.value()),
            ("pixel", self.sp_pixel.value()),
            ("smooth_radius", self.sp_radius.value()),
            ("smooth_sigma", self.sp_sigma.value()),
            ("dpi", self.sp_dpi.value()),
            ("format", self.cmb_format.currentIndex()),
        ):
            s.setValue(SETTINGS_KEY + key, val)

    def showEvent(self, event):
        self._start_waiting_import()
        super().showEvent(event)

    def closeEvent(self, event):
        self._stop_waiting_import()
        self._save_settings()
        super().closeEvent(event)

    def _on_tab_changed(self, idx):
        if idx == 1:
            self._refresh_smooth_methods()
        elif idx == 2:
            self.scale_widget.setScale(self.iface.mapCanvas().scale())
            self._update_export_size()
        elif idx == 3:
            self.preview_structure()

    def _select_point_layer(self, layer, field):
        """Make `layer`/`field` the current choice in tabs 1 and 2."""
        for cmb_l, cmb_f in ((self.cmb_pts, self.cmb_pts_field),
                             (self.cmb_int_layer, self.cmb_int_field)):
            cmb_l.setLayer(layer)
            cmb_f.setLayer(layer)
            if field:
                cmb_f.setField(field)
        self._on_pts_layer_changed(layer)

    # =====================================================================
    # TAB 1 - IMPORT
    # =====================================================================
    def _build_import_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)

        # ---------- import ----------
        grp = QGroupBox("Import XYZ files")
        f = QVBoxLayout(grp)
        info = QLabel(
            "Choose one or more .xyz / .txt / .csv files. The separator, a "
            "header line and the X, Y, Z columns are found automatically "
            "(names like Easting / Northing are recognised, otherwise columns "
            "1, 2, 3). Each file becomes an <b>editable</b> point layer.")
        info.setWordWrap(True)
        f.addWidget(info)
        row_crs = QHBoxLayout()
        row_crs.addWidget(QLabel("CRS:"))
        self.crs_import = QgsProjectionSelectionWidget()
        row_crs.addWidget(self.crs_import, 1)
        f.addLayout(row_crs)
        self.chk_popup = QCheckBox(
            "Show maximum Z (coil strength) after each import")
        f.addWidget(self.chk_popup)
        row_imp = QHBoxLayout()
        self.btn_import = QPushButton("Import .xyz files...")
        self.btn_import.setMinimumHeight(32)
        self.btn_import.clicked.connect(self.import_xyz_files)
        self.btn_add_txt = QPushButton("QGIS Delimited Text tool...")
        self.btn_add_txt.setToolTip(
            "Layer > Add Delimited Text Layer - for files that need manual "
            "settings. The added layer is converted to an editable layer.")
        self.btn_add_txt.clicked.connect(self.open_delimited_text_tool)
        row_imp.addWidget(self.btn_import, 2)
        row_imp.addWidget(self.btn_add_txt, 1)
        f.addLayout(row_imp)
        v.addWidget(grp)

        # ---------- merge ----------
        grp_m = QGroupBox("Merge XYZ layers")
        fm = QVBoxLayout(grp_m)
        self.lst_merge = QListWidget()
        self.lst_merge.setMaximumHeight(110)
        fm.addWidget(self.lst_merge)
        row_m = QHBoxLayout()
        row_m.addWidget(QLabel("Name:"))
        self.ed_merge_name = QLineEdit("merged")
        row_m.addWidget(self.ed_merge_name, 1)
        b_ref = QPushButton("Refresh list")
        b_ref.clicked.connect(lambda: self._refresh_merge_list())
        b_merge = QPushButton("Merge checked")
        b_merge.clicked.connect(self.merge_checked)
        row_m.addWidget(b_ref)
        row_m.addWidget(b_merge)
        fm.addLayout(row_m)
        v.addWidget(grp_m)

        # ---------- selected layer: check + save ----------
        grp2 = QGroupBox("Selected layer - check, edit and save .xyz")
        f2 = QFormLayout(grp2)
        self.cmb_pts = QgsMapLayerComboBox()
        self.cmb_pts.setFilters(QgsMapLayerProxyModel.PointLayer)
        self.cmb_pts_field = QgsFieldComboBox()
        f2.addRow("Point layer:", self.cmb_pts)
        f2.addRow("Z / coil strength:", self.cmb_pts_field)

        row = QHBoxLayout()
        b1 = QPushButton("Make editable copy")
        b1.clicked.connect(self._on_make_editable_clicked)
        b2 = QPushButton("Show max Z")
        b2.clicked.connect(self._on_show_max_clicked)
        b3 = QPushButton("Apply inverse Magma")
        b3.clicked.connect(self._on_style_points_clicked)
        b4 = QPushButton("Altitude classes")
        b4.setToolTip("Good 0.1-1.0 m (green), Reasonable 1.0-1.5 m (yellow), "
                      "Bad 1.5-3.0 m (red)")
        b4.clicked.connect(self._on_style_altitude_clicked)
        for b in (b1, b2, b3, b4):
            row.addWidget(b)
        f2.addRow(row)

        row_fmt = QHBoxLayout()
        self.cmb_xyz_sep = QComboBox()
        for label, _ in XYZ_SEPARATORS:
            self.cmb_xyz_sep.addItem(label)
        self.sp_xyz_dec = QSpinBox()
        self.sp_xyz_dec.setRange(0, 8)
        row_fmt.addWidget(QLabel("Separator:"))
        row_fmt.addWidget(self.cmb_xyz_sep)
        row_fmt.addWidget(QLabel("Decimals:"))
        row_fmt.addWidget(self.sp_xyz_dec)
        row_fmt.addStretch()
        f2.addRow(row_fmt)

        row_hdr = QHBoxLayout()
        self.chk_xyz_header = QCheckBox("Header:")
        self.ed_xyz_header = HeaderEdit("X,Y,Z")
        self.ed_xyz_header.setPlaceholderText(
            "e.g. Easting,Northing,Coil  -  Shift+Enter for a new line")
        self.ed_xyz_header.setToolTip(
            "One or more header lines (Shift+Enter = new line). Commas are "
            "written as the chosen separator.")
        self.chk_xyz_header.toggled.connect(self.ed_xyz_header.setEnabled)
        row_hdr.addWidget(self.chk_xyz_header, 0, Qt.AlignTop)
        row_hdr.addWidget(self.ed_xyz_header, 1)
        f2.addRow(row_hdr)

        b_save = QPushButton("Save .xyz...")
        b_save.setToolTip("Asks where to save. Imported and merged layers are "
                          "temporary until saved.")
        b_save.setMinimumHeight(30)
        b_save.clicked.connect(self.save_xyz)
        f2.addRow(b_save)
        v.addWidget(grp2)
        v.addStretch()

        self.cmb_pts.layerChanged.connect(self._on_pts_layer_changed)
        self._on_pts_layer_changed(self.cmb_pts.currentLayer())
        self._refresh_merge_list()
        return w

    def _on_pts_layer_changed(self, layer):
        self.cmb_pts_field.setLayer(layer)
        if not is_point_layer(layer):
            return
        z = guess_z_field(layer)
        if z:
            self.cmb_pts_field.setField(z)

    # ----- open QGIS tool & catch every new layer -----
    def open_delimited_text_tool(self):
        self._start_waiting_import()
        try:
            self.iface.openDataSourceManagerPage("delimitedtext")
        except AttributeError:
            act = self.iface.mainWindow().findChild(
                QAction, "mActionAddDelimitedText")
            if act is None:
                self._error("Could not open the Delimited Text tool. "
                            "Use Layer > Add Layer > Add Delimited Text Layer.")
                return
            act.trigger()
        self._log("Waiting for delimited text layers...")

    def _start_waiting_import(self):
        if not self._waiting_import:
            QgsProject.instance().layersAdded.connect(self._on_layers_added)
            self._waiting_import = True

    def _stop_waiting_import(self):
        if self._waiting_import:
            try:
                QgsProject.instance().layersAdded.disconnect(
                    self._on_layers_added)
            except TypeError:
                pass
            self._waiting_import = False

    def _on_layers_added(self, layers):
        for lyr in layers:
            if is_point_layer(lyr) and lyr.providerType() == "delimitedtext":
                # let QGIS finish adding the layer before replacing it
                QTimer.singleShot(0, partial(self._process_layer_id, lyr.id()))

    def _process_layer_id(self, layer_id):
        layer = QgsProject.instance().mapLayer(layer_id)
        if layer is None:
            return
        try:
            self.process_imported_layer(layer)
        except Exception:
            import traceback
            self._error("Import of '{}' failed:\n{}".format(
                layer.name(), traceback.format_exc(limit=4)))

    def process_imported_layer(self, layer):
        fields = ", ".join("{} ({})".format(f.name(), f.typeName())
                           for f in layer.fields())
        self._log("New layer '{}' [{}] fields: {}".format(
            layer.name(), layer.providerType(), fields))
        mem = self.make_editable(layer, None, remove_src=True)
        if mem is None:
            return
        self._show_new_point_layer(mem)
        if self.chk_popup.isChecked():
            self.show_max(mem, "Z")

    # ----- direct .xyz import -----
    def _import_crs(self):
        crs = self.crs_import.crs()
        return crs if crs.isValid() else QgsProject.instance().crs()

    def import_xyz_files(self):
        start = self.settings.value(SETTINGS_KEY + "last_import_dir", "",
                                    type=str)
        if not (start and os.path.isdir(start)):
            start = self._structure_root() or os.path.expanduser("~")
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Import XYZ files", start,
            "XYZ files (*.xyz *.txt *.csv *.dat);;All files (*)")
        if not paths:
            return
        if not self._import_crs().isValid():
            self._error("Choose the CRS of the files first.")
            return
        self.settings.setValue(SETTINGS_KEY + "last_import_dir",
                               os.path.dirname(paths[0]))
        self._save_settings()
        last = None
        for path in paths:
            lyr = self.import_xyz_file(path, popup=self.chk_popup.isChecked())
            last = lyr or last
        if last is not None and len(paths) > 1:
            self._refresh_merge_list(check_ids={
                lyr.id() for lyr in QgsProject.instance().mapLayers().values()
                if lyr.customProperty(PROP_SOURCE) and norm_path(
                    lyr.customProperty(PROP_SOURCE)) in
                {norm_path(p) for p in paths}}, only=True)

    def import_xyz_file(self, path, name=None, group=None, popup=False,
                        show=True):
        """Read a text file straight into an editable X/Y/Z layer."""
        try:
            cols = detect_xyz_columns(path)
            if cols is None:
                self._log("ERROR: no X / Y / Z columns found in {}".format(
                    path))
                return None
            xc, yc, zc, has_header = cols
            rows, zc, skipped = read_xyz_file(path, xc, yc, zc)
        except OSError as e:
            self._log("ERROR: cannot read {}: {}".format(path, e))
            return None
        if not rows:
            self._log("ERROR: no numeric X / Y / Z rows in {}".format(path))
            return None

        name = name or self._layer_name_for(path)
        mem = new_xyz_memory_layer(self._import_crs(), name)
        src_name = os.path.splitext(os.path.basename(path))[0]
        feats = []
        for x, y, z in rows:
            nf = QgsFeature(mem.fields())
            nf.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
            nf.setAttributes([x, y, z, src_name])
            feats.append(nf)
        mem.dataProvider().addFeatures(feats)
        mem.updateExtents()
        mem.setCustomProperty(PROP_SOURCE, path)

        proj = QgsProject.instance()
        if group is not None:
            proj.addMapLayer(mem, False)
            group.addLayer(mem)
        else:
            proj.addMapLayer(mem)
        self._log("'{}': {} points  (X = col {}, Y = col {}, Z = col {}{})"
                  .format(name, len(feats), xc + 1, yc + 1, zc + 1,
                          ", {} header/other line(s) skipped".format(skipped)
                          if skipped else ""))
        if show:
            self._show_new_point_layer(mem)
        else:
            self._style_point_layer(mem)
        if popup:
            self.show_max(mem, "Z")
        return mem

    def _style_point_layer(self, layer):
        if is_altitude_layer(layer):
            style_altitude_points(layer, "Z")
            self._log("'{}' symbology: altitude classes (Good / Reasonable "
                      "/ Bad).".format(layer.name()))
        else:
            n = style_points(layer, "Z")
            self._log("'{}' symbology: categorized on Z, {} colours "
                      "(inverted Magma).".format(layer.name(), n))

    def _show_new_point_layer(self, layer, only_check=False):
        self._style_point_layer(layer)
        self._select_point_layer(layer, "Z")
        self._refresh_merge_list(check_ids={layer.id()}, only=only_check)
        self.iface.setActiveLayer(layer)
        self.iface.mapCanvas().setExtent(layer.extent())
        self.iface.mapCanvas().refresh()

    # ----- buttons on selected layer -----
    def _current_pts(self):
        layer = self.cmb_pts.currentLayer()
        field = self.cmb_pts_field.currentField()
        if not is_point_layer(layer):
            self._error("Select a point layer.")
            return None, None
        if not field:
            field = guess_z_field(layer)
            if field:
                self.cmb_pts_field.setField(field)
        if not field:
            self._error("Select the Z / coil strength field.")
            return None, None
        return layer, field

    def _on_make_editable_clicked(self):
        layer, field = self._current_pts()
        if layer is None:
            return
        mem = self.make_editable(layer, field, remove_src=False)
        if mem is not None and mem is not layer:
            self._show_new_point_layer(mem)

    def _on_show_max_clicked(self):
        layer, field = self._current_pts()
        if layer is not None:
            self.show_max(layer, field)

    def _on_style_altitude_clicked(self):
        layer, field = self._current_pts()
        if layer is not None:
            style_altitude_points(layer, field)
            self._log("Altitude classes applied to '{}' ({}).".format(
                layer.name(), field))

    def _on_style_points_clicked(self):
        layer, field = self._current_pts()
        if layer is not None:
            layer.removeCustomProperty(PROP_KIND)
            n = style_points(layer, field)
            self._log("Categorized inverse Magma on '{}' ({}): {} colours."
                      .format(layer.name(), field, n))

    # ----- editable (memory) layer -----
    def make_editable(self, layer, z_field, remove_src=True):
        if is_xyz_memory_layer(layer):
            self._log("'{}' is already editable.".format(layer.name()))
            return layer

        src_path = layer.customProperty(PROP_SOURCE) or layer_file_path(layer)
        if src_path and os.path.isfile(src_path):
            name = self._layer_name_for(src_path)
        else:
            src_path, name = "", layer.name()

        mem = new_xyz_memory_layer(layer.crs(), name)
        n = 0
        if layer.providerType() == "delimitedtext" and src_path:
            names = [f.name() for f in layer.fields()]
            xn, yn = delimited_xy_names(layer)
            xc = names.index(xn) if xn in names else 0
            yc = names.index(yn) if yn in names else 1
            zc = names.index(z_field) if z_field in names else None
            rows, zc, skipped = read_xyz_file(src_path, xc, yc, zc)
            feats = []
            for x, y, z in rows:
                nf = QgsFeature(mem.fields())
                nf.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
                nf.setAttributes([x, y, z, name])
                feats.append(nf)
            mem.dataProvider().addFeatures(feats)
            mem.updateExtents()
            n = len(feats)
            z_field = "column {}".format(zc + 1 if zc is not None else "?")
            if skipped:
                self._log("  {} non-numeric line(s) skipped (header).".format(
                    skipped))
        else:
            z_field = z_field or guess_z_field(layer)
            if z_field:
                n = copy_points_xyz(layer, mem, z_field, name)
        if n == 0:
            self._error("No valid points with a numeric '{}' in '{}'.".format(
                z_field, layer.name()))
            return None
        if src_path:
            mem.setCustomProperty(PROP_SOURCE, src_path)

        QgsProject.instance().addMapLayer(mem)
        if remove_src:
            QgsProject.instance().removeMapLayer(layer.id())
        self._log("'{}': {} points, editable (Z = '{}'). Toggle editing with "
                  "the pencil; use Save .xyz to keep the edits.".format(
                      name, n, z_field))
        return mem

    # ----- merge -----
    def _refresh_merge_list(self, check_ids=(), only=False):
        checked = set(check_ids)
        for i in range(0 if only else self.lst_merge.count()):
            it = self.lst_merge.item(i)
            if it.checkState() == Qt.Checked:
                checked.add(it.data(Qt.UserRole))
        self.lst_merge.clear()
        root = QgsProject.instance().layerTreeRoot()
        for node in root.findLayers():
            lyr = node.layer()
            if not is_point_layer(lyr):
                continue
            it = QListWidgetItem("{}  ({} pts)".format(
                lyr.name(), lyr.featureCount()))
            it.setData(Qt.UserRole, lyr.id())
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if lyr.id() in checked
                             else Qt.Unchecked)
            self.lst_merge.addItem(it)

    def merge_checked(self):
        proj = QgsProject.instance()
        layers = []
        for i in range(self.lst_merge.count()):
            it = self.lst_merge.item(i)
            if it.checkState() == Qt.Checked:
                lyr = proj.mapLayer(it.data(Qt.UserRole))
                if is_point_layer(lyr):
                    layers.append(lyr)
        if len(layers) < 2:
            self._error("Tick at least two layers in the list to merge "
                        "({} ticked).".format(len(layers)))
            return None

        name = self.ed_merge_name.text().strip() or "merged"
        if os.path.splitext(name)[1].lower() in (".xyz", ".txt", ".csv"):
            name = os.path.splitext(name)[0]
        crs = layers[0].crs()
        mem = new_xyz_memory_layer(crs, name)
        total = 0
        for lyr in layers:
            z = "Z" if is_xyz_memory_layer(lyr) else guess_z_field(lyr)
            if not z:
                self._log("Skipped '{}' (no numeric Z).".format(lyr.name()))
                continue
            tr = None
            if lyr.crs() != crs:
                tr = QgsCoordinateTransform(lyr.crs(), crs, proj)
            src = lyr.customProperty(PROP_SOURCE) or ""
            src_name = os.path.splitext(os.path.basename(src))[0] or lyr.name()
            n = copy_points_xyz(lyr, mem, z, src_name, tr)
            total += n
            self._log("  + {} ({} pts)".format(lyr.name(), n))

        if total == 0:
            self._error("Nothing to merge.")
            return None
        mem.setCustomProperty(PROP_HINT_DIR, self._hint_dir(layers[0]))
        mem.setCustomProperty(PROP_MERGED, True)
        if all(is_altitude_layer(lyr) for lyr in layers):
            mem.setCustomProperty(PROP_KIND, "altitude")
        proj.addMapLayer(mem)
        self._log("Merged {} layers -> '{}' ({} points), temporary layer - "
                  "use Save .xyz... to keep it.".format(
                      len(layers), name, total))
        self._show_new_point_layer(mem, only_check=True)
        if self.chk_popup.isChecked():
            self.show_max(mem, "Z")
        return mem

    # ----- save .xyz -----
    def save_xyz(self):
        layer, field = self._current_pts()
        if layer is None:
            return None
        saved = layer.customProperty(PROP_XYZ)
        if saved:
            suggested = os.path.basename(saved)
        elif layer.customProperty(PROP_MERGED):
            suggested = layer.name() + ".xyz"
        else:
            suggested = layer.name() + "_edited.xyz"
        path = self._ask_save_path(
            "Save .xyz", suggested,
            "XYZ (*.xyz);;Text (*.txt);;CSV (*.csv)", layer)
        if not path:
            return None
        if not os.path.splitext(path)[1]:
            path += ".xyz"

        src = layer.customProperty(PROP_SOURCE)
        if src and os.path.normcase(os.path.abspath(src)) == \
                os.path.normcase(os.path.abspath(path)):
            if QMessageBox.question(
                    self, "UXO Automation",
                    "This overwrites the ORIGINAL file:\n{}\nContinue?".format(
                        path)) != QMessageBox.Yes:
                return None

        n = self._write_xyz(layer, field, path)
        if n is None:
            return None
        layer.setCustomProperty(PROP_XYZ, path)
        self._log("Saved {} points -> {}{}".format(
            n, path, "  (includes unsaved edits)" if layer.isModified() else ""))
        self._remember_save_dir(path)
        self._save_settings()
        return path

    # ----- save dialogs (only on request) -----
    def _hint_dir(self, layer):
        """Folder linked to a layer: its saved .xyz, its source file, or the
        folder inherited from the layer it was made from."""
        if layer is None:
            return ""
        for prop in (PROP_XYZ, PROP_SOURCE):
            p = layer.customProperty(prop)
            if p and os.path.isdir(os.path.dirname(p)):
                return os.path.dirname(p)
        d = layer.customProperty(PROP_HINT_DIR)
        if d and os.path.isdir(d):
            return d
        p = layer_file_path(layer)
        tmp = os.path.normcase(tempfile.gettempdir())
        if p and os.path.isdir(os.path.dirname(p)) and \
                not os.path.normcase(p).startswith(tmp):
            return os.path.dirname(p)
        return ""

    def _ask_save_path(self, title, suggested_name, filt, layer=None):
        """Save dialog starting in the last folder you saved to."""
        start = self.settings.value(SETTINGS_KEY + "last_save_dir", "",
                                    type=str)
        if not (start and os.path.isdir(start)):
            start = self._hint_dir(layer) or os.path.expanduser("~")
        path, _ = QFileDialog.getSaveFileName(
            self, title, os.path.join(start, suggested_name), filt)
        return path.strip()

    def _remember_save_dir(self, path):
        self.settings.setValue(SETTINGS_KEY + "last_save_dir",
                               os.path.dirname(path))

    def _write_xyz(self, layer, field, path):
        """Write X Y Z with the separator / decimals / header chosen in the
        Save section. Returns the number of points, or None on error."""
        sep = XYZ_SEPARATORS[self.cmb_xyz_sep.currentIndex()][1]
        dec = self.sp_xyz_dec.value()
        z_idx = layer.fields().indexOf(field)
        req = QgsFeatureRequest().setSubsetOfAttributes([z_idx])

        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        n = 0
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                if self.chk_xyz_header.isChecked():
                    lines = [ln for ln in
                             self.ed_xyz_header.toPlainText().splitlines()
                             if ln.strip()] or ["X,Y,Z"]
                    for ln in lines:
                        fh.write(sep.join(s.strip() for s in ln.split(","))
                                 + "\n")
                for feat in layer.getFeatures(req):
                    g = feat.geometry()
                    if g is None or g.isEmpty():
                        continue
                    z = to_float(feat[z_idx])
                    if z is None:
                        continue
                    pt = g.asPoint() if not g.isMultipart() else \
                        g.centroid().asPoint()
                    fh.write("{1:.{0}f}{4}{2:.{0}f}{4}{3:.{0}f}\n".format(
                        dec, pt.x(), pt.y(), z, sep))
                    n += 1
        except OSError as e:
            self._error("Could not write file: {}".format(e))
            return None
        return n

    # ----- maximum Z pop-up -----
    def show_max(self, layer, field):
        idx = layer.fields().indexOf(field)
        if idx < 0:
            self._error("Field '{}' not found.".format(field))
            return
        req = QgsFeatureRequest().setSubsetOfAttributes([idx])
        best = None
        for feat in layer.getFeatures(req):
            val = to_float(feat[idx])
            if val is None:
                continue
            if best is None or val > best[0]:
                best = (val, feat.id(), feat.geometry())
        if best is None:
            self._error("No valid values in '{}'.".format(field))
            return

        val, fid, geom = best
        pt = geom.asPoint() if not geom.isMultipart() else \
            geom.centroid().asPoint()
        dec = 6 if layer.crs().isGeographic() else 2

        layer.selectByIds([fid])
        try:
            self.iface.mapCanvas().flashFeatureIds(layer, [fid])
        except Exception as exc:
            log_skipped("Flashing the maximum point on the map", exc)
        self._log("Max Z '{}': {:.{d}f}  {:.{d}f}  {:.2f}".format(
            layer.name(), pt.x(), pt.y(), val, d=dec))
        MaxZDialog(pt.x(), pt.y(), val, dec, layer.name(), self).exec_()

    # =====================================================================
    # TAB 2 - INTERPOLATE & SMOOTH
    # =====================================================================
    def _build_interp_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)

        # ---------- interpolation ----------
        grp = QGroupBox("Interpolation (QGIS Processing)")
        f = QFormLayout(grp)
        self.cmb_int_layer = QgsMapLayerComboBox()
        self.cmb_int_layer.setFilters(QgsMapLayerProxyModel.PointLayer)
        self.cmb_int_field = QgsFieldComboBox()
        self.cmb_int_field.setFilters(QgsFieldProxyModel.Numeric)
        self.cmb_int_layer.layerChanged.connect(self._on_int_layer_changed)
        f.addRow("Point layer:", self.cmb_int_layer)
        f.addRow("Z / coil strength:", self.cmb_int_field)

        self.cmb_method = QComboBox()
        for label, _, _ in INTERP_METHODS:
            self.cmb_method.addItem(label)
        self.cmb_method.currentIndexChanged.connect(
            lambda i: self.sp_power.setEnabled(i == 0))
        f.addRow("Method:", self.cmb_method)

        self.sp_power = QDoubleSpinBox()
        self.sp_power.setRange(0.1, 20.0)
        self.sp_power.setSingleStep(0.5)
        f.addRow("IDW power:", self.sp_power)

        self.sp_pixel = QDoubleSpinBox()
        self.sp_pixel.setDecimals(3)
        self.sp_pixel.setRange(0.001, 1000.0)
        self.sp_pixel.setSingleStep(0.05)
        self.sp_pixel.setSuffix(" m")
        f.addRow("Pixel size:", self.sp_pixel)

        self.sp_buffer = QDoubleSpinBox()
        self.sp_buffer.setRange(0.0, 1000.0)
        self.sp_buffer.setSuffix(" m")
        f.addRow("Extent buffer:", self.sp_buffer)

        self._on_int_layer_changed(self.cmb_int_layer.currentLayer())

        row = QHBoxLayout()
        b_tool = QPushButton("Open QGIS Interpolation tool...")
        b_tool.clicked.connect(lambda: self.run_interpolation(use_dialog=True))
        b_run = QPushButton("Run now")
        b_run.clicked.connect(lambda: self.run_interpolation(use_dialog=False))
        row.addWidget(b_tool)
        row.addWidget(b_run)
        f.addRow(row)
        v.addWidget(grp)

        # ---------- smoothing ----------
        grp2 = QGroupBox("Smoothing")
        f2 = QFormLayout(grp2)
        self.cmb_smooth_in = QgsMapLayerComboBox()
        self.cmb_smooth_in.setFilters(QgsMapLayerProxyModel.RasterLayer)
        f2.addRow("Raster to smooth:", self.cmb_smooth_in)

        self.cmb_smooth = QComboBox()
        self.cmb_smooth.currentIndexChanged.connect(self._on_smooth_method)
        f2.addRow("Tool:", self.cmb_smooth)

        self.sp_radius = QSpinBox()
        self.sp_radius.setRange(1, 25)
        self.sp_radius.setSuffix(" cells")
        f2.addRow("Window radius:", self.sp_radius)

        self.sp_sigma = QDoubleSpinBox()
        self.sp_sigma.setRange(0.1, 25.0)
        self.sp_sigma.setSingleStep(0.25)
        self.sp_sigma.setSuffix(" cells")
        f2.addRow("Gaussian sigma:", self.sp_sigma)

        row2 = QHBoxLayout()
        self.btn_smooth_tool = QPushButton("Open QGIS Smoothing tool...")
        self.btn_smooth_tool.clicked.connect(
            lambda: self.run_smoothing(use_dialog=True))
        b_srun = QPushButton("Run now")
        b_srun.clicked.connect(lambda: self.run_smoothing(use_dialog=False))
        row2.addWidget(self.btn_smooth_tool)
        row2.addWidget(b_srun)
        f2.addRow(row2)
        v.addWidget(grp2)

        # ---------- save ----------
        grp3 = QGroupBox("Save results")
        f3 = QFormLayout(grp3)
        self.chk_autosave = QCheckBox(
            "Save interpolation / smoothing results as GeoTIFF automatically")
        self.chk_autosave.setToolTip(
            "Saved into the PC folder of the layer's group (Folder Sync), "
            "otherwise next to its source file. Unticked = temporary layers.")
        f3.addRow(self.chk_autosave)
        self.cmb_save_raster = QgsMapLayerComboBox()
        self.cmb_save_raster.setFilters(QgsMapLayerProxyModel.RasterLayer)
        f3.addRow("Raster:", self.cmb_save_raster)
        b_save_r = QPushButton("Save raster as GeoTIFF...")
        b_save_r.clicked.connect(self.save_raster)
        f3.addRow(b_save_r)
        v.addWidget(grp3)

        note = QLabel("Results are saved into the folder of the group the "
                      "layer is in (Folder Sync), otherwise next to its source "
                      "file, and added to the same group. Without automatic "
                      "saving they are temporary until you save them here.")
        note.setWordWrap(True)
        v.addWidget(note)
        v.addStretch()
        return w

    def _on_int_layer_changed(self, layer):
        self.cmb_int_field.setLayer(layer)
        if is_point_layer(layer):
            z = guess_z_field(layer)
            if z:
                self.cmb_int_field.setField(z)

    def _grass_neighbors_id(self):
        reg = QgsApplication.processingRegistry()
        for alg_id in GRASS_NEIGHBORS_IDS:
            if reg.algorithmById(alg_id) is not None:
                return alg_id
        return None

    def _refresh_smooth_methods(self):
        current = self.cmb_smooth.currentData()
        self.cmb_smooth.blockSignals(True)
        self.cmb_smooth.clear()
        grass = self._grass_neighbors_id()
        if grass:
            self.cmb_smooth.addItem(
                "GRASS r.neighbors - moving average (QGIS tool)", grass)
        self.cmb_smooth.addItem(
            "Gaussian filter - built-in (GDAL/numpy)", BUILTIN_SMOOTH)
        i = self.cmb_smooth.findData(current)
        self.cmb_smooth.setCurrentIndex(i if i >= 0 else 0)
        self.cmb_smooth.blockSignals(False)
        self._on_smooth_method()

    def _on_smooth_method(self, *_):
        builtin = self.cmb_smooth.currentData() == BUILTIN_SMOOTH
        self.btn_smooth_tool.setEnabled(not builtin)
        self.sp_sigma.setEnabled(builtin)

    # ----- run processing (dialog or direct) and load the result -----
    def _run_alg(self, alg_id, params, out_key, use_dialog, name,
                 altitude=None, group=None):
        out_req = params.get(out_key)
        if out_req and out_req != "TEMPORARY_OUTPUT":
            remove_layers_with_file(out_req)
            os.makedirs(os.path.dirname(out_req) or ".", exist_ok=True)

        if use_dialog:
            self._log("Opening QGIS tool {} ...".format(alg_id))
            result = processing.execAlgorithmDialog(alg_id, params)
            if not result:
                self._log("Tool closed without result.")
                return None
        else:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                result = processing.run(alg_id, params,
                                        feedback=QgsProcessingFeedback())
            except Exception as e:
                QApplication.restoreOverrideCursor()
                self._error("{} failed: {}".format(alg_id, e))
                return None
            QApplication.restoreOverrideCursor()

        out = result.get(out_key) or out_req
        if isinstance(out, QgsRasterLayer):
            out = out.source()
        if not out:
            self._error("No output returned by {}.".format(alg_id))
            return None
        return self._load_raster(out, name, altitude, group)

    def _load_raster(self, path, name, altitude=None, group=None):
        """Use the layer if Processing already loaded it, else add it."""
        target = os.path.normcase(os.path.abspath(path))
        layer = None
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsRasterLayer) and os.path.normcase(
                    os.path.abspath(layer_file_path(lyr))) == target:
                layer = lyr
                break
        if layer is None:
            layer = QgsRasterLayer(path, name)
            if not layer.isValid():
                self._error("Could not open result: {}".format(path))
                return None
            if group is not None:          # same group as the source layer
                QgsProject.instance().addMapLayer(layer, False)
                group.insertLayer(0, layer)
            else:
                QgsProject.instance().addMapLayer(layer)
        else:
            layer.setName(name)
        if altitude is None:
            altitude = bool(ALT_NAME_RE.search(name.lower()))
        try:
            if altitude:
                vmin, vmax = style_altitude_raster(layer)
                kind = "altitude classes"
            else:
                layer.removeCustomProperty(PROP_KIND)
                vmin, vmax = style_raster(layer)
                kind = "inverted Magma"
            tmp = os.path.normcase(tempfile.gettempdir())
            where = "temporary" if os.path.normcase(
                os.path.abspath(path)).startswith(tmp) else "saved: " + path
            self._log("'{}' added ({:.2f} to {:.2f}, {}) - {}".format(
                name, vmin, vmax, kind, where))
        except Exception as e:
            self._log("Styling skipped ({}).".format(e))
        return layer

    # ----- where results go -----
    def _synced_path(self, node):
        """(group names below the synced top group, folder of the nearest
        synced group) for a layer-tree node, or (None, "")."""
        chain, g = [], node.parent() if node is not None else None
        while isinstance(g, QgsLayerTreeGroup) and g.parent() is not None:
            chain.append(g)
            g = g.parent()
        synced = [c for c in chain if c.customProperty(PROP_GROUP_FOLDER)]
        if not synced:
            return None, ""
        top = synced[-1]
        names = [c.name() for c in reversed(chain[:chain.index(top)])]
        return names, synced[0].customProperty(PROP_GROUP_FOLDER) or ""

    def _layer_group(self, layer):
        node = QgsProject.instance().layerTreeRoot().findLayer(layer.id()) \
            if layer is not None else None
        return node.parent() if node is not None else None

    def _output_folder(self, layer):
        node = QgsProject.instance().layerTreeRoot().findLayer(layer.id())
        _, folder = self._synced_path(node)
        if folder and os.path.isdir(folder):
            return folder
        hint = self._hint_dir(layer)
        if hint:
            return hint
        last = self.settings.value(SETTINGS_KEY + "last_save_dir", "", type=str)
        return last if last and os.path.isdir(last) else ""

    def _result_path(self, source_layer, name):
        """GeoTIFF path for a result, or TEMPORARY_OUTPUT."""
        if not self.chk_autosave.isChecked():
            return "TEMPORARY_OUTPUT"
        folder = self._output_folder(source_layer)
        if not folder:
            self._log("No folder found for '{}' - result kept temporary."
                      .format(source_layer.name()))
            return "TEMPORARY_OUTPUT"
        return os.path.join(folder, safe_filename(name) + ".tif")

    def run_interpolation(self, use_dialog=False):
        layer = self.cmb_int_layer.currentLayer()
        if not is_point_layer(layer):
            self._error("Select a point layer.")
            return None
        field = self.cmb_int_field.currentField()
        z_idx = layer.fields().indexOf(field) if field else -1
        if z_idx < 0:
            self._error("Select the Z / coil strength field.")
            return None

        pixel = self.sp_pixel.value()
        ext = layer.extent().buffered(self.sp_buffer.value())
        if ext.width() <= 0 or ext.height() <= 0:
            self._error("Layer extent is empty.")
            return None
        cells = (ext.width() / pixel) * (ext.height() / pixel)
        if not use_dialog and cells > MAX_CELLS:
            if QMessageBox.question(
                    self, "UXO Automation",
                    "~{:,.0f} pixels - this may be slow. Continue?".format(
                        cells)) != QMessageBox.Yes:
                return None

        label, alg_id, tin_method = INTERP_METHODS[
            self.cmb_method.currentIndex()]
        params = {
            # layer::~::0 (attribute)::~::field index::~::0 (points)
            "INTERPOLATION_DATA": "{}::~::0::~::{}::~::0".format(
                layer.id(), z_idx),
            "EXTENT": "{},{},{},{} [{}]".format(
                ext.xMinimum(), ext.xMaximum(), ext.yMinimum(),
                ext.yMaximum(), layer.crs().authid()),
            "PIXEL_SIZE": pixel,
        }
        if tin_method is None:
            params["DISTANCE_COEFFICIENT"] = self.sp_power.value()
        else:
            params["METHOD"] = tin_method

        self._log("{} on '{}' / '{}' (pixel {} m)".format(
            label, layer.name(), field, pixel))
        name = "{}_{}".format(layer.name(),
                              "IDW" if tin_method is None else "TIN")
        params["OUTPUT"] = self._result_path(layer, name)
        result = self._run_alg(alg_id, params, "OUTPUT", use_dialog, name,
                               altitude=is_altitude_layer(layer),
                               group=self._layer_group(layer))
        if result is not None:
            result.setCustomProperty(PROP_HINT_DIR, self._hint_dir(layer))
            self.cmb_smooth_in.setLayer(result)
            self.cmb_save_raster.setLayer(result)
            self._save_settings()
        return result

    def run_smoothing(self, use_dialog=False):
        layer = self.cmb_smooth_in.currentLayer()
        if not isinstance(layer, QgsRasterLayer):
            self._error("Select the raster to smooth (run the interpolation "
                        "first).")
            return None
        method = self.cmb_smooth.currentData()
        radius = self.sp_radius.value()
        name = layer.name() + "_smooth"

        out = self._result_path(layer, name)
        group = self._layer_group(layer)
        if method == BUILTIN_SMOOTH:
            if out == "TEMPORARY_OUTPUT":
                out = QgsProcessingUtils.generateTempFilename(
                    "{}.tif".format(safe_filename(name)))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            remove_layers_with_file(out)
            src = layer_file_path(layer)
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                gaussian_smooth_file(src, out, self.sp_sigma.value(), radius)
            except Exception as e:
                QApplication.restoreOverrideCursor()
                self._error("Smoothing failed: {}".format(e))
                return None
            QApplication.restoreOverrideCursor()
            self._log("Gaussian smoothing (sigma {} / radius {} cells)".format(
                self.sp_sigma.value(), radius))
            result = self._load_raster(out, name, is_altitude_layer(layer),
                                       group)
        else:
            params = {
                "input": layer.source(),
                "method": 0,                 # average
                "size": 2 * radius + 1,      # window size, must be odd
                "output": out,
                "GRASS_REGION_CELLSIZE_PARAMETER": 0,
            }
            self._log("GRASS r.neighbors average {0}x{0}".format(
                2 * radius + 1))
            result = self._run_alg(method, params, "output", use_dialog, name,
                                   altitude=is_altitude_layer(layer),
                                   group=group)

        if result is not None:
            result.setCustomProperty(PROP_HINT_DIR, self._hint_dir(layer))
            self.cmb_save_raster.setLayer(result)
            self._save_settings()
        return result

    def save_raster(self):
        """Copy a (temporary) raster to a GeoTIFF you choose and switch the
        layer to the saved file, keeping its style."""
        layer = self.cmb_save_raster.currentLayer()
        if not isinstance(layer, QgsRasterLayer):
            self._error("Select the raster to save.")
            return None
        src = layer_file_path(layer)
        if not src or not os.path.isfile(src):
            self._error("This raster has no file to copy ({}).".format(src))
            return None

        path = self._ask_save_path("Save raster as GeoTIFF",
                                   layer.name() + ".tif",
                                   "GeoTIFF (*.tif *.tiff)", layer)
        if not path:
            return None
        if not path.lower().endswith((".tif", ".tiff")):
            path += ".tif"
        if os.path.normcase(os.path.abspath(path)) == \
                os.path.normcase(os.path.abspath(src)):
            self._log("'{}' is already saved at {}".format(layer.name(), path))
            return path

        # free the target file if another layer uses it (Windows lock)
        target = os.path.normcase(os.path.abspath(path))
        for lyr in list(QgsProject.instance().mapLayers().values()):
            if lyr.id() != layer.id() and os.path.normcase(os.path.abspath(
                    layer_file_path(lyr) or "")) == target:
                QgsProject.instance().removeMapLayer(lyr.id())

        try:
            from osgeo import gdal
            ds = gdal.Translate(path, src, format="GTiff",
                                creationOptions=["COMPRESS=DEFLATE",
                                                 "TILED=YES"])
            if ds is None:
                raise IOError(gdal.GetLastErrorMsg() or "GDAL error")
            ds = None
        except Exception as e:
            self._error("Could not save raster: {}".format(e))
            return None

        altitude = is_altitude_layer(layer)
        name = layer.name()
        layer.setDataSource(path, name, "gdal")
        try:
            if altitude:
                style_altitude_raster(layer)
            else:
                style_raster(layer)
        except Exception as exc:
            log_skipped("Re-applying the raster style after saving", exc)
        self._remember_save_dir(path)
        self._log("Saved raster '{}' -> {}".format(name, path))
        return path

    # =====================================================================
    # TAB 3 - EXPORT & CHARTING
    # =====================================================================
    def _build_export_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)

        grp = QGroupBox("Export map view")
        f = QFormLayout(grp)

        self.cmb_format = QComboBox()
        for label, _, _ in EXPORT_FORMATS:
            self.cmb_format.addItem(label)
        self.cmb_format.currentIndexChanged.connect(self._on_format_changed)
        f.addRow("Format:", self.cmb_format)

        ext_row = QHBoxLayout()
        self.cmb_extent = QComboBox()
        self.cmb_extent.addItems(["Current map view (visible layers)",
                                  "Selected layer only"])
        self.cmb_extent.setToolTip(
            "Selected layer only: draws just that layer, at its own extent, "
            "and names the file after it.")
        self.cmb_ext_layer = QgsMapLayerComboBox()
        self.cmb_ext_layer.setEnabled(False)
        self.cmb_extent.currentIndexChanged.connect(
            lambda i: self.cmb_ext_layer.setEnabled(i == 1))
        self.cmb_extent.currentIndexChanged.connect(self._update_export_size)
        self.cmb_extent.currentIndexChanged.connect(
            lambda *_: self._suggest_export_name())
        self.cmb_ext_layer.layerChanged.connect(self._update_export_size)
        self.cmb_ext_layer.layerChanged.connect(
            lambda *_: self._suggest_export_name())
        ext_row.addWidget(self.cmb_extent)
        ext_row.addWidget(self.cmb_ext_layer, 1)
        f.addRow("Extent:", ext_row)

        self.scale_widget = QgsScaleWidget()
        self.scale_widget.setMapCanvas(self.iface.mapCanvas())
        self.scale_widget.setShowCurrentScaleButton(True)
        self.scale_widget.setScale(self.iface.mapCanvas().scale())
        self.scale_widget.scaleChanged.connect(self._update_export_size)
        f.addRow("Scale:", self.scale_widget)

        self.sp_dpi = QSpinBox()
        self.sp_dpi.setRange(72, 1200)
        self.sp_dpi.setSingleStep(50)
        self.sp_dpi.setSuffix(" dpi")
        self.sp_dpi.valueChanged.connect(self._update_export_size)
        f.addRow("Resolution:", self.sp_dpi)

        self.lbl_size = QLabel("-")
        f.addRow("Output size:", self.lbl_size)

        self.chk_georef = QCheckBox(
            "Georeference output (world file .tfw / .pgw + .prj)")
        self.chk_georef.setChecked(True)
        self.chk_decor = QCheckBox("Draw active decorations (grid, north arrow...)")
        self.chk_decor.setChecked(True)
        self.chk_annot = QCheckBox("Draw annotations")
        self.chk_annot.setChecked(True)
        self.chk_raster_pdf = QCheckBox("PDF: rasterize map")
        self.chk_geopdf = QCheckBox("PDF: create GeoPDF")
        for c in (self.chk_georef, self.chk_decor, self.chk_annot,
                  self.chk_raster_pdf, self.chk_geopdf):
            f.addRow("", c)

        self.exp_out = QgsFileWidget()
        self.exp_out.setStorageMode(QgsFileWidget.SaveFile)
        f.addRow("Output file:", self.exp_out)

        b_exp = QPushButton("Export")
        b_exp.setMinimumHeight(30)
        b_exp.clicked.connect(self.export_map)
        f.addRow(b_exp)
        v.addWidget(grp)

        grp_cb = QGroupBox("Colour bar (.tif + .tfw)")
        fcb = QFormLayout(grp_cb)
        self.cmb_cb_layer = QgsMapLayerComboBox()
        self.cmb_cb_layer.setFilters(QgsMapLayerProxyModel.RasterLayer |
                                     QgsMapLayerProxyModel.PointLayer)
        self.cmb_cb_layer.layerChanged.connect(self._on_cb_layer_changed)
        fcb.addRow("Layer:", self.cmb_cb_layer)
        self.ed_cb_title = QLineEdit()
        fcb.addRow("Title:", self.ed_cb_title)
        row_cb = QHBoxLayout()
        self.cmb_cb_orient = QComboBox()
        self.cmb_cb_orient.addItems(["Vertical", "Horizontal"])
        self.sp_cb_dpi = QSpinBox()
        self.sp_cb_dpi.setRange(72, 1200)
        self.sp_cb_dpi.setSingleStep(50)
        self.sp_cb_dpi.setSuffix(" dpi")
        self.chk_cb_transparent = QCheckBox("Transparent background")
        row_cb.addWidget(self.cmb_cb_orient)
        row_cb.addWidget(self.sp_cb_dpi)
        row_cb.addWidget(self.chk_cb_transparent)
        row_cb.addStretch()
        fcb.addRow("Layout:", row_cb)
        self.chk_cb_add = QCheckBox(
            "Add to map beside the layer (vertical: right, horizontal: below)")
        self.chk_cb_add.setChecked(True)
        fcb.addRow("", self.chk_cb_add)
        b_cb = QPushButton("Export colour bar...")
        b_cb.setToolTip("Saves .tif + .tfw (+ .prj), georeferenced beside the "
                        "layer. Intensity: continuous inverted Magma with the "
                        "layer's min / max. Altitude: Good / Reasonable / Bad "
                        "classes. Labels with 2 decimals.")
        b_cb.clicked.connect(self.export_colorbar)
        fcb.addRow(b_cb)
        v.addWidget(grp_cb)
        self._on_cb_layer_changed(self.cmb_cb_layer.currentLayer())

        grp2 = QGroupBox("Charting")
        f2 = QFormLayout(grp2)
        self.cmb_page = QComboBox()
        for label, _, _ in PAGE_SIZES:
            self.cmb_page.addItem(label)
        f2.addRow("Page:", self.cmb_page)
        self.ed_title = QLineEdit("UXO Clearance & Removal - Magnetic anomaly map")
        f2.addRow("Title:", self.ed_title)
        row = QHBoxLayout()
        b_new = QPushButton("New chart layout from map")
        b_new.clicked.connect(self.create_chart_layout)
        b_mgr = QPushButton("Open Layout Manager")
        b_mgr.clicked.connect(self.iface.showLayoutManager)
        row.addWidget(b_new)
        row.addWidget(b_mgr)
        f2.addRow(row)
        v.addWidget(grp2)
        v.addStretch()

        self._on_format_changed(0)
        return w

    def _on_format_changed(self, idx):
        _, fmt, filt = EXPORT_FORMATS[self.cmb_format.currentIndex()]
        self.exp_out.setFilter(filt)
        is_pdf = fmt == "PDF"
        self.chk_raster_pdf.setEnabled(is_pdf)
        self.chk_geopdf.setEnabled(is_pdf)
        path = self.exp_out.filePath()
        if path:
            ext = ".pdf" if is_pdf else "." + fmt
            self.exp_out.setFilePath(os.path.splitext(path)[0] + ext)

    def _suggest_export_name(self):
        """In 'Selected layer only' mode the file is named after the layer."""
        layer = self.cmb_ext_layer.currentLayer()
        if self.cmb_extent.currentIndex() != 1 or layer is None:
            return
        _, fmt, _ = EXPORT_FORMATS[self.cmb_format.currentIndex()]
        ext = ".pdf" if fmt == "PDF" else "." + fmt
        cur = self.exp_out.filePath().strip()
        folder = os.path.dirname(cur) if cur else \
            (self.settings.value(SETTINGS_KEY + "last_save_dir", "", type=str)
             or self._hint_dir(layer))
        self.exp_out.setFilePath(os.path.join(
            folder or os.path.expanduser("~"),
            safe_filename(layer.name()) + ext))

    def _export_extent(self):
        canvas = self.iface.mapCanvas()
        crs = canvas.mapSettings().destinationCrs()
        if self.cmb_extent.currentIndex() == 0:
            return canvas.extent(), crs
        layer = self.cmb_ext_layer.currentLayer()
        if layer is None:
            return canvas.extent(), crs
        ext = layer.extent()
        if layer.crs() != crs:
            ext = QgsCoordinateTransform(
                layer.crs(), crs, QgsProject.instance()).transformBoundingBox(ext)
        return ext, crs

    def _export_size(self):
        ext, crs = self._export_extent()
        scale = self.scale_widget.scale()
        if ext.isEmpty() or scale <= 0:
            return None
        calc = QgsScaleCalculator(self.sp_dpi.value(), crs.mapUnits())
        scale_at_1px = calc.calculate(ext, 1.0)
        width = int(round(scale_at_1px / scale))
        height = int(round(width * ext.height() / ext.width()))
        return ext, width, height

    def _update_export_size(self, *_):
        res = self._export_size()
        if res is None:
            self.lbl_size.setText("-")
            return
        _, w, h = res
        self.lbl_size.setText("{} x {} px  ({:.1f} x {:.1f} cm)".format(
            w, h, w / self.sp_dpi.value() * 2.54, h / self.sp_dpi.value() * 2.54))

    def export_map(self):
        res = self._export_size()
        if res is None:
            self._error("Invalid extent or scale.")
            return
        ext, width, height = res
        if width < 1 or height < 1:
            self._error("Output size is too small - use a smaller scale "
                        "number or higher dpi.")
            return
        if max(width, height) > MAX_EXPORT_PX:
            self._error("Output would be {} x {} px (max {}). Use a larger "
                        "scale number or lower dpi.".format(
                            width, height, MAX_EXPORT_PX))
            return

        _, fmt, _ = EXPORT_FORMATS[self.cmb_format.currentIndex()]
        path = self.exp_out.filePath().strip()
        if not path:
            self._error("Choose the output file.")
            return
        ext_name = ".pdf" if fmt == "PDF" else "." + fmt
        if not path.lower().endswith(ext_name) and not (
                fmt == "tif" and path.lower().endswith(".tiff")):
            path += ext_name
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)

        canvas = self.iface.mapCanvas()
        ms = QgsMapSettings(canvas.mapSettings())
        only = self.cmb_ext_layer.currentLayer() \
            if self.cmb_extent.currentIndex() == 1 else None
        if only is not None:
            ms.setLayers([only])           # draw just the selected layer
        ms.setOutputDpi(self.sp_dpi.value())
        ms.setOutputSize(QSize(width, height))
        ms.setExtent(ext)
        vis = ms.visibleExtent()
        georef = (vis.xMinimum(), vis.yMaximum(), vis.width() / width,
                  vis.height() / height, ms.destinationCrs())

        is_pdf = fmt == "PDF"
        force_raster = is_pdf and self.chk_raster_pdf.isChecked()
        task = None
        if is_pdf and self.chk_geopdf.isChecked():
            try:
                task = QgsMapRendererTask(ms, path, fmt, force_raster, True)
            except TypeError:
                self._log("GeoPDF not supported by this QGIS - normal PDF.")
        if task is None:
            task = QgsMapRendererTask(ms, path, fmt, force_raster)

        task.setSaveWorldFile(self.chk_georef.isChecked())
        if hasattr(task, "setExportMetadata"):
            task.setExportMetadata(True)
        if self.chk_decor.isChecked():
            try:
                task.addDecorations(self.iface.activeDecorations())
            except Exception as exc:
                log_skipped("Adding map decorations to the export", exc)
        if self.chk_annot.isChecked():
            try:
                task.addAnnotations(
                    QgsProject.instance().annotationManager().annotations())
            except Exception as exc:
                log_skipped("Adding annotations to the export", exc)

        dpi = self.sp_dpi.value()
        world = georef if (self.chk_georef.isChecked() and not is_pdf) \
            else None
        task.taskCompleted.connect(
            lambda p=path, g=world: self._export_done(p, width, height, dpi, g))
        task.errorOccurred.connect(
            lambda *_, p=path: self._error("Export failed: {}".format(p)))
        self._tasks = [t for t in self._tasks if t is not None][-5:] + [task]
        QgsApplication.taskManager().addTask(task)
        self._log("Exporting {}{} x {} px @ {} dpi -> {}".format(
            "'{}' only, ".format(only.name()) if only is not None else "",
            width, height, dpi, path))

    # ----- colour bar -----
    def _on_cb_layer_changed(self, layer):
        if layer is None:
            return
        self.ed_cb_title.setText("Altitude above seabed (m)"
                                 if is_altitude_layer(layer)
                                 else "Coil intensity (\u00b5V)")

    def _layer_value_range(self, layer):
        if isinstance(layer, QgsRasterLayer):
            r = layer.renderer()
            if isinstance(r, QgsSingleBandPseudoColorRenderer) and \
                    r.classificationMax() > r.classificationMin():
                return r.classificationMin(), r.classificationMax()
            st = layer.dataProvider().bandStatistics(
                1, QgsRasterBandStats.Min | QgsRasterBandStats.Max)
            return st.minimumValue, st.maximumValue
        field = "Z" if layer.fields().indexOf("Z") >= 0 else \
            guess_z_field(layer)
        idx = layer.fields().indexOf(field) if field else -1
        vals = [to_float(v) for v in layer.uniqueValues(idx)] if idx >= 0 \
            else []
        vals = [v for v in vals if v is not None]
        return (min(vals), max(vals)) if vals else (None, None)

    def export_colorbar(self):
        layer = self.cmb_cb_layer.currentLayer()
        if layer is None:
            self._error("Select the layer of the colour bar.")
            return None
        path = self._ask_save_path(
            "Save colour bar", safe_filename(layer.name()) + "_colorbar.tif",
            "TIFF (*.tif *.tiff)", layer)
        if not path:
            return None
        if not path.lower().endswith((".tif", ".tiff")):
            path += ".tif"
        kwargs = dict(title=self.ed_cb_title.text().strip(),
                      dpi=self.sp_cb_dpi.value(),
                      vertical=self.cmb_cb_orient.currentIndex() == 0,
                      transparent=self.chk_cb_transparent.isChecked())
        if is_altitude_layer(layer):
            lo_all, hi_all = ALT_CLASSES[0][0], ALT_CLASSES[-1][1]
            classes = [(_alt_label(lo, hi, txt), QColor(col))
                       for lo, hi, col, txt in ALT_CLASSES]
            classes += [("Out of range  < {:.2f} m".format(lo_all),
                         QColor(ALT_OUT_COLOUR)),
                        ("Out of range  > {:.2f} m".format(hi_all),
                         QColor(ALT_OUT_COLOUR))]
            kwargs["classes"] = classes
        else:
            vmin, vmax = self._layer_value_range(layer)
            if vmin is None:
                self._error("No values found in '{}'.".format(layer.name()))
                return None
            ramp = inverted_magma()
            kwargs["continuous"] = (vmin, vmax, ramp.color)
        try:
            w, h = render_colorbar(path, **kwargs)
        except Exception as e:
            self._error("Could not save colour bar: {}".format(e))
            return None

        # georeference: beside the layer, as tall (vertical) or as wide
        # (horizontal) as the layer extent
        ext = layer.extent()
        if ext.width() > 0 and ext.height() > 0:
            gap = 0.05 * max(ext.width(), ext.height())
            if kwargs["vertical"]:
                px = ext.height() / float(h)
                x0, y0 = ext.xMaximum() + gap, ext.yMaximum()
            else:
                px = ext.width() / float(w)
                x0, y0 = ext.xMinimum(), ext.yMinimum() - gap
            try:
                wf = write_world_file(path, x0, y0, px, px, layer.crs())
            except OSError as e:
                self._error("Colour bar saved, world file failed: {}".format(e))
                return path
        else:
            wf = None
            self._log("Layer has no extent - colour bar saved without .tfw.")

        self._remember_save_dir(path)
        self._save_settings()
        self._log("Colour bar saved ({} x {} px, {} dpi): {}{}".format(
            w, h, kwargs["dpi"], path, "  +  " + os.path.basename(wf)
            if wf else ""))

        if wf and self.chk_cb_add.isChecked():
            name = os.path.splitext(os.path.basename(path))[0]
            remove_layers_with_file(path)
            rl = QgsRasterLayer(path, name)
            if rl.isValid():
                rl.setCrs(layer.crs())
                grp = self._layer_group(layer)
                if grp is not None:
                    QgsProject.instance().addMapLayer(rl, False)
                    grp.insertLayer(0, rl)
                else:
                    QgsProject.instance().addMapLayer(rl)
                self._log("Colour bar added to the map: '{}'".format(name))
        return path

    def _export_done(self, path, w, h, dpi, world=None):
        if world is not None:
            try:
                wf = write_world_file(path, *world)
                self._log("World file: {}".format(wf))
            except OSError as e:
                self._log("World file not written: {}".format(e))
        self._log("Export finished: {}".format(path))
        self.iface.messageBar().pushSuccess(
            "UXO Automation",
            "Map exported ({} x {} px, {} dpi): {}".format(w, h, dpi, path))

    # ----- chart layout -----
    def create_chart_layout(self):
        project = QgsProject.instance()
        manager = project.layoutManager()
        base = "UXO Chart"
        name, n = base, 1
        while manager.layoutByName(name) is not None:
            n += 1
            name = "{} {}".format(base, n)

        layout = QgsPrintLayout(project)
        layout.initializeDefaults()
        layout.setName(name)

        _, page_name, orient = PAGE_SIZES[self.cmb_page.currentIndex()]
        page = layout.pageCollection().page(0)
        page.setPageSize(page_name, orient)
        pw = page.pageSize().width()
        ph = page.pageSize().height()

        m = 10.0
        title_h = 14.0
        side_w = 70.0 if pw > ph else 0.0
        map_w = pw - 2 * m - (side_w + m if side_w else 0)
        map_h = ph - 2 * m - title_h - (0 if side_w else 60.0)

        # title
        title = QgsLayoutItemLabel(layout)
        title.setText(self.ed_title.text())
        font = QFont()
        font.setPointSize(16)
        font.setBold(True)
        try:
            from qgis.core import QgsTextFormat
            fmt = QgsTextFormat()
            fmt.setFont(font)
            fmt.setSize(16)
            title.setTextFormat(fmt)
        except Exception:
            title.setFont(font)
        layout.addLayoutItem(title)
        title.attemptMove(QgsLayoutPoint(m, m))
        title.attemptResize(QgsLayoutSize(pw - 2 * m, title_h))

        # map
        canvas = self.iface.mapCanvas()
        mp = QgsLayoutItemMap(layout)
        mp.setRect(0, 0, 10, 10)
        layout.addLayoutItem(mp)
        mp.attemptMove(QgsLayoutPoint(m, m + title_h))
        mp.attemptResize(QgsLayoutSize(map_w, map_h))
        mp.setCrs(canvas.mapSettings().destinationCrs())
        mp.zoomToExtent(canvas.extent())
        mp.setFrameEnabled(True)
        self._add_map_grid(mp)

        # side panel (landscape) or bottom panel (portrait)
        if side_w:
            sx, sy = pw - m - side_w, m + title_h
        else:
            sx, sy = m, m + title_h + map_h + 5

        north = QgsLayoutItemPicture(layout)
        north.setPicturePath(
            ":/images/north_arrows/layout_default_north_arrow.svg")
        layout.addLayoutItem(north)
        north.attemptMove(QgsLayoutPoint(sx, sy))
        north.attemptResize(QgsLayoutSize(18, 18))
        try:
            north.setLinkedMap(mp)
        except Exception as exc:
            log_skipped("Linking the north arrow to the map", exc)

        scalebar = QgsLayoutItemScaleBar(layout)
        scalebar.setStyle("Single Box")
        scalebar.setLinkedMap(mp)
        scalebar.applyDefaultSize()
        layout.addLayoutItem(scalebar)
        scalebar.attemptMove(QgsLayoutPoint(sx + (0 if side_w else 25), sy + (24 if side_w else 0)))

        legend = QgsLayoutItemLegend(layout)
        legend.setTitle("Legend")
        legend.setLinkedMap(mp)
        layout.addLayoutItem(legend)
        legend.attemptMove(QgsLayoutPoint(sx + (0 if side_w else 110), sy + (45 if side_w else 0)))

        manager.addLayout(layout)
        self.iface.openLayoutDesigner(layout)
        self._log("Layout '{}' created ({}).".format(
            name, self.cmb_page.currentText()))

    # =====================================================================
    # TAB 4 - FOLDER SYNC
    # =====================================================================
    def _build_structure_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)

        # ---------- preview (top) ----------
        grp_p = QGroupBox("Structure preview")
        vp = QVBoxLayout(grp_p)
        self.tree_struct = QTreeWidget()
        self.tree_struct.setHeaderLabels(["Folder", "In QGIS"])
        vp.addWidget(self.tree_struct)
        self.lbl_struct = QLabel("Choose a folder below.")
        vp.addWidget(self.lbl_struct)
        v.addWidget(grp_p, 1)

        # ---------- project folder (bottom) ----------
        grp = QGroupBox("Project folder")
        f = QFormLayout(grp)
        info = QLabel(
            "Mirrors the folders on your PC as <b>layer groups</b> in the "
            "QGIS Layers panel, to keep the GIS project organised like your "
            "local folders. Only groups are created - no files are loaded, "
            "renamed or changed.")
        info.setWordWrap(True)
        f.addRow(info)
        self.root_dir = QgsFileWidget()
        self.root_dir.setStorageMode(QgsFileWidget.GetDirectory)
        self.root_dir.fileChanged.connect(lambda *_: self.preview_structure())
        f.addRow("Folder:", self.root_dir)
        self.chk_rename_groups = QCheckBox(
            "Rename .xyz layers placed in these groups  (Target_A1 / As-Found "
            "+ TSS_Altitude  ->  TA1_AF_TSS_ALT)")
        f.addRow("", self.chk_rename_groups)
        row = QHBoxLayout()
        b_prev = QPushButton("Refresh preview")
        b_prev.clicked.connect(self.preview_structure)
        b_sync = QPushButton("Sync groups to QGIS")
        b_sync.setMinimumHeight(30)
        b_sync.setToolTip("Creates any missing groups. Existing groups and "
                          "the layers in them are left as they are.")
        b_sync.clicked.connect(self.sync_structure)
        row.addWidget(b_prev)
        row.addStretch()
        row.addWidget(b_sync)
        f.addRow(row)
        v.addWidget(grp)
        return w

    # ----- folder sync helpers -----
    def _structure_root(self):
        p = self.root_dir.filePath().strip() if hasattr(self, "root_dir") \
            else ""
        return p if p and os.path.isdir(p) else ""

    def _layer_name_for(self, path):
        return os.path.splitext(os.path.basename(path))[0]

    @staticmethod
    def _structure_folders(root):
        """All sub-folders (relative path tuples), hidden ones skipped."""
        out = []
        for dirpath, dirnames, _ in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for d in dirnames:
                out.append(tuple(rel_dirs_of(os.path.join(dirpath, d, "x"),
                                             root)))
                if len(out) >= MAX_SYNC_FOLDERS:
                    return out, True
        return out, False

    def _top_group(self, root, create=False):
        tree = QgsProject.instance().layerTreeRoot()
        name = os.path.basename(root.rstrip("\\/"))
        for c in tree.children():
            if isinstance(c, QgsLayerTreeGroup) and c.name() == name:
                return c
        return tree.insertGroup(0, name) if create else None

    @staticmethod
    def _find_child_group(parent, name):
        if parent is None:
            return None
        for c in parent.children():
            if isinstance(c, QgsLayerTreeGroup) and c.name() == name:
                return c
        return None

    def preview_structure(self):
        if not hasattr(self, "tree_struct"):
            return
        self.tree_struct.clear()
        root = self._structure_root()
        if not root:
            self.lbl_struct.setText("Choose a folder below.")
            return
        folders, capped = self._structure_folders(root)
        top_grp = self._top_group(root)
        top = QTreeWidgetItem([os.path.basename(root.rstrip("\\/")),
                               "yes" if top_grp else "new"])
        self.tree_struct.addTopLevelItem(top)
        items, groups = {(): top}, {(): top_grp}
        new = 0 if top_grp else 1
        for rel in folders:
            grp = self._find_child_group(groups.get(rel[:-1]), rel[-1])
            groups[rel] = grp
            if grp is None:
                new += 1
            it = QTreeWidgetItem([rel[-1], "yes" if grp else "new"])
            items[rel[:-1]].addChild(it)
            items[rel] = it
        self.tree_struct.expandAll()
        self.tree_struct.resizeColumnToContents(0)
        self.lbl_struct.setText("{} folder(s), {} new group(s) to create{}."
                                .format(len(folders) + 1, new,
                                        " (limited to {})".format(
                                            MAX_SYNC_FOLDERS)
                                        if capped else ""))

    # ----- rename .xyz layers placed in synced groups -----
    def _on_tree_added(self, node, i0, i1):
        if not self.chk_rename_groups.isChecked():
            return
        ids = []
        kids = node.children()
        for i in range(i0, min(i1, len(kids) - 1) + 1):
            child = kids[i]
            if isinstance(child, QgsLayerTreeLayer):
                ids.append(child.layerId())
            elif isinstance(child, QgsLayerTreeGroup):
                ids += [n.layerId() for n in child.findLayers()]
        if ids:
            QTimer.singleShot(0, partial(self._rename_in_groups, ids))

    def _rename_in_groups(self, ids):
        proj = QgsProject.instance()
        root = proj.layerTreeRoot()
        for lid in ids:
            lyr = proj.mapLayer(lid)
            if not is_point_layer(lyr) or not (
                    is_xyz_memory_layer(lyr) or lyr.customProperty(PROP_SOURCE)):
                continue
            names, folder = self._synced_path(root.findLayer(lid))
            if names is None:
                continue
            base = lyr.customProperty(PROP_BASE_NAME)
            if not base:
                src = lyr.customProperty(PROP_SOURCE)
                base = os.path.splitext(os.path.basename(src))[0] \
                    if src and not lyr.customProperty(PROP_MERGED) \
                    else lyr.name()
                lyr.setCustomProperty(PROP_BASE_NAME, base)
            parts = [folder_code(n) for n in names] + [file_code(base)]
            new = "_".join(p for p in parts if p)
            if folder:
                lyr.setCustomProperty(PROP_HINT_DIR, folder)
            if new and lyr.name() != new:
                old = lyr.name()
                lyr.setName(new)
                self._log("Renamed '{}' -> '{}'".format(old, new))

    def sync_structure(self):
        root = self._structure_root()
        if not root:
            self._error("Choose the project folder first.")
            return
        self._save_settings()
        folders, capped = self._structure_folders(root)
        existed = self._top_group(root) is not None
        top = self._top_group(root, create=True)
        top.setCustomProperty(PROP_GROUP_FOLDER, root)
        groups, created = {(): top}, 0 if existed else 1
        for rel in folders:
            parent = groups[rel[:-1]]
            grp = self._find_child_group(parent, rel[-1])
            if grp is None:
                grp = parent.addGroup(rel[-1])
                created += 1
            grp.setCustomProperty(PROP_GROUP_FOLDER,
                                  os.path.join(root, *rel))
            groups[rel] = grp
        self._log("Folder sync '{}': {} group(s) created, {} already there{}."
                  .format(top.name(), created,
                          len(folders) + 1 - created,
                          " (limited to {} folders)".format(MAX_SYNC_FOLDERS)
                          if capped else ""))
        self.preview_structure()

    @staticmethod
    def _add_map_grid(mp):
        try:
            from qgis.core import QgsLayoutItemMapGrid
            ext = mp.extent()
            span = max(ext.width(), ext.height())
            raw = span / 5.0
            mag = 10 ** int(len(str(int(raw))) - 1) if raw >= 1 else 1
            interval = max(1, round(raw / mag)) * mag
            grid = QgsLayoutItemMapGrid("Grid", mp)
            grid.setIntervalX(interval)
            grid.setIntervalY(interval)
            grid.setStyle(QgsLayoutItemMapGrid.Cross)
            grid.setCrossLength(2)
            grid.setAnnotationEnabled(True)
            grid.setAnnotationPrecision(0)
            mp.grids().addGrid(grid)
        except Exception as exc:
            log_skipped("Adding the coordinate grid to the chart layout", exc)
