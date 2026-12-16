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


from typing import TYPE_CHECKING, Optional
import logging

import shiboken6

from PySide6.QtCore import QMargins, QPoint, QPointF, Qt, QTimer, Signal, QSize, QRectF
from PySide6.QtGui import QAction, QColor, QCursor, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractButton, QBoxLayout, QFrame, QMenu, QSizePolicy,
                               QToolButton, QWidget)

from lace.enums import DockFlags, DragState, DockWidgetFeature, TitleBarButton, DockWidgetArea, WidgetState
from lace.util import start_drag_distance
from lace.dock_chrome import (style_title_bar_buttons, ChromeToolButton,
                              resolve_title_bar_border_color,
                              resolve_title_bar_bottom_rule)
from lace.dock_paint import chrome_content_margin, top_rounded_path
from lace.dock_styled import DockStyled
from lace.dock_style_manager import get_dock_style_manager
from lace.dock_theme import DEFAULT_ICON_SIZE, DockStyleCategory
from lace.dock_menu import (
    MenuSection, dock_icon, MenuContext, build_dock_context_menu,
    dispatch_dock_context_menu, menu_default_pin, menu_default_unpin,
    menu_default_pin_all, menu_default_reattach
)

if TYPE_CHECKING:
    from lace import DockAreaWidget, DockAreaTabBar, DockManager
    from lace.floating_dock_container import FloatingDockContainer

logger = logging.getLogger(__name__)


class _ActiveEdge(QWidget):
    """The accent strip along the top of a focused dock area's title bar.

    A child laid over the whole bar rather than painted by the bar itself:
    the tabs fill their own backgrounds on top of the bar's, and would hide
    the strip wherever they sit. Transparent to the mouse, so it never takes
    a click or a drag from the tabs underneath.
    """

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._color: Optional[QColor] = None
        self._width = 0.0
        self._radius = 0.0
        self.hide()

    def set_edge(self, color: Optional[QColor], width: float, radius: float) -> None:
        if (color, width, radius) == (self._color, self._width, self._radius):
            return
        self._color, self._width, self._radius = color, width, radius
        self.update()

    def paintEvent(self, event):
        if self._color is None or self._width <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect())
        # Clipped to the bar's own rounded top, so the strip follows the card.
        strip = QPainterPath()
        strip.addRect(QRectF(rect.left(), rect.top(), rect.width(), self._width))
        p.fillPath(top_rounded_path(rect, self._radius).intersected(strip), self._color)


