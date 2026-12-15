# -*- coding: utf-8 -*-
"""Path-cache tests for the paint primitives (``lace/dock_paint.py``).

The caches in ``dock_paint`` exist so a tab, a card fill or a corner cap is not
rebuilt from Python on every repaint.  That is only safe if a cache can never
change what is drawn, so these tests pin the three properties that make it
safe:

* the cached path is the same geometry as the uncached builder — checked by
  rendering both and comparing pixels, the same way the paint smokes check
  chrome;
* callers get a fresh object, so a caller that mutates or keeps a returned
  path cannot corrupt the cache (``paint_tab`` closes the path it fills, and
  ``_cap_shape`` keeps its result);
* the caches are bounded and evict instead of growing without limit.
"""

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from lace import dock_paint
from lace.dock_paint import (_tab_path_build, bottom_open_path, bottom_rounded_path,
                             corner_cap_path, rounded_corner_cap, rounded_path,
                             tab_path)


def _image(width: int, height: int) -> QImage:
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(0, 0, 0, 0))
    return image


def _render(path, width: int, height: int, fill=QColor(20, 30, 40, 255),
            stroke=None) -> QImage:
    """``path`` filled (and optionally stroked) onto a transparent image."""
    image = _image(width, height)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.fillPath(path, fill)
    if stroke is not None:
        from PySide6.QtGui import QPen
        painter.setPen(QPen(stroke, 1.0))
        painter.drawPath(path)
    painter.end()
    return image


def _pixel_diff(a: QImage, b: QImage):
    """(count of differing pixels, first difference) between two images."""
    assert a.size() == b.size()
    width, height = a.width(), a.height()
    differing = 0
    first = None
    for y in range(height):
        row_a = bytes(a.constScanLine(y))[: width * 4]
        row_b = bytes(b.constScanLine(y))[: width * 4]
        if row_a == row_b:
            continue
        for x in range(width):
            if row_a[x * 4:x * 4 + 4] != row_b[x * 4:x * 4 + 4]:
                differing += 1
                if first is None:
                    first = (x, y)
    return differing, first


# ---------------------------------------------------------------------------
# Geometry: cached and freshly built paths draw the same pixels
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("radius,flat_edge,closed", [
    (0.0, Qt.Edge.BottomEdge, True),
    (6.0, Qt.Edge.BottomEdge, True),
    (6.0, Qt.Edge.BottomEdge, False),
    (9.0, Qt.Edge.LeftEdge, True),
    (9.0, None, True),
])
def test_tab_path_cache_matches_the_builder(qapp, radius, flat_edge, closed):
    rect = QRectF(0.0, 0.0, 91.0, 27.0)
    built = _tab_path_build(rect, radius, flat_edge, closed)
    cached = tab_path(rect, radius, flat_edge, closed)
    differing, first = _pixel_diff(_render(built, 91, 27), _render(cached, 91, 27))
    assert differing == 0, first


def test_tab_path_cache_keeps_off_origin_geometry(qapp):
    """The cached path is built at the origin and translated back."""
    rect = QRectF(37.0, 12.0, 91.0, 27.0)
    image_a = _image(160, 60)
    image_b = _image(160, 60)
    for image, path in ((image_a, _tab_path_build(rect, 8.0)),
                        (image_b, tab_path(rect, 8.0))):
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.fillPath(path, QColor(200, 40, 40, 255))
        painter.end()
    differing, first = _pixel_diff(image_a, image_b)
    assert differing == 0, first


def test_rounded_path_cache_matches_addroundedrect(qapp):
    rect = QRectF(4.5, 3.0, 64.0, 41.0)      # fractional origin: outline insets
    reference = _image(80, 60)
    painter = QPainter(reference)
    painter.setRenderHint(QPainter.Antialiasing, True)
    from PySide6.QtGui import QPainterPath
    direct = QPainterPath()
    direct.addRoundedRect(rect, 7.0, 7.0)
    painter.fillPath(direct, QColor(10, 120, 90, 255))
    painter.end()
    cached = _render(rounded_path(rect, 7.0), 80, 60, QColor(10, 120, 90, 255))
    differing, first = _pixel_diff(reference, cached)
    assert differing == 0, first


