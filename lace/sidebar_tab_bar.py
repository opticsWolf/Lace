# -*- coding: utf-8 -*-
# Lace: Advanced PySide6 Docking System
# Copyright (c) 2026 opticsWolf
#
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of Lace.
# Licensed under the Apache License, Version 2.0.


import warnings
from typing import TYPE_CHECKING, Dict, List, Optional

import shiboken6
from PySide6.QtCore import Qt, Signal, QPoint, QEvent, QPropertyAnimation, QSize, QTimer, QRectF
from PySide6.QtGui import (QAction, QColor, QCursor, QMouseEvent, QPainter, QPen,
                           QPalette, QPainterPath)
from PySide6.QtWidgets import QFrame, QVBoxLayout, QSizePolicy, QLabel, QMenu, QWidget, QToolButton, QScrollArea

from lace.enums import DockWidgetArea, DockWidgetFeature
from lace.sidebar_tab import VerticalTabButton
from lace.dock_menu import MenuSection, MenuContext, build_dock_context_menu, dispatch_dock_context_menu
from lace.dock_styled import DockStyled
from lace.dock_theme import DockStyleCategory

if TYPE_CHECKING:
    from lace.dock_widget import DockWidget

class _DropLine(QWidget):
    """Thin drop-position line, painted (robust against the scroll container's
    ``background: transparent`` stylesheet, which would defeat a palette fill)."""
    def __init__(self, color: QColor, parent: QWidget = None):
        super().__init__(parent)
        self._color = color

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), self._color)
        p.end()


class _CounterBadge(QLabel):
    """Overflow "+N" counter with a painted rounded background (no hex QSS).

    The rounded fill is painted; the digit is drawn by ``QLabel`` in the
    palette ``WindowText`` colour.  Replaces the old ``border-radius`` stylesheet.
    """
    _MARGIN = 2.0  # matches the old QSS margin:2px inset

    def __init__(self, text: str = "", parent: QWidget = None):
        super().__init__(text, parent)
        self._bg: Optional[QColor] = None
        self._radius = 4.0

    def set_badge(self, bg: Optional[QColor], text_color: Optional[QColor], radius: float):
        self._bg = bg
        self._radius = max(0.0, radius)
        if text_color is not None:
            pal = self.palette()
            pal.setColor(QPalette.WindowText, text_color)
            self.setPalette(pal)
        self.update()

    def paintEvent(self, event):
        if self._bg is not None and self._bg.alpha() > 0:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            rect = QRectF(self.rect()).adjusted(self._MARGIN, self._MARGIN,
                                                -self._MARGIN, -self._MARGIN)
            path = QPainterPath()
            path.addRoundedRect(rect, self._radius, self._radius)
            p.fillPath(path, self._bg)
            p.end()
        super().paintEvent(event)   # draws the digit in the palette colour