class DockAreaTitleBar(QFrame, DockStyled):
    STYLE_CATEGORIES = (DockStyleCategory.TITLE_BAR, DockStyleCategory.CORE,
                        DockStyleCategory.TAB)
    _menu_sections    = MenuSection.TITLE_BAR

    tab_bar_clicked = Signal(int)
    pin_button_clicked = Signal()

    def __init__(self, parent: 'DockAreaWidget'):
        super().__init__(parent)
        self._dock_area = parent
        self.setObjectName("dockAreaTitleBar")

        # Drag properties mirroring dock_widget_tab
        self._drag_state = DragState.inactive
        self._drag_start_mouse_position = QPoint()
        self._floating_widget: Optional['FloatingDockContainer'] = None

        # Flattened private properties
        self._tabs_menu_button: QToolButton = None
        self._undock_button: QToolButton = None
        self._close_button: QToolButton = None
        self._pin_button: QToolButton = None
        self._maximize_button: QToolButton = None
        self._tab_bar: 'DockAreaTabBar' = None
        self._tab_scroll_left: Optional[ChromeToolButton] = None
        self._tab_scroll_right: Optional[ChromeToolButton] = None
        self._tab_scroll_sync_queued = False
        self._syncing_tab_scroll = False
        self._menu_outdated = True
        self._tabs_menu: QMenu = None

        # Painted-chrome state (populated by refresh_style, read by paintEvent).
        self._bg_color: Optional[QColor] = None
        self._top_radius = 0.0
        self._border_width = 0.0
        self._border_bottom = 0.0
        self._border_color: Optional[QColor] = None

        self._top_layout = QBoxLayout(QBoxLayout.LeftToRight)
        self._top_layout.setContentsMargins(0, 0, 0, 0)
        self._top_layout.setSpacing(0)
        self.setLayout(self._top_layout)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        
        self._create_tab_bar()
        self._create_scroll_buttons()
        self._create_buttons()
        # Created last so it stacks above the tabs and buttons.
        self._active_edge = _ActiveEdge(self)
        self._edge_color: Optional[QColor] = None
        self._edge_width = 0.0

        # Right-click anywhere on the title bar opens the unified menu.
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(
            lambda pos: self.show_context_menu(self.mapToGlobal(pos))
        )

        # Style Manager Integration
        self._init_dock_style()
        self._schedule_tab_scroll_sync()

    def __repr__(self):
        return f'<{self.__class__.__name__}>'

    def _create_scroll_buttons(self):
        for attr, key, name, tip, direction in (
                ("_tab_scroll_left", "chevron_left", "tabScrollLeftButton",
                 "Scroll tabs left", -1),
                ("_tab_scroll_right", "chevron_right", "tabScrollRightButton",
                 "Scroll tabs right", 1)):
            button = ChromeToolButton()
            button.setObjectName(name)
            button.setAutoRaise(True)
            button.setToolTip(tip)
            button.setIcon(dock_icon(key, DockStyleCategory.TITLE_BAR,
                                     size=self._button_icon_size()))
            button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
            button.setAutoRepeat(True)
            button.setAutoRepeatDelay(300)
            button.setAutoRepeatInterval(100)
            button.clicked.connect(
                lambda checked=False, d=direction: self._tab_bar.scroll_tabs(d))
            button.hide()
            self._top_layout.addWidget(button, 0)
            setattr(self, attr, button)

    def _create_buttons(self):
        # ── Tabs menu button (always visible) ─────────────────────────
        self._tabs_menu_button = ChromeToolButton()
        self._tabs_menu_button.setObjectName("tabsMenuButton")
        self._tabs_menu_button.setAutoRaise(True)
        self._tabs_menu_button.setPopupMode(QToolButton.InstantPopup)
        # Use dock_icon for proper Normal/Disabled state handling
        self._set_icon(self._tabs_menu_button, dock_icon("tabs_menu", DockStyleCategory.TITLE_BAR, size=self._button_icon_size()))
        self._set_tooltip(self._tabs_menu_button, "Menu")

        self._tabs_menu = QMenu(self._tabs_menu_button)
        self._tabs_menu.setToolTipsVisible(True)
        self._tabs_menu.aboutToShow.connect(self.on_tabs_menu_about_to_show)
        self._tabs_menu_button.setMenu(self._tabs_menu)

        self._tabs_menu_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self._top_layout.addWidget(self._tabs_menu_button, 0)
        self._tabs_menu.triggered.connect(self.on_tabs_menu_action_triggered)
        self._tabs_menu_button.setVisible(
            self._test_config_flag(DockFlags.dock_area_has_tabs_menu_button)
        )

        # ── Pin button ────────────────────────────────────────────────
        self._pin_button = ChromeToolButton()
        self._pin_button.setObjectName("pinButton")
        self._pin_button.setAutoRaise(True)
        self._set_tooltip(self._pin_button, "Pin to Sidebar")
        # Use dock_icon for proper Normal/Disabled state handling
        self._set_icon(self._pin_button, dock_icon("pin", DockStyleCategory.TITLE_BAR, size=self._button_icon_size()))
        self._pin_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self._top_layout.addWidget(self._pin_button, 0)
        self._pin_button.clicked.connect(self.on_pin_button_clicked)
        # Initially hidden; becomes visible when a sidebar is added
        self._pin_button.setVisible(self._menu_has_sidebars())

        # ── Maximize / Restore button ─────────────────────────────────
        self._maximize_button = ChromeToolButton()
        self._maximize_button.setObjectName("maximizeButton")
        self._maximize_button.setAutoRaise(True)
        self._set_tooltip(self._maximize_button, "Maximize")
        self._set_icon(self._maximize_button, dock_icon("maximize", DockStyleCategory.TITLE_BAR, size=self._button_icon_size()))
        self._maximize_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self._top_layout.addWidget(self._maximize_button, 0)
        self._maximize_button.clicked.connect(self.on_maximize_button_clicked)
        self._maximize_button.setVisible(
            self._test_config_flag(DockFlags.dock_area_has_maximize_button)
        )

        # ── Undock (float) button ─────────────────────────────────────
        self._undock_button = ChromeToolButton()
        self._undock_button.setObjectName("undockButton")
        self._undock_button.setAutoRaise(True)
        self._set_tooltip(self._undock_button, "Float")
        # Use dock_icon for proper Normal/Disabled state handling
        self._set_icon(self._undock_button, dock_icon("float", DockStyleCategory.TITLE_BAR, size=self._button_icon_size()))
        self._undock_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        self._top_layout.addWidget(self._undock_button, 0)
        self._undock_button.clicked.connect(self.on_undock_button_clicked)

        # ── Close button ──────────────────────────────────────────────
        self._close_button = ChromeToolButton()
        self._close_button.setObjectName("closeButton")
        self._close_button.setAutoRaise(True)
        # Use dock_icon for proper Normal/Disabled state handling
        self._set_icon(self._close_button, dock_icon("close", DockStyleCategory.TITLE_BAR, size=self._button_icon_size()))

        if self._test_config_flag(DockFlags.dock_area_close_button_closes_tab):
            self._set_tooltip(self._close_button, "Close")
        else:
            self._set_tooltip(self._close_button, "Close Group")

        self._close_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
        # No setIconSize() here: it was set on this one button out of five and
        # overwritten by refresh_style() moments later anyway.
        self._top_layout.addWidget(self._close_button, 0)
        self._close_button.clicked.connect(self.on_close_button_clicked)

    def _create_tab_bar(self):
        from lace.dock_area_tab_bar import DockAreaTabBar
        self._tab_bar = DockAreaTabBar(self._dock_area)
        self._top_layout.addWidget(self._tab_bar)
    
        self._tab_bar.tab_closed.connect(self.mark_tabs_menu_outdated)
        self._tab_bar.tab_opened.connect(self.mark_tabs_menu_outdated)
        self._tab_bar.tab_inserted.connect(self.mark_tabs_menu_outdated)
        self._tab_bar.removing_tab.connect(self.mark_tabs_menu_outdated)
        self._tab_bar.tab_moved.connect(self.mark_tabs_menu_outdated)
        self._tab_bar.current_changed.connect(self.mark_tabs_menu_outdated)
        for signal in (self._tab_bar.tab_inserted, self._tab_bar.tab_closed,
                       self._tab_bar.tab_opened, self._tab_bar.tab_moved,
                       self._tab_bar.current_changed, self._tab_bar.removing_tab):
            signal.connect(self._schedule_tab_scroll_sync)
        scroll_bar = self._tab_bar.horizontalScrollBar()
        scroll_bar.rangeChanged.connect(self._schedule_tab_scroll_sync)
        scroll_bar.valueChanged.connect(self._schedule_tab_scroll_sync)
        
        # --- FIX: Sync to the Area's index signal, not the Tab Bar's! ---
        # Ensures internal layout widget swap is complete before evaluating states.
        self._dock_area.current_changed.connect(self.on_current_tab_changed)
        
        self._tab_bar.tab_bar_clicked.connect(self.tab_bar_clicked)
    
        self._tab_bar.setContextMenuPolicy(Qt.CustomContextMenu)
        self._tab_bar.customContextMenuRequested.connect(
            lambda pos: self.show_context_menu(self._tab_bar.mapToGlobal(pos))
        )

    def dock_manager(self) -> 'DockManager':
        return self._dock_area.dock_manager()

    def _test_config_flag(self, flag: DockFlags) -> bool:
        return flag in self._dock_area.dock_manager().config_flags

    # ── MenuActionTarget & Menu Builder ───────────────────────────────────
    def _menu_dock_widget(self):
        return self._dock_area.current_dock_widget() if self._dock_area else None

    def _menu_is_floating(self) -> bool:
        container = self._dock_area.dock_container() if self._dock_area else None
        return container is not None and container.is_floating()

    def _menu_is_pinned(self) -> bool:
        widget = self._menu_dock_widget()
        if not widget:
            return False
        state = widget.widget_state()
        return state in (WidgetState.pinned_shown, WidgetState.pinned_hidden)

    def _menu_has_sidebars(self) -> bool:
        try:
            return self._dock_area.dock_manager().sidebar_manager.has_sidebars
        except (AttributeError, RuntimeError):
            return False

    def _gather_menu_context(self, tab_bar: Optional['DockAreaTabBar'] = None) -> MenuContext:
        widget = self._menu_dock_widget()
        count = self._dock_area.open_dock_widgets_count() if self._dock_area else 1
        
        if self._test_config_flag(DockFlags.dock_area_close_button_closes_tab):
            is_closable = bool(widget and (widget.features() & DockWidgetFeature.closable))
        else:
            is_closable = bool(self._dock_area and self._dock_area.closable)
            
        is_floatable = bool(self._dock_area and self._dock_area.floatable) and self._test_config_flag(DockFlags.floatable_tabs)
        is_pinnable = bool(widget and (widget.features() & DockWidgetFeature.pinnable)) and self._test_config_flag(DockFlags.pinnable_tabs)
        
        other_closable_areas = 0
        if self._dock_area and (container := self._dock_area.dock_container()):
            for area in container.opened_dock_areas():
                if area != self._dock_area and any((w.features() & DockWidgetFeature.closable) for w in area.opened_dock_widgets()):
                    other_closable_areas += 1
        
        return MenuContext(
            widget_type="DockAreaTitleBar",
            sections=MenuSection.TITLE_BAR,
            category=DockStyleCategory.TITLE_BAR,
            widget=widget,
            area=self._dock_area,
            tab_bar=tab_bar or self._tab_bar,
            count=count,
            is_closable=is_closable,
            is_floatable=is_floatable,
            is_pinnable=is_pinnable,
            is_pinned=self._menu_is_pinned(),
            is_floating=self._menu_is_floating(),
            has_sidebars=self._menu_has_sidebars(),
            show_close_others=(other_closable_areas > 0),
        )

    def build_dock_menu(self, menu: QMenu, tab_bar: Optional['DockAreaTabBar'] = None) -> None:
        context = self._gather_menu_context(tab_bar)
        build_dock_context_menu(context, menu)

    def dispatch_dock_action(self, action: QAction) -> None:
        dispatch_dock_context_menu(action, self, fallback_widget_type="DockAreaTitleBar")

    # ── MenuActionTarget Protocol Implementation ──────────────────────────
    def menu_target_widget(self) -> Optional['DockWidget']:
        return self._menu_dock_widget()

    def menu_switch_tab_target(self, index: int) -> None:
        self._tab_bar.set_current_index(index)
        self.tab_bar_clicked.emit(index)

    def menu_pin_target(self) -> None:
        self._menu_pin_current()

    def menu_unpin_target(self) -> None:
        menu_default_unpin(self._menu_dock_widget(), self._dock_area)

    def menu_pin_all_target(self) -> None:
        menu_default_pin_all(self._dock_area)

    def menu_float_target(self) -> None:
        self.on_undock_button_clicked()

    def menu_dock_target(self) -> None:
        self._menu_reattach()

    def menu_close_target(self) -> None:
        self.on_close_button_clicked()

    def menu_close_others_target(self) -> None:
        if self._dock_area:
            self._dock_area.close_other_areas()

    def menu_maximize_target(self) -> None:
        if self._dock_area:
            self._dock_area.toggle_maximize()

    def _menu_pin_current(self):
        menu_default_pin(self._menu_dock_widget(), self._dock_area)

    def _menu_reattach(self):
        menu_default_reattach(self._dock_area)

    # ── Button state management ───────────────────────────────────────────

    def _button_icon_size(self) -> int:
        """The themed display size for this bar's action-button icons.

        One reader for the token, so dock_icon() renders at exactly the size
        the button displays at — rendering at one size and scaling to another
        is what blurs and thickens a supersampled glyph.
        """
        return get_dock_style_manager().get(
            DockStyleCategory.TITLE_BAR, "button_icon_size", DEFAULT_ICON_SIZE)

    @staticmethod
    def _set_icon(button, icon) -> None:
        """Give *button* ``icon`` only when it is not already wearing it.

        A theme switch re-resolves every title-bar icon, and most themes share
        the same chevrons and close glyph: ``setIcon`` always emits an update
        even for the identical pixmap, which is one repaint per button per
        switch for nothing.  ``QIcon.cacheKey()`` identifies the icon
        including the mode/state pixmaps it was built with.
        """
        if button is None:
            return
        if button.icon().cacheKey() != icon.cacheKey():
            button.setIcon(icon)

    @staticmethod
    def _set_tooltip(button, text: str) -> None:
        """Set *button*'s tool tip only when it changed (a same-string set still
        posts events, and a switch runs this for every button of every area)."""
        if button is not None and button.toolTip() != text:
            button.setToolTip(text)

    def update_button_states(self):
        """Synchronise every title-bar button with themed icons, sizes, and widget features."""
        area = self._dock_area
        if area is None:
            return

        widget = area.current_dock_widget()
        if not widget:
            return

        count = area.open_dock_widgets_count()
        is_floating = self._menu_is_floating()
        is_pinned = self._menu_is_pinned()
        hide_disabled = self._test_config_flag(DockFlags.hide_disabled_title_bar_icons)

        icon_dim = self._button_icon_size()
        icon_size = QSize(icon_dim, icon_dim)

        # Tab-level features (current widget)
        tab_features = widget.features()
        tab_closable = bool(tab_features & DockWidgetFeature.closable)
        tab_floatable = bool(tab_features & DockWidgetFeature.floatable) and self._test_config_flag(DockFlags.floatable_tabs)
        tab_pinnable = bool(tab_features & DockWidgetFeature.pinnable) and self._test_config_flag(DockFlags.pinnable_tabs)

        # Area-level features (aggregated)
        area_features = area.features()
        area_closable = bool(area_features & DockWidgetFeature.closable)
        area_floatable = bool(area_features & DockWidgetFeature.floatable) and self._test_config_flag(DockFlags.floatable_tabs)

        # — Tabs Menu Button —
        # Use dock_icon for proper Normal/Disabled state handling
        self._set_icon(self._tabs_menu_button, dock_icon("tabs_menu", DockStyleCategory.TITLE_BAR, size=self._button_icon_size()))
        self._tabs_menu_button.setIconSize(icon_size)
        self._tabs_menu_button.setVisible(self._test_config_flag(DockFlags.dock_area_has_tabs_menu_button))

        # — Close Button —
        self._set_icon(self._close_button, dock_icon("close", DockStyleCategory.TITLE_BAR, size=self._button_icon_size()))
        self._close_button.setIconSize(icon_size)
        
        closes_tab = self._test_config_flag(DockFlags.dock_area_close_button_closes_tab)
        if closes_tab:
            can_close = tab_closable
            self._set_tooltip(self._close_button, "Close")
        else:
            can_close = area_closable
            self._set_tooltip(self._close_button, "Close Group" if count > 1 else "Close")

        if self._test_config_flag(DockFlags.dock_area_has_close_button):
            # Use tab_closable for both hide and enable logic (responds to active tab)
            show_close = not (hide_disabled and not tab_closable)
            self._close_button.setVisible(show_close)
            self._close_button.setEnabled(tab_closable)
        else:
            self._close_button.setVisible(False)

        # — Undock / Float Button —
        undock_key = "dock" if is_floating else "float"
        self._set_icon(self._undock_button, dock_icon(undock_key, DockStyleCategory.TITLE_BAR, size=self._button_icon_size()))
        self._undock_button.setIconSize(icon_size)
        
        if self._test_config_flag(DockFlags.dock_area_has_undock_button):
            if is_floating:
                self._set_tooltip(self._undock_button, "Dock Group" if count > 1 else "Dock")
                self._undock_button.setVisible(True)
                self._undock_button.setEnabled(True)
            else:
                self._set_tooltip(self._undock_button, "Float Group" if count > 1 else "Float")
                # Use tab_floatable for both hide and enable logic (responds to active tab)
                show_undock = not (hide_disabled and not tab_floatable)
                self._undock_button.setVisible(show_undock)
                self._undock_button.setEnabled(tab_floatable)
        else:
            self._undock_button.setVisible(False)
            self._undock_button.setEnabled(False)

        # — Maximize / Restore Button —
        is_maximized = area.is_maximized()
        max_key = "restore" if is_maximized else "maximize"
        self._set_icon(self._maximize_button, dock_icon(max_key, DockStyleCategory.TITLE_BAR, size=self._button_icon_size()))
        self._maximize_button.setIconSize(icon_size)
        self._set_tooltip(self._maximize_button, "Restore" if is_maximized else "Maximize")

        show_maximize = self._test_config_flag(DockFlags.dock_area_has_maximize_button)
        if show_maximize and is_floating:
            container = area.dock_container() if area else None
            is_chromeless = self._test_config_flag(DockFlags.chromeless_float)
            has_split = container and len(container.opened_dock_areas()) > 1
            if not (is_chromeless or has_split or is_maximized):
                show_maximize = False

        self._maximize_button.setVisible(show_maximize)

        # — Pin / Unpin Button —
        pin_key = "unpin" if is_pinned else "pin"
        self._set_icon(self._pin_button, dock_icon(pin_key, DockStyleCategory.TITLE_BAR, size=self._button_icon_size()))
        self._pin_button.setIconSize(icon_size)
        self._set_tooltip(self._pin_button, "Unpin from Sidebar" if is_pinned else "Pin to Sidebar")
        
        has_sidebars = self._menu_has_sidebars()
        has_pin_button = self._test_config_flag(DockFlags.dock_area_has_pin_button)
        
        if has_sidebars and has_pin_button:
            show_pin = not (hide_disabled and not tab_pinnable)
            self._pin_button.setVisible(show_pin)
            self._pin_button.setEnabled(tab_pinnable)
        else:
            self._pin_button.setVisible(False)
            self._pin_button.setEnabled(False)
        
    def update_pin_button_visibility(self):
        self._dock_area._update_title_bar_button_states()

    def _sync_active_edge(self) -> None:
        """Show the active edge strip while the area has focus, if the theme draws one."""
        edge = self._active_edge
        color = self._edge_color
        edge.set_edge(color, self._edge_width, self._top_radius)
        show = (self._edge_width > 0 and color is not None and color.alpha() > 0
                and bool(self._dock_area and self._dock_area.is_chrome_focused()))
        if show != edge.isVisible():
            if show:
                edge.setGeometry(self.rect())
                edge.raise_()
            edge.setVisible(show)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._active_edge.setGeometry(self.rect())
        self._schedule_tab_scroll_sync()

    def wheelEvent(self, event):
        """Let the wheel scroll the tabs over empty title-bar space too."""
        if self._tab_bar is not None and self._tab_bar.isVisible():
            self._tab_bar.wheelEvent(event)
            if event.isAccepted():
                return
        super().wheelEvent(event)

    def _schedule_tab_scroll_sync(self) -> None:
        if not shiboken6.isValid(self):
            return
        if self._tab_scroll_sync_queued:
            return
        self._tab_scroll_sync_queued = True
        QTimer.singleShot(0, self._sync_tab_scroll_buttons)

    def _sync_tab_scroll_buttons(self) -> None:
        if not shiboken6.isValid(self):
            return
        self._tab_scroll_sync_queued = False
        if (self._tab_bar is None or self._syncing_tab_scroll
                or not shiboken6.isValid(self._tab_bar)):
            return
        self._syncing_tab_scroll = True
        try:
            enabled = self._test_config_flag(
                DockFlags.dock_area_has_tab_scroll_buttons)
            # A single tab has nowhere to scroll. Keep its normal eliding
            # minimum and hide the arrows, even when the strip is too narrow.
            visible_tabs = self._tab_bar.visible_tab_count()
            self._tab_bar.apply_cramped_minimums(enabled)
            bar = self._tab_bar.horizontalScrollBar()
            visible = (enabled and visible_tabs > 1
                       and bar.maximum() > bar.minimum())
            for button in (self._tab_scroll_left, self._tab_scroll_right):
                if button is not None:
                    button.setVisible(visible)
            if self._tab_scroll_left is not None:
                self._tab_scroll_left.setEnabled(
                    visible and bar.value() > bar.minimum())
            if self._tab_scroll_right is not None:
                self._tab_scroll_right.setEnabled(
                    visible and bar.value() < bar.maximum())
        finally:
            self._syncing_tab_scroll = False

    def _resolve_border(self) -> tuple:
        """``(bottom rule width, border colour)`` for the current focus state.

        Both halves follow focus, which is why they are resolved together: a
        theme can drop the rule entirely when the area loses focus (see
        ``TAB.border_unfocused_color``), and that arrives as a width of zero,
        not merely a different colour.  Resolving them apart is how a title bar
        ends up stuck without its rule — the width would be whatever the focus
        state happened to be when the theme was applied.
        """
        focused = bool(self._dock_area and self._dock_area.is_chrome_focused())
        bottom_width, _ = resolve_title_bar_bottom_rule(self._style_mgr, focused)
        return (bottom_width if bottom_width > 0 else self._border_width,
                resolve_title_bar_border_color(self._style_mgr, focused))

    def refresh_focus_tint(self) -> None:
        """Cheap path: re-resolve only the focus-dependent chrome and repaint.

        The border and the active edge strip are the only parts of this
        widget's styling that follow the dock area's focus state, and focus
        changes on every click — so the button stylesheets and icon re-tinting
        in :meth:`refresh_style` must not run here.
        """
        self._sync_active_edge()
        border = self._resolve_border()
        if border == (self._border_bottom, self._border_color):
            return
        self._border_bottom, self._border_color = border
        self.update()

    def refresh_style(self):
        # Retrieve all relevant style schemas
        styles = self._style_mgr.get_all(DockStyleCategory.TITLE_BAR)
        core_styles = self._style_mgr.get_all(DockStyleCategory.CORE)
        
        # Apply Geometry.  Every setter below posts a layout request that
        # invalidates the whole dock area's geometry, and a theme switch runs
        # this once per area while most of these values do not move between
        # themes (height, paddings and button spacing are shared by design), so
        # they are only written when they actually differ — a relayout of every
        # area per switch is the most expensive thing on that path.
        height = styles.get("height", 24)
        if self.minimumHeight() != height or self.maximumHeight() != height:
            self.setFixedHeight(height)
        pad_left = styles.get("padding_left", 0)
        pad_right = styles.get("padding_right", 4)
        pad_top = styles.get("padding_top", 0)
        
        spacing = styles.get("button_spacing", 4)
        if self._top_layout.spacing() != spacing:
            self._top_layout.setSpacing(spacing)
        wanted_margins = QMargins(pad_left, pad_top, pad_right, 0)
        if self._top_layout.contentsMargins() != wanted_margins:
            self._top_layout.setContentsMargins(wanted_margins)
        
        # Resolve Colors with fallbacks (matching sidebar_title_bar pattern)
        bg = styles.get("bg_normal")
        btn_hover = styles.get("button_hover_bg")

        # Painted background (rounded on top to nest inside the dock-area card),
        # instead of a square stylesheet background that would clash with the
        # card's rounded corners.  The top radius is the card radius minus the
        # inset the card applies to its children, so the curves stay parallel.
        card_radius = core_styles.get("corner_radius", 0)
        card_border = core_styles.get("border_width", 0.0)
        title_margin = styles.get("margin")
        from math import ceil
        bw_int = ceil(card_border) if card_border > 0 else 0
        if title_margin is not None:
            margin = bw_int + float(title_margin)
        else:
            margin = chrome_content_margin(card_border, card_radius)
        self._bg_color = bg
        # Never tighter than the tabs, though: the first tab sits in the bar's
        # top-left corner, and a bar rounded tighter than the tab shows as a
        # wedge of its colour between the two curves.  The card fills the ring
        # round the bar in the bar's colour (DockAreaWidget.chrome_header), so
        # a rounder bar exposes nothing of the panel behind it.
        tab_radius = self._style_mgr.get(DockStyleCategory.TAB, "corner_radius", 0) or 0
        self._top_radius = max(0.0, card_radius - margin, float(tab_radius))
        self._border_width = styles.get("border_width", 0.0)
        # The bottom rule and its colour are resolved centrally: DockWidgetTab
        # continues the same rule across inactive tabs and must not compute a
        # different width, colour, or existence test.  Zero width keeps meaning
        # "no dedicated bottom rule, use the general border width".  Same call
        # as the cheap focus path, so the two cannot answer differently.
        self._border_bottom, self._border_color = self._resolve_border()
        self._edge_color = styles.get("active_edge_color")
        self._edge_width = float(styles.get("active_edge_width") or 0.0)
        self._sync_active_edge()
        self.setAutoFillBackground(False)
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.update()

        # Shared icon-button styling (see sidebar_title_bar — same call).
        style_title_bar_buttons(
            (self._tab_scroll_left, self._tab_scroll_right,
             self._tabs_menu_button, self._pin_button, self._maximize_button,
             self._undock_button, self._close_button),
            hover_bg=btn_hover,
            radius=styles.get("button_corner_radius", 3),
            padding=styles.get("button_padding", 4),
            size=styles.get("button_size", 17),
            icon_size=styles.get("button_icon_size", DEFAULT_ICON_SIZE),
            expand_vertical=styles.get("button_expand_vertical", True),
        )

        icon_dim = self._button_icon_size()
        icon_size = QSize(icon_dim, icon_dim)
        for button, key in ((self._tab_scroll_left, "chevron_left"),
                            (self._tab_scroll_right, "chevron_right")):
            if button is not None:
                button.setIcon(dock_icon(key, DockStyleCategory.TITLE_BAR,
                                         size=icon_dim))
                button.setIconSize(icon_size)

        # Trigger an update of the icons to ensure they reflect
        # any changes in 'button_color'
        self.update_button_states()
        self._schedule_tab_scroll_sync()

    def paintEvent(self, event):
        bg = self._bg_color
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        radius = self._top_radius
        path = top_rounded_path(QRectF(self.rect()), radius)

        if bg is not None and bg.alpha() > 0:
            p.fillPath(path, bg)

        bw = self._border_width
        bb = self._border_bottom
        bc = self._border_color
        if bc is not None and (bw > 0 or bb > 0):
            if bw > 0:
                inset = bw / 2.0
                stroke_path = top_rounded_path(QRectF(self.rect()).adjusted(inset, inset, -inset, -inset), max(0.0, radius - inset))
                p.setPen(QPen(bc, bw))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(stroke_path)
            elif bb > 0:
                p.setPen(QPen(bc, bb))
                r = QRectF(self.rect())
                p.drawLine(QPointF(r.left(), r.bottom() - bb / 2.0), QPointF(r.right(), r.bottom() - bb / 2.0))


    def on_tabs_menu_about_to_show(self):
        if not self._menu_outdated:
            return
        menu = self._tabs_menu_button.menu()
        if menu is None:
            return
        menu.clear()
        self.build_dock_menu(menu, self._tab_bar)
        self._menu_outdated = False

    def on_tabs_menu_action_triggered(self, action: QAction):
        self.dispatch_dock_action(action)

    def on_close_button_clicked(self):
        logger.debug('DockAreaTitleBar.onCloseButtonClicked')
        if self._test_config_flag(DockFlags.dock_area_close_button_closes_tab):
            widget = self._dock_area.current_dock_widget()
            if widget and not (widget.features() & DockWidgetFeature.closable):
                return
            self._tab_bar.close_tab(self._tab_bar.current_index())
        else:
            self._dock_area.close_area()

    def on_undock_button_clicked(self):
        if self._menu_is_floating():
            self._menu_reattach()
        elif self._dock_area.floatable and self._test_config_flag(DockFlags.floatable_tabs):
            self._tab_bar.make_area_floating(QCursor.pos(), DragState.inactive)

    def on_maximize_button_clicked(self):
        if not self._test_config_flag(DockFlags.dock_area_has_maximize_button):
            return
        self._dock_area.toggle_maximize()

    def on_pin_button_clicked(self):
        if not self._test_config_flag(DockFlags.pinnable_tabs):
            return
        if self._menu_is_pinned():
            self.menu_unpin_target()
        else:
            self._menu_pin_current()
        self.pin_button_clicked.emit()

    def show_context_menu(self, global_pos: QPoint):
        self.mark_tabs_menu_outdated()
        self._tabs_menu.exec(global_pos)

    def on_current_tab_changed(self, index: int):
        if index < 0:
            return
        self._dock_area._update_title_bar_button_states()
        
    def mark_tabs_menu_outdated(self):
        self._menu_outdated = True

    def tab_bar(self) -> 'DockAreaTabBar':
        return self._tab_bar

    def button(self, which: TitleBarButton) -> Optional[QAbstractButton]:
        if which == TitleBarButton.tabs_menu:
            return self._tabs_menu_button
        if which == TitleBarButton.tab_scroll_left:
            return self._tab_scroll_left
        if which == TitleBarButton.tab_scroll_right:
            return self._tab_scroll_right
        if which == TitleBarButton.undock:
            return self._undock_button
        if which == TitleBarButton.close:
            return self._close_button
        if which == TitleBarButton.pin:
            return self._pin_button
        if which in (TitleBarButton.maximize, TitleBarButton.minimize, TitleBarButton.restore):
            return self._maximize_button
        return None

    def setVisible(self, visible: bool):
        super().setVisible(visible)
        self.mark_tabs_menu_outdated()

    # --- Drag Functionality ---
    def _is_dragging_state(self, drag_state: DragState) -> bool:
        return self._drag_state == drag_state

    def _start_floating(self, dragging_state: DragState = DragState.floating_widget) -> bool:
        if not self._test_config_flag(DockFlags.floatable_tabs):
            return False
        if dragging_state == DragState.floating_widget and not self._dock_area.movable:
            return False
        dock_container = self._dock_area.dock_container()
        if dock_container is None:
            return False

        if (dock_container.is_floating()
                and (dock_container.visible_dock_area_count() == 1)):
            return False

        self._drag_state = dragging_state
        size = self._dock_area.size()

        floating_cls = self._dock_area.dock_manager().floating_container_class()
        self._floating_widget = floating_cls(dock_area=self._dock_area)

        if dragging_state == DragState.floating_widget:
            self._floating_widget.start_dragging(self._drag_start_mouse_position, size, self)
            overlay = self._dock_area.dock_manager().container_overlay()
            overlay.set_allowed_areas(DockWidgetArea.outer_dock_areas)
        else:
            self._floating_widget.init_floating_geometry(self._drag_start_mouse_position, size)

        top_level_dock_widget = self._floating_widget.top_level_dock_widget()
        if top_level_dock_widget is not None:
            top_level_dock_widget.emit_top_level_changed(True)

        return True

    def mousePressEvent(self, ev: QMouseEvent):
        if ev.button() is Qt.MouseButton.LeftButton:
            ev.accept()
            self._drag_start_mouse_position = ev.position().toPoint()
            self._drag_state = DragState.mouse_pressed
            return
        super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev: QMouseEvent):
        self._drag_start_mouse_position = QPoint()
        self._drag_state = DragState.inactive
        super().mouseReleaseEvent(ev)

    def mouseMoveEvent(self, ev: QMouseEvent):
        if (not (ev.buttons() & Qt.MouseButton.LeftButton)
                or self._is_dragging_state(DragState.inactive)):
            self._drag_state = DragState.inactive
            return super().mouseMoveEvent(ev)

        if not self._dock_area.movable:
            self._drag_state = DragState.inactive
            return super().mouseMoveEvent(ev)

        if self._is_dragging_state(DragState.floating_widget):
            if self._floating_widget:
                self._floating_widget.move_floating()
            return super().mouseMoveEvent(ev)

        drag_distance = (ev.position().toPoint() - self._drag_start_mouse_position).manhattanLength()
        
        if drag_distance >= start_drag_distance():
            dock_container = self._dock_area.dock_container()
            
            if dock_container and dock_container.is_floating() and dock_container.visible_dock_area_count() == 1:
                from lace.util import is_floating_dock_container
                floating_window = self.window()
                
                if is_floating_dock_container(floating_window):
                    self._drag_state = DragState.floating_widget
                    self._floating_widget = floating_window

                    # Convert the local press position to the floating window's
                    # coordinate system via the global screen, so dragging a dock
                    # area title bar that has been reparented to another window
                    # still uses the correct cursor offset.
                    mapped_start_pos = floating_window.mapFromGlobal(
                        self.mapToGlobal(self._drag_start_mouse_position))
                    floating_window.start_dragging(mapped_start_pos, floating_window.size(), self)
                return

            if self._dock_area.floatable and self._test_config_flag(DockFlags.floatable_tabs):
                self._start_floating()
        else:
            return super().mouseMoveEvent(ev)

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        if (self._dock_area.floatable and self._test_config_flag(DockFlags.floatable_tabs) and self._dock_area.dock_container() and
                (not self._dock_area.dock_container().is_floating()
                 or self._dock_area.dock_container().visible_dock_area_count() > 1)):
            self._drag_start_mouse_position = event.position().toPoint()
            self._start_floating(DragState.inactive)

        super().mouseDoubleClickEvent(event)