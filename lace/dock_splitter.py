# -*- coding: utf-8 -*-
# Lace: Advanced PySide6 Docking System
# Copyright (c) 2019 Ken Lauer
# Copyright (c) 2026 opticsWolf
#
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of Lace, adapted from qtpydocking.
# Original code Copyright (c) 2019 Ken Lauer (BSD-3-Clause).
# Modifications Copyright (c) 2026 opticsWolf (Apache-2.0).


import logging
from typing import Optional

from PySide6.QtCore import Qt, QEvent, QSize, QRect, QPointF
from PySide6.QtGui import QPainter, QColor, QMouseEvent, QCursor
from PySide6.QtWidgets import QSplitter, QSplitterHandle, QWidget

from lace.dock_styled import DockStyled
from lace.dock_theme import DockStyleCategory

logger = logging.getLogger(__name__)

#: Enum members this file's hot paths compare against, resolved once.  A
#: handle paints, hit-tests and sizes on every frame of a splitter drag, and
#: the short-form aliases (``Qt.Horizontal``, ``QPainter.Antialiasing``) build
#: the member out of its namespace on every access.  Enum members are
#: singletons, so an ``is`` test means exactly what ``==`` did.
_HORIZONTAL = Qt.Orientation.Horizontal
_LEFT_BUTTON = Qt.MouseButton.LeftButton
_AA = QPainter.RenderHint.Antialiasing
_NO_PEN = Qt.PenStyle.NoPen
_EV_HOVER_MOVE = QEvent.Type.HoverMove
_EV_HOVER_ENTER = QEvent.Type.HoverEnter
_EV_HOVER_LEAVE = QEvent.Type.HoverLeave
_EV_UNGRAB_MOUSE = QEvent.Type.UngrabMouse
_EV_STYLE_CHANGE = QEvent.Type.StyleChange
_EV_FONT_CHANGE = QEvent.Type.FontChange
_SIZE_ALL_CURSOR = Qt.CursorShape.SizeAllCursor
_SPLIT_H_CURSOR = Qt.CursorShape.SplitHCursor
_SPLIT_V_CURSOR = Qt.CursorShape.SplitVCursor


