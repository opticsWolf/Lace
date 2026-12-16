# -*- coding: utf-8 -*-
# Lace: Advanced PySide6 Docking System
# Copyright (c) 2026 opticsWolf
#
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of Lace.
# Licensed under the Apache License, Version 2.0.


from math import ceil, sqrt
from dataclasses import dataclass
from typing import Optional, Tuple, Union

from PySide6.QtCore import Qt, QRectF, QLineF, QPointF, QSizeF
from PySide6.QtGui import (QBrush, QColor, QLinearGradient, QPainter, QPainterPath,
                           QPen, QPixmap, QPolygonF)

from lace.enums import DockWidgetArea, OverlayMode

_INV_SQRT2 = 1.0 / sqrt(2.0)

# ---------------------------------------------------------------------------
#  Caches for the static shapes
#
#  A tab's rounded outline, a card's rounded fill and a corner cap are the same
#  geometry every frame: only the rect around them moves or resizes.  The path
#  that draws them is rebuilt from Python on every paint — ``tab_path`` alone
#  builds four arcs through ``_corner_arc`` and was called 36 times a frame in
#  ``perf_bench.py --only resize`` — so it is cached here, keyed by everything
#  the geometry depends on.
#
#  Paths, not rasters.  A cached pixmap would have to round every pixel through
#  premultiplied alpha on the way back, which moves antialiased edges by one
#  step out of 255 and would break the "pixel output identical" rule; the same
#  path drawn at the same place draws exactly the same pixels.  Entries are
#  dropped oldest-first once a cache is full, so a long session cannot grow one
#  without bound.
# ---------------------------------------------------------------------------