class _WindowResizeGrip(QWidget):
    """Transparent strip on the sidebar's window-facing edge.

    The sidebar tab bar runs along the window edge. Without this grip a press
    in the outer few pixels lands on the bar (or one of its tab buttons),
    whose mouse handling consumes it, so the window cannot be resized from
    that edge. The grip sits above the bar's contents, answers the outer edge
    itself, and hands the gesture to the window manager via
    ``QWindow.startSystemResize()``.
    """

    #: Width/height of the clickable strip, in pixels.
    THICKNESS = 3
    #: How close to the client edge counts as that edge. Slightly wider than
    #: THICKNESS so a press on the grip always resolves to at least one edge.
    EDGE_MARGIN = 8

    def __init__(self, bar: 'SideTabBar', area: DockWidgetArea):
        super().__init__(bar)
        self._bar = bar
        self._area = area
        self.setObjectName("sidebarResizeGrip")
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.setFocusPolicy(Qt.NoFocus)
        self._position()

    def _position(self) -> None:
        if self._bar is None:
            return
        w = self._bar.width()
        h = self._bar.height()
        t = self.THICKNESS
        if self._area == DockWidgetArea.left:
            self.setGeometry(0, 0, t, h)
        elif self._area == DockWidgetArea.right:
            self.setGeometry(w - t, 0, t, h)
        elif self._area == DockWidgetArea.bottom:
            self.setGeometry(0, h - t, w, t)
        elif self._area == DockWidgetArea.top:
            self.setGeometry(0, 0, w, t)
        else:
            self.hide()
            return
        self.show()
        self.raise_()

    def _edges_for(self, global_pos: QPoint) -> Qt.Edge:
        win = self.window()
        if win is None:
            return Qt.Edge(0)
        origin = win.mapToGlobal(QPoint(0, 0))
        w, h = win.width(), win.height()
        gx, gy = global_pos.x(), global_pos.y()
        edges = Qt.Edge(0)
        if gx - origin.x() <= self.EDGE_MARGIN:
            edges |= Qt.Edge.LeftEdge
        if origin.x() + w - gx <= self.EDGE_MARGIN:
            edges |= Qt.Edge.RightEdge
        if gy - origin.y() <= self.EDGE_MARGIN:
            edges |= Qt.Edge.TopEdge
        if origin.y() + h - gy <= self.EDGE_MARGIN:
            edges |= Qt.Edge.BottomEdge
        return edges

    @staticmethod
    def _cursor_for(edges: Qt.Edge) -> Qt.CursorShape:
        left = bool(edges & Qt.Edge.LeftEdge)
        right = bool(edges & Qt.Edge.RightEdge)
        top = bool(edges & Qt.Edge.TopEdge)
        bottom = bool(edges & Qt.Edge.BottomEdge)
        if (left and top) or (right and bottom):
            return Qt.SizeFDiagCursor
        if (right and top) or (left and bottom):
            return Qt.SizeBDiagCursor
        if left or right:
            return Qt.SizeHorCursor
        if top or bottom:
            return Qt.SizeVerCursor
        return Qt.ArrowCursor

    def _update_cursor(self, global_pos: QPoint) -> None:
        self.setCursor(self._cursor_for(self._edges_for(global_pos)))

    def enterEvent(self, event) -> None:
        self._update_cursor(QCursor.pos())
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.unsetCursor()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._update_cursor(event.globalPosition().toPoint())
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        win = self.window()
        if win is None or win.isMaximized() or win.isFullScreen():
            event.ignore()
            return
        edges = self._edges_for(event.globalPosition().toPoint())
        if not edges:
            event.ignore()
            return
        handle = win.windowHandle()
        if handle is None:
            event.ignore()
            return
        try:
            started = handle.startSystemResize(edges)
        except (RuntimeError, TypeError):
            started = False
        if started:
            event.accept()
        else:
            event.ignore()