class DockSplitterHandle(QSplitterHandle, DockStyled):
    """
    Custom resize handle for the DockSplitter.

    Reacts to hover events and dynamically reads its colors and thickness
    from the global DockStyleManager.

    Multi-junction resize: when nested splitters meet (e.g. a 2x2 dock grid),
    a handle can cross a perpendicular handle at a junction.  Dragging the
    handle then *co-drags* the perpendicular handle so the whole junction
    resizes in both directions at once.  The perpendicular handles receive
    synthetic press/move/release events (with the same global position
    remapped into their own coordinate space), so each splitter keeps its own
    native Qt drag behaviour — including per-splitter rubber bands when
    opaque resize is disabled.
    """

    STYLE_CATEGORIES = (DockStyleCategory.SPLITTER,)

    #: Handles currently being co-dragged (pressed handle + perpendicular
    #: junction handles).  Class-level so every handle can paint its "active"
    #: state during the drag.
    active_drag_handles = set()

    #: The handle that started the active junction drag (for cleanup).
    _active_drag_owner: Optional['DockSplitterHandle'] = None

    #: Cached ``sizeHint()`` and the orientation/width it was computed for;
    #: see that method.  Class-level so it is readable during ``__init__``,
    #: before the instance dictionary exists -- Qt can ask for the hint while
    #: the handle is being constructed.
    _hint: Optional[QSize] = None
    _hint_orientation: Optional[Qt.Orientation] = None
    _hint_width: Optional[int] = None

    def __init__(self, orientation: Qt.Orientation, parent: 'DockSplitter'):
        super().__init__(orientation, parent)
        self.setAttribute(Qt.WA_Hover, True)
        self._is_hovered = False

        # Junction state
        self._intersecting_handles: list = []   # perpendicular handles co-dragged
        self._hovered_intersecting_handles: list = []
        self._is_forwarding_event = False
        self._junction_drag_active = False

        # New: Space for layout vs visual thickness
        self._total_width = 6   # The physical clickable/gap area
        self._handle_width = 2  # The visual colored line

        self._init_dock_style()

    # ─────────────────────────────────────────────────────────────────────
    #  Junction detection
    # ─────────────────────────────────────────────────────────────────────

    def _all_handles(self) -> list:
        """Every splitter handle in this container, cached on the container.

        ``findChildren`` is a full recursive tree walk, and this runs on every
        hover-move over a handle.  The cache lives on the container and is
        cleared by ``DockContainerWidget._invalidate_layout_caches()``, the one
        choke point for every cache derived from the splitter tree's shape.
        """
        from lace.dock_container_widget import DockContainerWidget
        from lace.util import find_parent

        container = find_parent(DockContainerWidget, self)
        if container is None:
            # Not inside a dock container (e.g. mid-reparent) — walk the tree
            # rather than caching against a widget nothing invalidates.
            window = self.window()
            return window.findChildren(DockSplitterHandle) if window else []

        handles = container._handle_cache
        if handles is None:
            handles = container.findChildren(DockSplitterHandle)
            container._handle_cache = handles
        return handles

    def _find_intersecting_handles(self, global_pos) -> list:
        """Return all visible handles in this container whose hitbox contains
        *global_pos* (excluding ``self``)."""
        intersecting = []
        hitbox_radius = 8
        for h in self._all_handles():
            try:
                if not h.isVisible() or h is self:
                    continue
                # Get global rect
                rect = h.rect()
                top_left = h.mapToGlobal(rect.topLeft())
                bottom_right = h.mapToGlobal(rect.bottomRight())
            except RuntimeError:
                # Cached handle whose C++ object is gone; the next layout
                # change clears the cache, so simply skip it here.
                continue
            global_rect = QRect(top_left, bottom_right).adjusted(
                -hitbox_radius, -hitbox_radius, hitbox_radius, hitbox_radius)
            if global_rect.contains(global_pos):
                intersecting.append(h)
        return intersecting

    def _perpendicular_handles(self, global_pos) -> list:
        """Intersecting handles whose orientation differs from ours (i.e. the
        ones that actually cross us and can be co-dragged)."""
        return [h for h in self._find_intersecting_handles(global_pos)
                if h.orientation() != self.orientation()]

    # ─────────────────────────────────────────────────────────────────────
    #  Junction drag lifecycle
    # ─────────────────────────────────────────────────────────────────────

    def _begin_junction_drag(self, event: QMouseEvent):
        """Record the perpendicular handles under the cursor and arm them."""
        global_pos = event.globalPosition().toPoint()
        perpendicular = self._perpendicular_handles(global_pos)
        if not perpendicular:
            return

        # Defensive: a new press while another handle still owns a drag —
        # end the stale drag first so class state cannot mix two drags.
        owner = DockSplitterHandle._active_drag_owner
        if owner is not None and owner is not self:
            try:
                owner._end_junction_drag()
            except RuntimeError:
                pass

        self._intersecting_handles = perpendicular
        self._junction_drag_active = True
        DockSplitterHandle.active_drag_handles = {self}.union(perpendicular)
        DockSplitterHandle._active_drag_owner = self

        for h in perpendicular:
            h.setCursor(_SIZE_ALL_CURSOR)
            self._forward_event(h, event)

    def _forward_event(self, h: 'DockSplitterHandle', event: QMouseEvent):
        """Deliver a synthetic copy of *event* to handle *h*, remapped into
        *h*'s local coordinates.  The ``_is_forwarding_event`` flag prevents
        re-entrant forwarding."""
        h._is_forwarding_event = True
        try:
            local_pos = QPointF(h.mapFromGlobal(event.globalPosition().toPoint()))
            forwarded = QMouseEvent(event.type(), local_pos,
                                    event.globalPosition(),
                                    event.button(), event.buttons(),
                                    event.modifiers())
            if event.type() == QEvent.MouseButtonPress:
                h.mousePressEvent(forwarded)
            elif event.type() == QEvent.MouseMove:
                h.mouseMoveEvent(forwarded)
            elif event.type() == QEvent.MouseButtonRelease:
                h.mouseReleaseEvent(forwarded)
        finally:
            h._is_forwarding_event = False

    def _end_junction_drag(self):
        """Tear down junction-drag state.

        Called on mouse release *and* on any interrupted drag (grab loss /
        window deactivation via ``QEvent.UngrabMouse``) so the shared
        ``active_drag_handles`` set and cursors can never stay stuck.
        """
        for h in list(self._intersecting_handles):
            try:
                h._restore_split_cursor()
            except RuntimeError:
                pass  # handle destroyed mid-drag
        self._intersecting_handles = []
        self._junction_drag_active = False
        if DockSplitterHandle._active_drag_owner is self:
            DockSplitterHandle._active_drag_owner = None
        DockSplitterHandle.active_drag_handles.clear()

    # ─────────────────────────────────────────────────────────────────────
    #  Mouse events
    # ─────────────────────────────────────────────────────────────────────

    def mousePressEvent(self, event: QMouseEvent):
        if not self._is_forwarding_event and event.button() is _LEFT_BUTTON:
            self._begin_junction_drag(event)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent):
        if (not self._is_forwarding_event
                and event.buttons() & _LEFT_BUTTON
                and self._junction_drag_active):
            for h in list(self._intersecting_handles):
                self._forward_event(h, event)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if not self._is_forwarding_event and event.button() is _LEFT_BUTTON:
            if self._junction_drag_active:
                for h in list(self._intersecting_handles):
                    self._forward_event(h, event)
            self._end_junction_drag()
        super().mouseReleaseEvent(event)

    def event(self, event: QEvent):
        """Junction hover highlighting + SizeAll cursor, and cleanup when an
        active drag is interrupted (mouse grab lost)."""
        kind = event.type()
        if kind is _EV_HOVER_MOVE or kind is _EV_HOVER_ENTER:
            # Prefer the event's own position (deterministic); fall back to the
            # global cursor for platforms where hover positions are unreliable.
            try:
                global_pos = self.mapToGlobal(event.position().toPoint())
            except AttributeError:
                global_pos = QCursor.pos()
            perpendicular = self._perpendicular_handles(global_pos)
            has_cross = bool(perpendicular)

            # Diff against the previous hover set: un-highlight and restore
            # cursors on handles that are no longer intersecting.
            for h in self._hovered_intersecting_handles:
                if h not in perpendicular:
                    h._is_hovered = False
                    h._restore_split_cursor()
                    h.update()
            for h in perpendicular:
                if not h._is_hovered:
                    h._is_hovered = True
                    h.update()
                h.setCursor(_SIZE_ALL_CURSOR)
            self._hovered_intersecting_handles = perpendicular

            # The handle under the cursor gets the cross cursor at a junction.
            self.setCursor(_SIZE_ALL_CURSOR if has_cross
                           else self._split_cursor())

        elif kind is _EV_HOVER_LEAVE:
            for h in self._hovered_intersecting_handles:
                h._is_hovered = False
                h._restore_split_cursor()
                h.update()
            self._hovered_intersecting_handles.clear()
            self._restore_split_cursor()

        elif kind is _EV_UNGRAB_MOUSE:
            # Alt-Tab / window deactivation can end a drag without a release
            # event — clean up so nothing stays highlighted or half-armed.
            if DockSplitterHandle._active_drag_owner is self:
                self._end_junction_drag()

        return super().event(event)

    # ─────────────────────────────────────────────────────────────────────
    #  Cursor helpers
    # ─────────────────────────────────────────────────────────────────────

    def _shares_window_with_active_drag(self) -> bool:
        """Whether the handle that owns the running junction drag is ours."""
        owner = DockSplitterHandle._active_drag_owner
        if owner is None:
            return False
        try:
            return owner.window() is self.window()
        except RuntimeError:
            return False

    def _split_cursor(self) -> Qt.CursorShape:
        return (_SPLIT_H_CURSOR if self.orientation() is _HORIZONTAL
                else _SPLIT_V_CURSOR)

    def _restore_split_cursor(self):
        self.setCursor(self._split_cursor())

    # ─────────────────────────────────────────────────────────────────────
    #  Styling
    # ─────────────────────────────────────────────────────────────────────

    def refresh_style(self):
        """Fetches the latest splitter styles from the active theme."""
        styles = self._style_mgr.get_all(DockStyleCategory.SPLITTER)

        self._c_handle = styles.get("handle_color", QColor(45, 45, 45))
        self._c_hover = styles.get("handle_hover_color", QColor(0, 122, 204))
        self._handle_width = styles.get("handle_width", 2)
        self._total_width = styles.get("total_width", 6)
        self._handle_margin = styles.get("handle_margin", 4)  # <--- Load the margin

        self._invalidate_size_hint()
        self.update()

    def _invalidate_size_hint(self) -> None:
        """Drop the cached hint; the next ``sizeHint()`` recomputes it."""
        self._hint = None

    def changeEvent(self, event: QEvent):
        """A restyle or a font change can move the base hint the style gives."""
        kind = event.type()
        if kind is _EV_STYLE_CHANGE or kind is _EV_FONT_CHANGE:
            self._invalidate_size_hint()
        super().changeEvent(event)

    def enterEvent(self, event: QEvent):
        """Triggered when the mouse hovers over the resize handle."""
        self._is_hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent):
        """Triggered when the mouse leaves the resize handle."""
        self._is_hovered = False
        self.update()
        super().leaveEvent(event)

    def sizeHint(self) -> QSize:
        """Sets the physical layout width of the splitter.

        ``QSplitterHandle.sizeHint`` asks the style what a handle is -- two
        virtual calls that come back into Python, each building its enum
        argument -- and Qt asks every handle for it on every layout pass: 48k
        calls in one 100-frame resize of the benchmark's 12-panel layout, and
        the profile charged ~0.95 s to them.

        The answer only changes with the orientation, the theme's
        ``total_width``, or something the style reports (its
        ``PM_SplitterWidth``/``CT_Splitter`` answers, a restyle, a font
        change).  Those last ones all arrive through ``refresh_style`` and
        ``changeEvent``, which drop the cache; the first two are part of the
        key.  A fresh ``QSize`` goes back on every call, so a caller cannot
        mutate the cached one.
        """
        orientation = self.orientation()
        width = self._total_width
        hint = self._hint
        if (hint is not None and orientation is self._hint_orientation
                and width == self._hint_width):
            return QSize(hint)
        hint = super().sizeHint()
        if orientation is _HORIZONTAL:
            hint.setWidth(width)
        else:
            hint.setHeight(width)
        self._hint = hint
        self._hint_orientation = orientation
        self._hint_width = width
        return QSize(hint)

    def paintEvent(self, event):
        """Paints a themed rounded-cap handle centered within a wider gap."""
        painter = QPainter(self)
        painter.setRenderHint(_AA)

        is_hovered = self._is_hovered
        if DockSplitterHandle.active_drag_handles:
            try:
                if self in DockSplitterHandle.active_drag_handles:
                    is_hovered = True
                elif self._shares_window_with_active_drag():
                    # A junction drag is running here: only the co-dragged
                    # handles look active.  Handles in *other* windows keep
                    # their own hover state — active_drag_handles is class
                    # level, so it is shared across every DockManager in the
                    # process.
                    is_hovered = False
            except RuntimeError:
                pass  # deleted handle lingering in the shared set

        color = self._c_hover if is_hovered else self._c_handle
        painter.setBrush(color)
        painter.setPen(_NO_PEN)

        full_rect = self.rect()
        radius = self._handle_width / 2
        m = self._handle_margin

        if self.orientation() is _HORIZONTAL:
            # Center horizontally, apply margin to top/bottom
            offset = (full_rect.width() - self._handle_width) // 2
            draw_rect = full_rect.adjusted(offset, m,
                                           -(full_rect.width() - self._handle_width - offset),
                                           -m)
        else:
            # Center vertically, apply margin to left/right
            offset = (full_rect.height() - self._handle_width) // 2
            draw_rect = full_rect.adjusted(m, offset,
                                           -m,
                                           -(full_rect.height() - self._handle_width - offset))

        painter.drawRoundedRect(draw_rect, radius, radius)