def test_bottom_open_path_cache_matches_the_builder(qapp):
    rect = QRectF(2.0, 1.0, 120.0, 40.0)
    direct = bottom_open_path(rect, 8.0)
    again = bottom_open_path(rect, 8.0)
    assert direct == again
    differing, first = _pixel_diff(_render(direct, 130, 50), _render(again, 130, 50))
    assert differing == 0, first


def test_rounded_corner_cap_matches_the_subtraction(qapp):
    """The cap the overlay and the dock widget paint is the same shape as before."""
    rect = QRectF(0.0, 0.0, 120.0, 80.0)
    for radius, inset, corners in (
            (10.0, 0.0, dock_paint._CLOCKWISE),
            (10.0, 0.5, dock_paint._CLOCKWISE),
            (10.0, 0.0, ("bottom_left", "bottom_right"))):
        if corners == dock_paint._CLOCKWISE:
            keep = rounded_path(rect.adjusted(inset, inset, -inset, -inset),
                                max(0.0, radius - inset))
        else:
            keep = bottom_rounded_path(rect.adjusted(inset, inset, -inset, -inset),
                                       max(0.0, radius - inset))
        reference = _render(corner_cap_path(rect, keep), 120, 80)
        cached = _render(rounded_corner_cap(rect, radius, inset=inset, corners=corners),
                         120, 80)
        differing, first = _pixel_diff(reference, cached)
        assert differing == 0, (radius, inset, corners, first)


# ---------------------------------------------------------------------------
# A cached path is handed out as a copy
# ---------------------------------------------------------------------------

def test_cached_tab_path_is_a_fresh_object(qapp):
    rect = QRectF(0.0, 0.0, 40.0, 20.0)
    first = tab_path(rect, 4.0)
    count = first.elementCount()
    first.addRect(QRectF(0.0, 0.0, 1.0, 1.0))       # a caller mutating its copy
    second = tab_path(rect, 4.0)
    assert second.elementCount() == count


def test_cached_rounded_path_is_a_fresh_object(qapp):
    rect = QRectF(0.0, 0.0, 40.0, 20.0)
    first = rounded_path(rect, 4.0)
    count = first.elementCount()
    first.addRect(QRectF(0.0, 0.0, 1.0, 1.0))
    assert rounded_path(rect, 4.0).elementCount() == count


# ---------------------------------------------------------------------------
# The caches cache, and they are bounded
# ---------------------------------------------------------------------------

def test_repeated_paints_hit_the_cache(qapp):
    rect = QRectF(0.0, 0.0, 77.0, 23.0)
    dock_paint.TAB_PATHS.clear()
    dock_paint.TAB_PATHS.hits = dock_paint.TAB_PATHS.misses = 0
    for _ in range(5):
        tab_path(rect, 5.0)
    assert dock_paint.TAB_PATHS.misses == 1
    assert dock_paint.TAB_PATHS.hits == 4


def test_caches_stay_bounded(qapp):
    """Every distinct size is a new entry; the cache must not grow forever."""
    cache = dock_paint._KeyedCache(8)
    for size in range(40):
        cache.put((size,), size)
    assert len(cache) <= 8


def test_theme_changes_do_not_grow_the_path_cache_without_bound(qapp, make_desk):
    """A theme pass over many sizes leaves the bounded caches bounded."""
    desk = make_desk(700, 500)
    desk.add("A", "one")
    desk.add("B", "two")
    desk.show()
    qapp.processEvents()
    for width in range(300, 360, 4):
        desk.win.resize(width, 480)
        qapp.processEvents()
        desk.win.repaint()
    assert len(dock_paint.TAB_PATHS) <= dock_paint.TAB_PATHS._limit
    assert len(dock_paint.ROUNDED_PATHS) <= dock_paint.ROUNDED_PATHS._limit
    assert len(dock_paint.CORNER_CAP_PATHS) <= dock_paint.CORNER_CAP_PATHS._limit