class SideTabBar(QFrame, DockStyled):
    """Advanced sidebar with drag-drop reordering, drop zones, unified menus, and overflow scrolling."""
    STYLE_CATEGORIES = (DockStyleCategory.SIDEBAR,)
    
    # Generate Tab List, Detach/Reattach, Close, and Close Others automatically
    _menu_sections = (MenuSection.TAB_LIST | MenuSection.PIN | 
                      MenuSection.DETACH | MenuSection.CLOSE | 
                      MenuSection.CLOSE_OTHERS)
    _menu_close_label = "Close"
    
    tab_hover_enter = Signal(object)
    tab_hover_leave = Signal(object)
    tab_clicked = Signal(object)
    tab_drag_started = Signal(object)
    tab_moved = Signal(object, int)  # button, new_index
    sidebar_activated = Signal()
    
    def __init__(self, area: DockWidgetArea, parent: QWidget = None, width: int = 48):
        super().__init__(parent)
        self._area = area
        self._sidebar_width = width
        self._buttons: List[VerticalTabButton] = []
        self._widget_map: Dict['DockWidget', VerticalTabButton] = {}
        self._drop_indicator: Optional[QLabel] = None
        self._context_menu_widget: Optional['DockWidget'] = None
        self._dock_manager = None

        # Container chrome painted in paintEvent (no hex QSS on the frame itself).
        self._bg_color: Optional[QColor] = None
        self._border_color: Optional[QColor] = None
        self._border_w: float = 0.0

        self.setObjectName("sideTabBar")
        self.setProperty("area", area.name)
        
        # --- 1. Main Outer Layout ---
        self._main_layout = QVBoxLayout()
        self._main_layout.setContentsMargins(0, 0, 0, 0)
        self._main_layout.setSpacing(0)
        self.setLayout(self._main_layout)

        # --- 2. Overflow Scroll Controls ---
        self._scroll_prev_btn = QToolButton()
        self._scroll_prev_btn.setAutoRaise(True)
        self._scroll_next_btn = QToolButton()
        self._scroll_next_btn.setAutoRaise(True)
        
        # --- 3. Total Items Counter ---
        self._counter_lbl = _CounterBadge("0")
        self._counter_lbl.setAlignment(Qt.AlignCenter)

        self._scroll_prev_btn.setArrowType(Qt.UpArrow)
        self._scroll_next_btn.setArrowType(Qt.DownArrow)
        self._scroll_prev_btn.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._scroll_next_btn.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._counter_lbl.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self._scroll_prev_btn.setFixedHeight(16)
        self._scroll_next_btn.setFixedHeight(16)
            
        self._scroll_prev_btn.clicked.connect(lambda: self._scroll_by(-40))
        self._scroll_next_btn.clicked.connect(lambda: self._scroll_by(40))

        # --- 4. Inner Scroll Area (Transparent) ---
        self._scroll_area = QScrollArea()
        self._scroll_area.setFrameShape(QFrame.NoFrame)
        self._scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll_area.setWidgetResizable(True)
        self._scroll_area.setStyleSheet("background: transparent;")
        
        self._scroll_area.setSizeAdjustPolicy(QScrollArea.AdjustToContents)
        
        self._scroll_container = QWidget()
        self._scroll_container.setObjectName("sideTabBarScrollContainer")
        self._scroll_container.setStyleSheet("background: transparent;")
        
        self._scroll_container.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Expanding)
        self._scroll_area.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Expanding)
        
        self._layout = QVBoxLayout()
        self._layout.setContentsMargins(2, 4, 2, 4)
        #self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(2)
        #self._layout.setSpacing(0)
        self._layout.addStretch(1)
        
        self._scroll_container.setLayout(self._layout)
        self._scroll_area.setWidget(self._scroll_container)
        
        # --- Assemble Main Layout ---
        self._main_layout.addWidget(self._scroll_prev_btn)
        self._main_layout.addWidget(self._scroll_area, 1)
        self._main_layout.addWidget(self._scroll_next_btn)
        self._main_layout.addWidget(self._counter_lbl)
        
        self._scroll_prev_btn.hide()
        self._scroll_next_btn.hide()
        self._counter_lbl.hide()
        
        # FIX: Setting the side tab bar to "Fixed" on the minor axis turns it into a rigid
        # bar. This prevents dock splitters from manually inflating its width.
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self.setFixedWidth(self._sidebar_width)
        
        # Accept drops
        self.setAcceptDrops(True)

        # Shows the bar once the layout has placed it (see add_tab). Parented
        # to the bar, so it dies with it instead of firing on a deleted bar.
        self._show_timer = QTimer(self)
        self._show_timer.setSingleShot(True)
        self._show_timer.setInterval(0)
        self._show_timer.timeout.connect(self._show_if_any_tab)

        # --- Style Manager Integration ---
        self._drop_indicator_color = QColor("#007acc")
        self._init_dock_style()

        # Keep the window's outer edge resizable even though this bar and its
        # tabs sit directly on it.
        self._resize_grip = _WindowResizeGrip(self, area)

        self.hide()

    @property
    def area(self) -> DockWidgetArea:
        return self._area

    # ── Scroll & Overflow Engine ──────────────────────────────────────────

    def _update_scroll_visibility(self):
        """Show/hide shift buttons and the counter badge based on window compression."""
        if not self._buttons:
            self._scroll_prev_btn.hide()
            self._scroll_next_btn.hide()
            self._counter_lbl.hide()
            return

        self._counter_lbl.setText(str(self.count()))

        # Determine required size vs actual physical allowance
        required = self._scroll_container.minimumSizeHint().height()
        available = self.height()

        needs_scroll = required > available
        
        self._scroll_prev_btn.setVisible(needs_scroll)
        self._scroll_next_btn.setVisible(needs_scroll)
        self._counter_lbl.setVisible(needs_scroll)

    def _scroll_by(self, delta: int):
        scrollbar = self._scroll_area.verticalScrollBar()
        scrollbar.setValue(scrollbar.value() + delta)

    def wheelEvent(self, event):
        """Allow smooth mouse wheel scrolling over the sidebar tabs."""
        scrollbar = self._scroll_area.verticalScrollBar()
        if scrollbar.maximum() <= scrollbar.minimum():
            event.ignore()
            return
        pixel = event.pixelDelta()
        if not pixel.isNull() and pixel.y():
            scrollbar.setValue(scrollbar.value() - int(pixel.y()))
        else:
            delta = event.angleDelta().y()
            self._scroll_by(-40 if delta > 0 else 40)
        event.accept()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        grip = getattr(self, '_resize_grip', None)
        if grip is not None:
            grip._position()
        self._update_scroll_visibility()

    # ── MenuActionTarget & Menu Builder ───────────────────────────────────
    # count() / current_index() / is_tab_open() / tab() live further down: an
    # unreachable first copy of each used to sit here, shadowed by the
    # bounds-checked versions below.

    def _gather_menu_context(self, tab_bar=None) -> MenuContext:
        widget = self._context_menu_widget
        count = self.count()
        is_closable = bool(widget and (widget.features() & DockWidgetFeature.closable))
        is_floatable = bool(widget and (widget.features() & DockWidgetFeature.floatable))
        is_pinnable = bool(widget and (widget.features() & DockWidgetFeature.pinnable))

        other_closable = sum(
            1 for btn in self._buttons
            if (dw := btn.dock_widget()) and dw != widget and (dw.features() & DockWidgetFeature.closable) and not btn.isHidden()
        )

        return MenuContext(
            widget_type="SideTabBar",
            sections=self._menu_sections,
            category=DockStyleCategory.SIDEBAR,
            widget=widget,
            tab_bar=tab_bar or self,
            count=count,
            is_closable=is_closable,
            is_floatable=is_floatable,
            is_pinnable=is_pinnable,
            is_pinned=True,
            is_floating=False,
            has_sidebars=True,
            show_close_others=(other_closable > 0),
            label_overrides={
                "close": "Close",
            }
        )

    def build_dock_menu(self, menu: QMenu, tab_bar=None) -> None:
        context = self._gather_menu_context(tab_bar)
        build_dock_context_menu(context, menu)

    def dispatch_dock_action(self, action: QAction) -> None:
        dispatch_dock_context_menu(action, self, fallback_widget_type="SideTabBar")

    # ── MenuActionTarget Protocol Implementation ──────────────────────────
    def menu_target_widget(self) -> Optional['DockWidget']:
        return self._context_menu_widget

    def menu_switch_tab_target(self, index: int) -> None:
        if 0 <= index < len(self._buttons):
            self.tab_clicked.emit(self._buttons[index])

    def menu_pin_target(self) -> None:
        pass

    def menu_pin_all_target(self) -> None:
        pass

    def menu_unpin_target(self) -> None:
        widget = self.menu_target_widget()
        if widget and (widget.features() & DockWidgetFeature.pinnable):
            manager = self._find_manager()
            if manager and hasattr(manager, 'sidebar_manager'):
                manager.sidebar_manager.unpin_widget(widget)

    def menu_float_target(self) -> None:
        widget = self.menu_target_widget()
        if widget and (widget.features() & DockWidgetFeature.floatable):
            manager = self._find_manager()
            if manager and hasattr(manager, 'sidebar_manager'):
                manager.sidebar_manager.unpin_widget_floating(widget)

    def menu_close_target(self) -> None:
        widget = self.menu_target_widget()
        if widget:
            self._close_dock_widget(widget)

    def menu_close_others_target(self) -> None:
        widget = self.menu_target_widget()
        if widget:
            btn = self.button_for(widget)
            if btn:
                self._close_others(btn)

    # ─────────────────────────────────────────────────────────────────────

    def add_tab(self, dock_widget: 'DockWidget', visible: bool = True) -> VerticalTabButton:
        """The tab for *dock_widget*, made if it has none yet.

        With *visible* False the tab starts hidden, as for a closed dock.
        """
        existing = self._widget_map.get(dock_widget)
        if existing is not None:
            return existing
        icon = dock_widget.icon() if hasattr(dock_widget, 'icon') else None
        
        btn = VerticalTabButton(
            dock_widget.windowTitle(), icon, parent=self._scroll_container
        )
        # The name, not just the QIcon: it lets the tab re-render the icon in
        # its own text colour, so it tracks the theme like the label does.
        name = (dock_widget.custom_icon_name() or dock_widget.default_icon_name()
                if hasattr(dock_widget, 'default_icon_name') else None)
        if name:
            btn.set_icon_name(name)
        btn.set_area(self._area)
        btn.set_dock_widget(dock_widget)
        btn.setAttribute(Qt.WA_Hover, True)
        btn.installEventFilter(self)
        btn.clicked.connect(lambda checked, b=btn: self.tab_clicked.emit(b))
        btn.drag_started.connect(lambda b=btn: self.tab_drag_started.emit(b))
        btn.context_menu_requested.connect(self._on_tab_context_menu)
        btn.close_requested.connect(lambda b=btn: self._close_tab_button(b))
        
        try:
            dock_widget.view_toggled.connect(self._on_widget_view_toggled, Qt.UniqueConnection)
        except (RuntimeError, TypeError):
            pass
        
        # FIX: Start the button HIDDEN so it doesn't flash at (0,0)
        btn.hide()
        self._layout.insertWidget(self._layout.count() - 1, btn)
        self._buttons.append(btn)
        self._widget_map[dock_widget] = btn
        
        if visible:
            # FIX: Only show the sidebar if we are not in the middle of a startup
            if not self.isVisible() and self.parentWidget() and self.parentWidget().isVisible():
                self.show()

            # FIX: Defer showing the sidebar until the layout engine has positioned it.
            # This prevents the "ghost" rendering at (0,0) during app startup.
            if not self.isVisible():
                self._show_timer.start()
            
        target_size = self._get_button_max_size(btn)
        
        # FIX: Initialize the expanding axis fully open so the button slides natively along 1 axis.
        btn.setMaximumSize(16777215, 0)
        
        anim = QPropertyAnimation(btn, b"maximumSize", self) 
        anim.setDuration(100)
        anim.setEndValue(target_size)
        anim.finished.connect(self._update_scroll_visibility)
        anim.finished.connect(self.updateGeometry) 
        # FIX: Show the button only when the animation starts
        if visible:
            btn.show()
        anim.start()

        self._update_scroll_visibility()
        self.updateGeometry()
        return btn

    def _show_if_any_tab(self):
        # Deferred: by now the tab may have been removed or hidden again, or
        # its button deleted along with the window.
        if any(shiboken6.isValid(b) and not b.isHidden() for b in self._buttons):
            self.show()
    
    def _get_button_max_size(self, btn: VerticalTabButton) -> QSize:
        """Allow sufficient space based on the button's own text content hint."""
        hint = btn.sizeHint()
        return QSize(16777215, max(40, hint.height() + 10))
    
    def remove_tab(self, dock_widget: 'DockWidget', disconnect: bool = True):
        """Drop *dock_widget*'s tab. *disconnect* False leaves the dock's
        signals alone, for a dock that is being destroyed."""
        if disconnect:
            try:
                dock_widget.view_toggled.disconnect(self._on_widget_view_toggled)
            except (RuntimeError, TypeError, SystemError):
                pass

        btn = self._widget_map.pop(dock_widget, None)
        if btn is None:
            return
        
        btn.removeEventFilter(self)
        btn.set_dock_widget(None)
        self._layout.removeWidget(btn)
        self._buttons.remove(btn)
        
        # FIX: Collapse naturally along the major axis without violently squeezing the width.
        anim = QPropertyAnimation(btn, b"maximumSize", self)
        anim.setDuration(100)
        anim.setEndValue(QSize(16777215, 0))
            
        anim.finished.connect(btn.deleteLater)
        anim.finished.connect(self._update_scroll_visibility)
        anim.finished.connect(self.updateGeometry) 
        anim.start()
        
        self._update_scroll_visibility()
        if not any(not b.isHidden() for b in self._buttons):
            self.hide()
    
    def _unpin_tab(self, button: VerticalTabButton):
        """Unpin specific tab (move to main area without closing)."""
        dock_widget = button.dock_widget()
        if dock_widget and (dock_widget.features() & DockWidgetFeature.pinnable):
            manager = self._find_manager()
            if manager and hasattr(manager, 'sidebar_manager'):
                manager.sidebar_manager.unpin_widget(dock_widget) # FIX: Added .sidebar_manager
    
    # In sidebar_tab_bar.py
    def _on_tab_context_menu(self, button: VerticalTabButton, global_pos: QPoint):
        """Show the unified context menu for the tab under *pos*."""
        # Store the widget context so the mixin knows which widget to act on
        self._context_menu_widget = button.dock_widget()
        if not self._context_menu_widget:
            return

        menu = QMenu(self)
        
        # Use the Mixin to build the menu. 
        # Since _menu_is_pinned() returns True, "Unpin from Sidebar" 
        # will appear in its natural order automatically.
        self.build_dock_menu(menu, self)
        
        # Route actions (Close, Float, Unpin) to their handlers
        menu.triggered.connect(self.dispatch_dock_action)
        
        menu.exec(global_pos)
    
    def _on_widget_view_toggled(self, visible: bool, dock_widget: Optional['DockWidget'] = None):
        if dock_widget is None or not hasattr(dock_widget, 'features'):
            dock_widget = self.sender()
        btn = self._widget_map.get(dock_widget)
        if btn is None:
            return
        btn.setVisible(visible)
        self._update_scroll_visibility()
        any_visible = any(not b.isHidden() for b in self._buttons)
        self.setVisible(any_visible)
        if not visible:
            manager = self._find_manager()
            if manager and hasattr(manager, 'sidebar_manager'):
                if manager.sidebar_manager._overlay.isVisible() and dock_widget in manager.sidebar_manager._overlay._current_widgets:
                    manager.sidebar_manager.close_overlay()

    def _close_dock_widget(self, dock_widget: 'DockWidget'):
        """Safely closes the dock widget without unpinning it from the sidebar."""
        if not (dock_widget.features() & DockWidgetFeature.closable):
            return
        dock_widget.toggle_view(False)

    def _close_tab_button(self, button: VerticalTabButton):
        dock_widget = button.dock_widget()
        if dock_widget:
            self._close_dock_widget(dock_widget)
    
    def _close_others(self, keep_button: VerticalTabButton):
        keep_widget = keep_button.dock_widget()
        for btn in list(self._buttons):
            dw = btn.dock_widget()
            if dw and dw != keep_widget and (dw.features() & DockWidgetFeature.closable) and not btn.isHidden():
                self._close_dock_widget(dw)
    
    def _close_all(self):
        for btn in list(self._buttons):
            dw = btn.dock_widget()
            if dw and (dw.features() & DockWidgetFeature.closable) and not btn.isHidden():
                self._close_dock_widget(dw)
    
    def _move_to_area(self, dock_widget: 'DockWidget', area: DockWidgetArea):
        manager = self._find_manager()
        if manager and hasattr(manager, 'sidebar_manager'):
            # FIX: Route through sidebar_manager
            manager.sidebar_manager.move_widget_to_area(dock_widget, area)
    
    def uncheck_all(self):
        for btn in self._buttons:
            btn.setChecked(False)
    
    def button_for(self, dock_widget: 'DockWidget') -> Optional[VerticalTabButton]:
        return self._widget_map.get(dock_widget)
    
    def tab_count(self) -> int:
        """Deprecated alias for :meth:`count`."""
        warnings.warn(
            "SideTabBar.tab_count() is deprecated and will be removed; "
            "use count().",
            DeprecationWarning, stacklevel=2)
        return self.count()

    def count(self) -> int:
        return len(self._buttons)

    def current_index(self) -> int:
        for i, btn in enumerate(self._buttons):
            if btn.isChecked():
                return i
        return 0 if self._buttons else -1

    def is_tab_open(self, index: int) -> bool:
        if 0 <= index < len(self._buttons):
            return not self._buttons[index].isHidden()
        return False

    def tab(self, index: int) -> Optional[VerticalTabButton]:
        return self._buttons[index] if 0 <= index < len(self._buttons) else None
    
    def dock_manager(self):
        return self._find_manager()

    def _find_manager(self):
        if getattr(self, '_dock_manager', None):
            return self._dock_manager
        if self._context_menu_widget and hasattr(self._context_menu_widget, 'dock_manager'):
            return self._context_menu_widget.dock_manager()
        for btn in self._buttons:
            dw = btn.dock_widget()
            if dw and hasattr(dw, 'dock_manager'):
                return dw.dock_manager()
        w = self.parent()
        while w:
            if hasattr(w, 'sidebar_manager') or hasattr(w, 'dock_manager'):
                return w if hasattr(w, 'sidebar_manager') else w.dock_manager()
            w = w.parent()
        return None
    
    def eventFilter(self, obj, event):
        if isinstance(obj, VerticalTabButton):
            kind = event.type()
            if kind is QEvent.Type.Wheel:
                # QToolButton does not bubble the wheel reliably on every
                # platform; forward it so a tab behaves like the strip.
                self.wheelEvent(event)
                return event.isAccepted()
            if kind is QEvent.Type.HoverEnter:
                self.tab_hover_enter.emit(obj)
                self.sidebar_activated.emit()
            elif kind is QEvent.Type.HoverLeave:
                self.tab_hover_leave.emit(obj)
        return super().eventFilter(obj, event)
    
    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat("application/x-dockwidget"):
            event.acceptProposedAction()
            self._show_drop_indicator()
    
    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat("application/x-dockwidget"):
            event.acceptProposedAction()
            self._update_drop_indicator(event.position().toPoint())
    
    def dragLeaveEvent(self, event):
        self._hide_drop_indicator()
    
    def dropEvent(self, event):
        self._hide_drop_indicator()
        if event.mimeData().hasFormat("application/x-dockwidget"):
            pass
    
    def _show_drop_indicator(self):
        # Attach drop indicator directly to the inner scroll container
        self._drop_indicator = _DropLine(self._drop_indicator_color, self._scroll_container)
        self._drop_indicator.setFixedSize(3, 30)
        self._drop_indicator.show()
    
    def _update_drop_indicator(self, pos: QPoint):
        if self._drop_indicator:
            # Map outer position to correctly account for scroll offsets
            mapped_pos = self._scroll_container.mapFrom(self, pos)
            self._drop_indicator.setFixedSize(3, 30)
            self._drop_indicator.move(0, mapped_pos.y())
    
    def _hide_drop_indicator(self):
        if self._drop_indicator:
            self._drop_indicator.deleteLater()
            self._drop_indicator = None

    # --- Style Manager ---

    def refresh_style(self):
        """Apply SIDEBAR styles to the tab bar container and its decorations."""
        s = self._style_mgr.get_all(DockStyleCategory.SIDEBAR)

        # Container background + border are painted (see paintEvent). The border
        # width is mirrored into the outer layout margin so it reserves the same
        # 1px content inset the old QSS `border` did — content must not shift.
        self._bg_color = s.get("bg_color")
        # paintEvent fills the whole rect with this one colour (no rounded
        # corners, no translucency), so Qt may skip painting whatever is
        # behind the bar.  Tied to the colour actually being opaque: a theme
        # with a translucent bar has to composite, so the hint goes back off.
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent,
                           self._bg_color is not None
                           and self._bg_color.alpha() == 255)
        self._border_color = s.get("border_color")
        self._border_w = s.get("border_width", 1.0)
        reserve = round(self._border_w)
        self._main_layout.setContentsMargins(reserve, reserve, reserve, reserve)
        self.update()

        # Keep scroll internals transparent
        self._scroll_area.setStyleSheet("background: transparent;")
        self._scroll_container.setStyleSheet("background: transparent;")

        # Sidebar width
        width = s.get("width", 42)
        self._sidebar_width = width
        self.setFixedWidth(width)

        # Layout padding and spacing
        pad = s.get("padding", 0)
        self._layout.setContentsMargins(pad, pad, pad, pad + 2)
        self._layout.setSpacing(s.get("tab_margin", 2))

        # Counter badge (painted rounded bg + palette text — see _CounterBadge).
        counter_bg = s.get("tab_bg_hover_start")
        counter_text = s.get("tab_text_normal")
        badge_radius = s.get("badge_radius", 6)
        badge_font = s.get("badge_font_family", "Segoe UI")
        badge_size = s.get("badge_font_size", 8)

        font = self._counter_lbl.font()
        font.setFamily(badge_font)
        font.setPixelSize(badge_size + 2)   # old QSS used px, not pt
        font.setBold(True)
        self._counter_lbl.setContentsMargins(2, 2, 2, 2)   # old QSS padding:2px
        self._counter_lbl.setFont(font)
        self._counter_lbl.set_badge(counter_bg, counter_text, badge_radius - 2)

        # Drop indicator color
        ind = s.get("indicator_color")
        if ind:
            self._drop_indicator_color = ind

    def paintEvent(self, event):
        # Painted container chrome replaces the old `QFrame#sideTabBar` hex QSS.
        bg = self._bg_color
        if bg is not None and bg.alpha() > 0:
            p = QPainter(self)
            p.fillRect(self.rect(), bg)
            bc = self._border_color
            bw = self._border_w
            if bc is not None and bc.alpha() > 0 and bw > 0:
                inset = bw / 2.0
                p.setPen(QPen(bc, bw))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(QRectF(self.rect()).adjusted(inset, inset, -inset, -inset))
            p.end()
        super().paintEvent(event)