class DockSplitter(QSplitter):
    """
    The core layout divider for the docking framework.
    Manages nested child visibility and spawns customized, theme-aware handles.
    """
    def __init__(self, orientation: Qt.Orientation = Qt.Orientation.Horizontal,
                 parent: Optional[QWidget] = None):
        super().__init__(orientation, parent)
        self.setProperty("dock_splitter", True)

    def createHandle(self) -> QSplitterHandle:
        """Overrides default handle creation to inject our themed handle."""
        return DockSplitterHandle(self.orientation(), self)

    def setHandleWidth(self, width: int) -> None:
        """Keep the handles' cached ``sizeHint`` in step with the-style width.

        ``QSplitterHandle.sizeHint`` starts from the splitter's handle width,
        so a change here invalidates every handle's cache.
        """
        super().setHandleWidth(width)
        for index in range(self.count()):
            handle = self.handle(index)
            if isinstance(handle, DockSplitterHandle):
                handle._invalidate_size_hint()

    def has_visible_content(self) -> bool:
        """
        Recursively checks if this splitter contains any actually visible widgets.
        Used by the utility functions to dynamically hide empty layout branches.
        """
        for i in range(self.count()):
            widget = self.widget(i)
            if widget and not widget.isHidden():
                # If the child is also a DockSplitter, we must check it recursively
                if isinstance(widget, DockSplitter):
                    if widget.has_visible_content():
                        return True
                else:
                    return True
        return False