class _KeyedCache:
    """Bounded, insertion-ordered cache.

    ``get`` moves an entry to the newest end, so what a full cache drops is
    whatever a live theme has stopped asking for.  The entries here are a
    handful of path objects each, and the keys are small tuples.
    """

    __slots__ = ("_items", "_limit", "hits", "misses")

    def __init__(self, limit: int):
        self._items: dict = {}
        self._limit = max(1, limit)
        #: Counters, so a test can prove the cache is actually reusing.
        self.hits = 0
        self.misses = 0

    def get(self, key):
        value = self._items.get(key)
        if value is None:
            self.misses += 1
            return None
        self.hits += 1
        self._items[key] = self._items.pop(key)      # newest end
        return value

    def put(self, key, value):
        if len(self._items) >= self._limit:
            for stale in list(self._items)[: max(1, self._limit // 8)]:
                del self._items[stale]
        self._items[key] = value
        return value

    def clear(self) -> None:
        self._items.clear()

    def __len__(self) -> int:
        return len(self._items)


#: Outline paths, keyed by their size at the origin: :func:`tab_path` and
#: everything built on it (title bars, panel fills, borders, tabs).
TAB_PATHS = _KeyedCache(384)
#: Filled rounded rects, keyed the same way (:func:`rounded_path`).
ROUNDED_PATHS = _KeyedCache(256)
#: The three-sided outline under a ``border_below_title`` title bar.
BOTTOM_OPEN_PATHS = _KeyedCache(128)
#: Corner caps (:func:`rounded_corner_cap`), which cost a boolean subtraction.
CORNER_CAP_PATHS = _KeyedCache(192)


def tab_path(rect: QRectF, radius: float,
             flat_edge: Optional[Qt.Edge] = Qt.Edge.BottomEdge,
             closed: bool = True) -> QPainterPath:
    """Cached :func:`_tab_path_build`, moved to ``rect``'s position.

    The path is built once at the origin for its size and then translated for
    each call, so the returned object is always a fresh copy and callers may
    keep or mutate it freely.  The geometry is unchanged: a translation of an
    outline does not change a single covered pixel, antialiasing included —
    which is why this caches the path rather than a rendered pixmap.

    Cached because the same tab, title bar and card outline are rebuilt from
    Python on every paint: 36 ``tab_path`` calls a frame and 180
    ``_corner_arc`` calls behind them in ``perf_bench.py --only resize``, for
    maybe a dozen distinct sizes.
    """
    key = (rect.width(), rect.height(), radius, flat_edge, closed)
    cached = TAB_PATHS.get(key)
    if cached is None:
        cached = TAB_PATHS.put(
            key, _tab_path_build(QRectF(0.0, 0.0, rect.width(), rect.height()),
                                 radius, flat_edge, closed))
    return cached.translated(rect.left(), rect.top())


def rounded_path(rect: QRectF, radius: float) -> QPainterPath:
    """Cached ``QPainterPath().addRoundedRect(rect, radius, radius)``."""
    key = (rect.width(), rect.height(), radius)
    cached = ROUNDED_PATHS.get(key)
    if cached is None:
        path = QPainterPath()
        path.addRoundedRect(QRectF(0.0, 0.0, rect.width(), rect.height()),
                            radius, radius)
        cached = ROUNDED_PATHS.put(key, path)
    return cached.translated(rect.left(), rect.top())


#: The four corners in clockwise order, and the two each edge owns — also
#: clockwise, so ``_EDGE_CORNERS[e][1]`` is where a path that skips ``e``
#: starts and ``[0]`` is where it ends.
_CLOCKWISE = ("top_left", "top_right", "bottom_right", "bottom_left")
_EDGE_CORNERS = {
    Qt.Edge.TopEdge:    ("top_left", "top_right"),
    Qt.Edge.RightEdge:  ("top_right", "bottom_right"),
    Qt.Edge.BottomEdge: ("bottom_right", "bottom_left"),
    Qt.Edge.LeftEdge:   ("bottom_left", "top_left"),
}
_OPPOSITE_EDGE = {
    Qt.Edge.TopEdge:    Qt.Edge.BottomEdge,
    Qt.Edge.BottomEdge: Qt.Edge.TopEdge,
    Qt.Edge.LeftEdge:   Qt.Edge.RightEdge,
    Qt.Edge.RightEdge:  Qt.Edge.LeftEdge,
}


def _corner_arc(rect: QRectF, radius: float,
                corner: str) -> Tuple[QRectF, float, QPointF, QPointF]:
    """``(arc_rect, start_angle, entry, square_point)`` for one corner of ``rect``.

    The sweep is always -90 degrees, so the corners chain into a clockwise
    traversal.  ``entry`` is where the arc meets the incoming edge;
    ``square_point`` is where the corner sits when it is not rounded at all.
    """
    left, top, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
    r, d = radius, 2.0 * radius
    if corner == "top_left":
        return (QRectF(left, top, d, d), 180.0,
                QPointF(left, top + r), QPointF(left, top))
    if corner == "top_right":
        return (QRectF(right - d, top, d, d), 90.0,
                QPointF(right - r, top), QPointF(right, top))
    if corner == "bottom_right":
        return (QRectF(right - d, bottom - d, d, d), 0.0,
                QPointF(right, bottom - r), QPointF(right, bottom))
    return (QRectF(left, bottom - d, d, d), 270.0,
            QPointF(left + r, bottom), QPointF(left, bottom))


def _tab_path_build(rect: QRectF, radius: float,
                    flat_edge: Optional[Qt.Edge] = Qt.Edge.BottomEdge,
                    closed: bool = True) -> QPainterPath:
    """Path for a tab whose corners on ``flat_edge`` stay square.

    The general form behind every tab outline in Lace.  ``flat_edge`` is the
    side the tab is joined along — the bottom for a dock area's tabs, the
    window-facing or content-facing side for a sidebar's — and its two corners
    keep their right angle while the other two follow ``radius``.  Pass
    ``None`` to round all four, which leaves no edge to open and so is always
    closed.

    With ``closed=False`` the segment *along* ``flat_edge`` is left out, so a
    stroke of the result outlines the other three sides only and the tab reads
    as joined to whatever sits on that side.  Filled, an open path closes
    implicitly and is identical to the closed one, so only ever stroke it.
    """
    path = QPainterPath()
    r = max(0.0, radius)
    flat = _EDGE_CORNERS[flat_edge] if flat_edge is not None else ()
    closed = closed or not flat

    if r <= 0 and closed:
        path.addRect(rect)
        return path

    def rounded(corner: str) -> bool:
        return r > 0 and corner not in flat

    if closed:
        order = _CLOCKWISE
        arc, angle, entry, point = _corner_arc(rect, r, order[0])
        # Start where the first corner meets its incoming edge, so the run back
        # to it — the one edge no corner draws — is what closeSubpath() adds.
        path.moveTo(entry if rounded(order[0]) else point)
    else:
        # The flat edge is skipped: start at its far corner and finish on its
        # near one, covering the other three sides.
        end_corner, start_corner = _EDGE_CORNERS[flat_edge]
        start = _CLOCKWISE.index(start_corner)
        order = tuple(_CLOCKWISE[(start + step) % 4] for step in (1, 2, 3))
        path.moveTo(_corner_arc(rect, r, start_corner)[3])

    for corner in order:
        # arcTo() draws the straight run from the current point to the arc's
        # start itself, so the edges between corners need no lineTo of their own.
        arc, angle, entry, point = _corner_arc(rect, r, corner)
        if rounded(corner):
            path.arcTo(arc, angle, -90.0)
        else:
            path.lineTo(point)
    if closed:
        path.closeSubpath()
    return path


def chrome_content_margin(border_width: float, radius: float) -> int:
    """Inset that keeps a square child clear of the border and corner arcs.

    See :meth:`ChromeTokens.content_margin` for the derivation.  Exposed as a
    free function so widgets nested inside a chrome frame (e.g. a title bar)
    can compute the same inset without owning a :class:`ChromeTokens`.
    """
    corner = radius * (1.0 - _INV_SQRT2) + border_width * _INV_SQRT2
    return ceil(max(border_width, corner))


def corner_cap_path(rect: QRectF, keep: QPainterPath) -> QPainterPath:
    """The part of ``rect`` outside ``keep``: the corners a rounded shape
    leaves uncovered."""
    cap = QPainterPath()
    cap.addRect(rect)
    return cap.subtracted(keep)


def rounded_corner_cap(rect: QRectF, radius: float, *,
                       inset: float = 0.0,
                       corners: Tuple[str, ...] = _CLOCKWISE) -> QPainterPath:
    """Cached :func:`corner_cap_path` against a rounded rect of the same size.

    The usual shape — "everything outside the card's rounded edge" — as one
    call, so the boolean subtraction behind it is done once per size instead
    of once per paint.  ``inset`` pulls the rounded shape in by that much
    before subtracting, which is how the outline overlay caps its own border:
    its rounded edge sits half a pen width inside the widget.
    ``corners`` selects which corners are rounded, for the two-arc shapes.

    Cached by size and rounded at the origin, then translated, so the geometry
    is unchanged and the returned path is a fresh copy.
    """
    key = (rect.width(), rect.height(), radius, inset, corners)
    cached = CORNER_CAP_PATHS.get(key)
    if cached is None:
        local = QRectF(0.0, 0.0, rect.width(), rect.height())
        if corners == _CLOCKWISE:
            keep = rounded_path(local.adjusted(inset, inset, -inset, -inset),
                                max(0.0, radius - inset))
        else:
            keep = tab_path(local.adjusted(inset, inset, -inset, -inset),
                            max(0.0, radius - inset),
                            Qt.Edge.TopEdge if corners[0].startswith("bottom")
                            else Qt.Edge.BottomEdge, closed=True)
        cached = CORNER_CAP_PATHS.put(key, corner_cap_path(local, keep))
    return cached.translated(rect.left(), rect.top())


def paint_corner_cap(p: QPainter, cap: QPainterPath, backdrop: QColor) -> None:
    """Fill ``cap`` with ``backdrop``, antialiased.

    Source composition *replaces* what the content painted there, so a
    transparent backdrop (a translucent window) clears the corners instead of
    leaving them untouched; an opaque one looks the same either way.
    """
    if cap.isEmpty():
        return
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setCompositionMode(QPainter.CompositionMode_Source)
    p.fillPath(cap, backdrop)
    p.restore()


def top_rounded_path(rect: QRectF, radius: float) -> QPainterPath:
    """Path for a rect with only its two top corners rounded.

    Used for surfaces that sit flush against a lower edge (title bars, tabs):
    the top corners follow the enclosing card, the bottom stays square.
    """
    return tab_path(rect, radius, Qt.Edge.BottomEdge, closed=True)


def bottom_open_path(rect: QRectF, radius: float) -> QPainterPath:
    """Path along the left, bottom and right edges only — the top is left open.

    The mirror of :func:`top_open_path`: a "U" whose bottom corners follow the
    card's radius. Stroked, it outlines a panel whose top edge is closed by
    something else — the rule under a dock area's title bar.
    """
    key = (rect.width(), rect.height(), radius)
    cached = BOTTOM_OPEN_PATHS.get(key)
    if cached is None:
        width, height = rect.width(), rect.height()
        r = max(0.0, radius)
        path = QPainterPath()
        top = 0.0
        bottom, right = height, width
        if r <= 0:
            path.moveTo(0.0, top)
            path.lineTo(0.0, bottom)
            path.lineTo(right, bottom)
            path.lineTo(right, top)
        else:
            d = 2.0 * r
            path.moveTo(0.0, top)
            path.lineTo(0.0, bottom - r)
            path.arcTo(0.0, bottom - d, d, d, 180.0, 90.0)          # bottom-left
            path.lineTo(right - r, bottom)
            path.arcTo(right - d, bottom - d, d, d, 270.0, 90.0)    # bottom-right
            path.lineTo(right, top)
        cached = BOTTOM_OPEN_PATHS.put(key, path)
    return cached.translated(rect.left(), rect.top())


def top_open_path(rect: QRectF, radius: float) -> QPainterPath:
    """Path along the left, top and right edges only — the bottom is left open.

    :func:`top_rounded_path` without its closing bottom segment.  Stroked, it
    outlines a tab on three sides so the tab reads as joined to the panel
    below, the way a browser tab does; filled it would be identical to the
    closed path, so only stroke it.
    """
    return tab_path(rect, radius, Qt.Edge.BottomEdge, closed=False)


def bottom_rounded_path(rect: QRectF, radius: float) -> QPainterPath:
    """Path for a rect with only its two bottom corners rounded.

    Used for surfaces that sit at the bottom of a rounded card (DockWidget):
    the bottom corners follow the enclosing card, the top stays square.
    """
    return tab_path(rect, radius, Qt.Edge.TopEdge, closed=True)



@dataclass(frozen=True)
class ChromeTokens:
    """Everything needed to paint a rounded, optionally outlined panel."""
    bg: QColor
    border: Optional[QColor] = None
    border_width: float = 0.0
    radius: float = 0.0
    focus_border: Optional[QColor] = None
    #: Draw the outline on the left, right and bottom only, starting below the
    #: title bar — the rule under the title bar closes the top. The fill is
    #: unaffected and still covers the whole rounded card.
    border_below_title: bool = False

    def content_margin(self) -> int:
        """Margin that keeps a square child clear of both the straight border
        and the rounded corner arc.

        The child's corner sits at ``(m, m)`` from the widget corner; the inner
        edge of the stroke is an arc of radius ``radius - border_width`` centred
        at ``(radius, radius)``.  Keeping the corner inside that arc requires
        ``m >= radius*(1 - 1/sqrt2) + border_width/sqrt2``; on the straight
        edges the stroke simply needs ``m >= border_width``.
        """
        return chrome_content_margin(self.border_width, self.radius)


def _rect_path(rect: QRectF) -> QPainterPath:
    """A rectangular :class:`QPainterPath` (``hole`` may be given as a rect)."""
    path = QPainterPath()
    path.addRect(rect)
    return path


def paint_panel_bg(p: QPainter, rect: QRectF, c: ChromeTokens,
                   header: Optional[Tuple[float, QColor, Optional[Union[QRectF, QPainterPath]]]] = None) -> None:
    """Paint only the filled background of a rounded panel.

    ``header`` is ``(bottom, colour, hole)``: the band of the card above ``bottom``
    is filled in ``colour`` rather than the panel's.  A title bar sits inside
    the ring the outline is given, and wherever that outline does not cover
    the ring -- transparent, the canvas's own colour, or a 1.5 px pen short of
    a 2 px inset -- the ring would otherwise show the panel as a thin, lighter
    (or darker) edge around the title bar.  ``hole``, when set, is left in the
    panel's colour: the part of the band beside a panel-coloured active tab.
    """
    p.setRenderHint(QPainter.Antialiasing, True)
    w = c.border_width
    inset = (w / 2.0) + 0.5 if w > 0 else 0.0
    r = QRectF(rect).adjusted(inset, inset, -inset, -inset)
    radius = max(0.0, c.radius - inset)

    if c.bg is not None and c.bg.alpha() > 0:
        path = rounded_path(r, radius)
        p.fillPath(path, c.bg)
        if header is not None and header[1].alpha() == 255 and header[0] > r.top():
            bottom, colour, hole = header
            # The band is a horizontal slice off the top of the card, so the
            # slice of the rounded outline inside it is just the two top arcs
            # and a straight bottom edge: an intersection of the whole card
            # path with the band computes that shape over the card's full area,
            # which is what made this the most expensive call in a resize frame.
            # Building the slice directly is the same geometry (same arcs, same
            # straight edges, so the same antialiased pixels) for a path that
            # already comes out of a cache.  A band shorter than the radius
            # would have its arcs overlap, and there the old intersection is
            # still the right shape.
            height = bottom - r.top()
            if 0.0 < height and height >= radius > 0.0:
                band = top_rounded_path(
                    QRectF(r.left(), r.top(), r.width(), height), radius)
                if hole is not None:
                    cut = hole if isinstance(hole, QPainterPath) else _rect_path(hole)
                    band = band.subtracted(cut)
            else:
                band = QPainterPath()
                band.addRect(QRectF(rect.left(), rect.top(), rect.width(),
                                    bottom - rect.top()))
                if hole is not None:
                    cut = hole if isinstance(hole, QPainterPath) else _rect_path(hole)
                    band = band.subtracted(cut)
                band = path.intersected(band)
            p.fillPath(band, colour)


def paint_panel_border(p: QPainter, rect: QRectF, c: ChromeTokens,
                       focused: bool = False,
                       top: Optional[float] = None,
                       side_inset: Optional[float] = None) -> None:
    """Paint only the outline stroke of a rounded panel.

    With :attr:`ChromeTokens.border_below_title` and a ``top`` coordinate, the
    stroke covers the left, right and bottom edges only, running up to ``top``
    (the underside of the title bar) instead of closing across it.

    ``side_inset`` moves that three-sided outline inwards by that many pixels
    on the left, right and bottom, so it lines up with the tab strip's own
    outline rather than sitting a couple of pixels outside it.  Pass the
    distance from the panel's edge to the title bar's — the tab column starts
    there, so the leftmost tab's outline and the panel's left edge become one
    continuous line.  Both strokes are then centred half a pen width in from
    that same edge; a mismatch of even half a pixel antialiases into a visible
    step, so this branch deliberately drops the extra half-pixel the closed
    path uses to stay clear of the widget edge (``side_inset`` already provides
    that clearance).
    """
    w = c.border_width
    border_col = c.focus_border if (focused and c.focus_border is not None) else c.border
    if w <= 0 or border_col is None:
        return

    p.setRenderHint(QPainter.Antialiasing, True)

    if c.border_below_title and top is not None:
        # The verticals start at the title bar's bottom edge, so the rule the
        # title bar draws there becomes the fourth side.  The top corner radius
        # is dropped with the top edge — there is no corner left to round.
        m = 0.0 if side_inset is None else max(0.0, float(side_inset))
        inset = m + (w / 2.0)
        r = QRectF(rect).adjusted(inset, 0.0, -inset, -inset)
        r.setTop(min(float(top), r.bottom()))
        path = bottom_open_path(r, max(0.0, c.radius - inset))
    else:
        inset = (w / 2.0) + 0.5
        r = QRectF(rect).adjusted(inset, inset, -inset, -inset)
        path = rounded_path(r, max(0.0, c.radius - inset))

    p.setPen(QPen(border_col, w))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)


def paint_panel(p: QPainter, rect: QRectF, c: ChromeTokens,
                focused: bool = False) -> None:
    """Paint a rounded panel: fill + optional outline.  THE core primitive."""
    paint_panel_bg(p, rect, c)
    paint_panel_border(p, rect, c, focused)



def _edge_strip(rect: QRectF, edge: Qt.Edge, width: float) -> QRectF:
    """Rect for an indicator strip of ``width`` along one ``edge`` of ``rect``."""
    w = float(width)
    if edge == Qt.Edge.TopEdge:
        return QRectF(rect.left(), rect.top(), rect.width(), w)
    if edge == Qt.Edge.LeftEdge:
        return QRectF(rect.left(), rect.top(), w, rect.height())
    if edge == Qt.Edge.RightEdge:
        return QRectF(rect.right() - w, rect.top(), w, rect.height())
    return QRectF(rect.left(), rect.bottom() - w, rect.width(), w)   # BottomEdge


def _outline_rect(rect: QRectF, inset: float, flat_edge: Optional[Qt.Edge],
                  closed: bool) -> QRectF:
    """``rect`` pulled in by ``inset`` on every side the outline is stroked on.

    The flat edge of an open outline carries no stroke, so nothing has to be
    kept clear of it and the three sides run right down to it.
    """
    sides = {Qt.Edge.LeftEdge: inset, Qt.Edge.TopEdge: inset,
             Qt.Edge.RightEdge: inset, Qt.Edge.BottomEdge: inset}
    if not closed and flat_edge is not None:
        sides[flat_edge] = 0.0
    return rect.adjusted(sides[Qt.Edge.LeftEdge], sides[Qt.Edge.TopEdge],
                         -sides[Qt.Edge.RightEdge], -sides[Qt.Edge.BottomEdge])


def paint_tab(p: QPainter, rect: QRectF, *, bg: Optional[QColor] = None,
              bg_gradient: Optional[Tuple[QColor, QColor]] = None,
              radius: float = 0.0,
              indicator: Optional[QColor] = None, indicator_width: int = 0,
              indicator_edge: Qt.Edge = Qt.Edge.BottomEdge,
              border: Optional[QColor] = None, border_width: float = 0.0,
              flat_edge: Optional[Qt.Edge] = Qt.Edge.BottomEdge,
              border_closed: bool = False) -> None:
    """Paint a tab: rounded background (solid ``bg`` or a horizontal
    ``bg_gradient``) + an optional active-edge indicator strip.

    ``flat_edge`` is the side the tab is joined along, whose two corners stay
    square while the other two follow ``radius`` — the bottom for a dock area's
    tabs, the window- or content-facing side for a sidebar's.  ``None`` rounds
    all four.

    The strip is clipped to the tab path so it follows the rounded corners.
    ``indicator_edge`` selects which of the four edges it hugs — Top/Bottom for
    horizontal dock tabs, Left/Right for the vertical sidebar tabs.

    ``border`` / ``border_width`` add an outline.  By default it skips the flat
    edge, which stays open so the tab reads as joined to whatever sits on that
    side; ``border_closed`` runs it the whole way round instead.  With all four
    corners rounded there is no edge left to open, so the outline is always
    closed.  It is inset by half the pen width so the stroke lands inside the
    tab rather than being clipped in half at its edge.
    """
    p.setRenderHint(QPainter.Antialiasing, True)
    path = tab_path(rect, radius, flat_edge)

    if bg_gradient is not None:
        g = QLinearGradient(rect.topLeft(), rect.topRight())
        g.setColorAt(0.0, bg_gradient[0])
        g.setColorAt(1.0, bg_gradient[1])
        p.fillPath(path, QBrush(g))
    elif bg is not None and bg.alpha() > 0:
        p.fillPath(path, bg)

    if indicator is not None and indicator_width > 0:
        p.save()
        p.setClipPath(path)
        
        edges = []
        if isinstance(indicator_edge, (list, tuple, set)):
            edges = list(indicator_edge)
        elif isinstance(indicator_edge, str):
            edges = [e.strip() for e in indicator_edge.replace(",", " ").split() if e.strip()]
        elif indicator_edge is not None:
            edges = [indicator_edge]
            
        for edge in edges:
            if edge is None or edge == "none":
                continue
            q_edge = edge
            if isinstance(edge, str):
                edge_lower = edge.lower().strip()
                if edge_lower == "top":
                    q_edge = Qt.Edge.TopEdge
                elif edge_lower == "bottom":
                    q_edge = Qt.Edge.BottomEdge
                elif edge_lower == "left":
                    q_edge = Qt.Edge.LeftEdge
                elif edge_lower == "right":
                    q_edge = Qt.Edge.RightEdge
                else:
                    continue
            p.fillRect(_edge_strip(rect, q_edge, indicator_width), indicator)
        p.restore()

    if border is not None and border_width > 0 and border.alpha() > 0:
        inset = border_width / 2.0
        closed = border_closed or flat_edge is None
        outline = tab_path(_outline_rect(rect, inset, flat_edge, closed),
                           max(0.0, radius - inset), flat_edge, closed=closed)
        pen = QPen(border, border_width)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(outline)


def create_high_dpi_drop_indicator_pixmap(
        size: QSizeF, area: DockWidgetArea, mode: OverlayMode,
        colors: Tuple[QColor, QColor, QColor, QColor, QColor],
        device_pixel_ratio: float = 1.0) -> QPixmap:
    """Create a high-DPI drop indicator pixmap for the specified area."""
    border_color, background_color, shadow_color, overlay_color, arrow_color = colors

    pixmap_size = QSizeF(size * device_pixel_ratio)
    pm = QPixmap(pixmap_size.toSize())
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    
    p.setRenderHint(QPainter.Antialiasing)

    shadow_rect = QRectF(pm.rect())

    base_rect = QRectF()
    base_rect.setSize(shadow_rect.size() * 0.7)
    base_rect.moveCenter(shadow_rect.center())

    p.fillRect(shadow_rect, shadow_color)

    p.save()
    
    area_rect = QRectF()
    area_line = QLineF()
    non_area_rect = QRectF()

    if area == DockWidgetArea.top:
        area_rect = QRectF(base_rect.x(), base_rect.y(), base_rect.width(),
                           base_rect.height() * .5)
        non_area_rect = QRectF(base_rect.x(), shadow_rect.height() * .5,
                               base_rect.width(), base_rect.height() * .5)
        area_line = QLineF(area_rect.bottomLeft(), area_rect.bottomRight())
    elif area == DockWidgetArea.right:
        area_rect = QRectF(shadow_rect.width() * .5, base_rect.y(),
                           base_rect.width() * .5, base_rect.height())
        non_area_rect = QRectF(base_rect.x(), base_rect.y(),
                               base_rect.width() * .5, base_rect.height())
        area_line = QLineF(area_rect.topLeft(), area_rect.bottomLeft())
    elif area == DockWidgetArea.bottom:
        area_rect = QRectF(base_rect.x(), shadow_rect.height() * .5,
                           base_rect.width(), base_rect.height() * .5)
        non_area_rect = QRectF(base_rect.x(), base_rect.y(),
                               base_rect.width(), base_rect.height() * .5)
        area_line = QLineF(area_rect.topLeft(), area_rect.topRight())
    elif area == DockWidgetArea.left:
        area_rect = QRectF(base_rect.x(), base_rect.y(),
                           base_rect.width() * .5, base_rect.height())
        non_area_rect = QRectF(shadow_rect.width() * .5, base_rect.y(),
                               base_rect.width() * .5, base_rect.height())
        area_line = QLineF(area_rect.topRight(), area_rect.bottomRight())

    baseSize = base_rect.size()
    
    if (OverlayMode.container == mode and area != DockWidgetArea.center):
        base_rect = area_rect

    p.fillRect(base_rect, background_color)
    
    if area_rect.isValid():
        pen = p.pen()
        pen.setColor(border_color)
        p.setBrush(overlay_color)
        p.setPen(Qt.NoPen)
        p.drawRect(area_rect)
        
        pen = p.pen()
        pen.setWidth(1)
        pen.setColor(border_color)
        pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        p.drawLine(area_line)

    p.restore()
    p.save()

    pen = p.pen()
    pen.setColor(border_color)
    pen.setWidth(1)
    p.setBrush(Qt.NoBrush)
    p.setPen(pen)
    p.drawRect(base_rect)

    p.setBrush(border_color)
    frame_rect = QRectF(base_rect.topLeft(),
                        QSizeF(base_rect.width(), baseSize.height() / 10))
    p.drawRect(frame_rect)
    
    p.restore()

    if (OverlayMode.container == mode and area != DockWidgetArea.center):
        arrow_rect = QRectF()
        arrow_rect.setSize(baseSize)
        arrow_rect.setWidth(arrow_rect.width() / 4.6)
        arrow_rect.setHeight(arrow_rect.height() / 2)
        arrow_rect.moveCenter(QPointF(0, 0))

        arrow = QPolygonF()
        arrow.append(arrow_rect.topLeft())
        arrow.append(QPointF(arrow_rect.right(), arrow_rect.center().y()))
        arrow.append(arrow_rect.bottomLeft())

        p.setPen(Qt.NoPen)
        p.setBrush(arrow_color)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.translate(non_area_rect.center().x(), non_area_rect.center().y())
        
        if area == DockWidgetArea.top:
            p.rotate(-90)
        elif area == DockWidgetArea.right:
            pass
        elif area == DockWidgetArea.bottom:
            p.rotate(90)
        elif area == DockWidgetArea.left:
            p.rotate(180)

        p.drawPolygon(arrow)

    p.end()

    pm.setDevicePixelRatio(device_pixel_ratio)
    return pm

