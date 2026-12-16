# -*- coding: utf-8 -*-
# Lace: Advanced PySide6 Docking System
# Copyright (c) 2026 opticsWolf
#
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of Lace.
# Licensed under the Apache License, Version 2.0.

"""Frameless window wrappers around PySideSix-Frameless-Window.

Provides ``FramelessLaceMainWindow`` and ``FramelessLaceWindow`` subclasses
that inherit directly from the platform-specific frameless classes provided
by ``qframelesswindow``.

On Windows this resolves to ``WindowsFramelessMainWindow`` /
``WindowsFramelessWindow``, on macOS to ``MacFramelessMainWindow`` /
``MacFramelessWindow``, and on Linux to ``LinuxFramelessMainWindow`` /
``LinuxFramelessWindow``.
"""

from __future__ import annotations

import logging
import sys
from typing import Optional, Union

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QMouseEvent, QPainter
from PySide6.QtWidgets import (QAbstractButton, QLineEdit, QMenu, QMenuBar,
                               QVBoxLayout, QWidget)
from qframelesswindow import FramelessMainWindow, FramelessWindow
from qframelesswindow.titlebar import StandardTitleBar, TitleBarButton
from qframelesswindow.titlebar.title_bar_buttons import TitleBarButtonState

from lace._trace import trace
from lace.util import (is_window_maximized, restore_window,
                       toggle_window_maximized)


logger = logging.getLogger(__name__)

_DARK_MODE_OPTED_IN = False


def _enable_system_dark_mode_menus() -> None:
    """Opt the process into Windows dark mode so native menus follow the
    system theme.

    Without this, Win32 popup menus opened via ``TrackPopupMenu`` always
    render with the classic light theme, even when the system Apps theme
    is dark (the ``AppsUseLightTheme`` setting).  Calling
    ``SetPreferredAppMode(AllowDark)`` tells Windows the process accepts
    dark mode, so its native menus follow the OS light/dark mode — dark
    when the system is dark, light when it is light.

    The call is process-wide and idempotent; it only needs to happen once
    per process.  ``SetPreferredAppMode`` is an undocumented export of
    ``uxtheme.dll`` (ordinal 135), so it is resolved by ordinal inside a
    try/except and silently skipped on platforms/versions where it is
    unavailable.
    """
    global _DARK_MODE_OPTED_IN
    if _DARK_MODE_OPTED_IN or sys.platform != "win32":
        return
    _DARK_MODE_OPTED_IN = True
    try:
        import ctypes

        # PreferredAppMode.AllowDark = 1: menus/chrome may follow the
        # system light/dark theme instead of forcing light.
        uxtheme = ctypes.WinDLL("uxtheme")
        set_preferred_app_mode = uxtheme[135]
        set_preferred_app_mode.argtypes = [ctypes.c_int]
        set_preferred_app_mode.restype = ctypes.c_int
        set_preferred_app_mode(1)
    except Exception:
        pass


# Type alias for the flexible title-bar descriptor accepted by Lace frameless
# windows: ``None`` selects :class:`LaceStandardTitleBar`, a :class:`QWidget`
# instance is used as-is, a class is instantiated as ``class(parent)``, and a
# callable is invoked as ``callable(parent)``.
TitleBarDescriptor = Union[
    None,
    QWidget,
    type[QWidget],
    "callable",
]


def _resolve_title_bar(title_bar: TitleBarDescriptor, parent: QWidget) -> QWidget:
    """Resolve a title-bar descriptor into a :class:`QWidget` instance.

    Parameters
    ----------
    title_bar:
        One of ``None`` (default :class:`LaceStandardTitleBar`), a
        :class:`QWidget` instance, a QWidget subclass, or a callable that
        returns a QWidget when called with *parent*.
    parent:
        The window that will own the title bar.

    Returns
    -------
    QWidget
        The resolved title-bar widget.
    """
    if title_bar is None:
        return LaceStandardTitleBar(parent)

    if isinstance(title_bar, QWidget):
        title_bar.setParent(parent)
        return title_bar

    if isinstance(title_bar, type):
        return title_bar(parent)

    if callable(title_bar):
        result = title_bar(parent)
        if not isinstance(result, QWidget):
            raise TypeError(
                f"title_bar callable must return a QWidget, got {type(result)}"
            )
        return result

    raise TypeError(
        f"title_bar must be None, QWidget, class, or callable, got {type(title_bar)}"
    )


def ensure_frameless_chrome(window: QWidget) -> bool:
    """Re-apply frameless chrome after the native handle was recreated.

    A GL child (``QWebEngineView`` first ``setHtml()``, ``QOpenGLWidget``, …)
    makes Qt destroy and recreate the top-level native handle, which strips
    the CAPTION/THICKFRAME bits DWM rounding and Snap depend on (see
    ``docs/archive/frameless-webengine-findings.md`` §3). ``updateFrameless()``
    restores them without changing the ``winId`` itself, so healing is
    idempotent and cannot loop.

    Also re-applies the floating-container taskbar ex-style when *window*
    provides ``_apply_taskbar_presence`` (the new handle does not inherit
    it). Safe to call on any widget: returns ``False`` when there is no
    ``updateFrameless`` to call.
    """
    updater = getattr(window, "updateFrameless", None)
    if not callable(updater):
        return False
    try:
        updater()
    except RuntimeError:
        return False
    except Exception:
        logger.debug("frameless chrome heal failed", exc_info=True)
        return False
    apply_taskbar = getattr(window, "_apply_taskbar_presence", None)
    if callable(apply_taskbar):
        try:
            apply_taskbar()
        except Exception:
            logger.debug("taskbar presence re-apply failed", exc_info=True)
    try:
        window._last_healed_winid = int(window.winId())  # type: ignore[attr-defined]
    except (RuntimeError, TypeError, ValueError):
        pass
    return True


class _FramelessChromeHealMixin:
    """Auto-heal frameless chrome when Qt recreates the native handle.

    Mixed into the frameless window classes below. A ``QEvent.WinIdChange``
    schedules a deferred :func:`ensure_frameless_chrome` (coalesced: Chromium
    delivers the event twice per recreation). The heal itself does not change
    the ``winId``, so it cannot re-trigger; spurious events with an unchanged
    handle are skipped via ``_last_healed_winid``.
    """

    _frameless_heal_queued: bool = False
    _last_healed_winid: int = 0

    def _init_lace_chrome(self, title_bar: TitleBarDescriptor) -> None:
        """Constructor step shared by the Lace frameless windows.

        Opts the process into dark native menus, installs the title bar
        (``None`` upgrades the base default to :class:`LaceStandardTitleBar`:
        single maximize path, interactive-child ``canDrag`` veto, theme
        paint; a descriptor resolves via :func:`_resolve_title_bar`) and
        resets the heal state. Call it right after the frameless base's
        ``__init__``, once the subclass's own ``setTitleBar`` state exists.
        """
        # Let native Win32 popup menus follow the system light/dark theme.
        _enable_system_dark_mode_menus()
        if title_bar is not None:
            self.setTitleBar(_resolve_title_bar(title_bar, self))  # type: ignore[attr-defined]
        elif not isinstance(getattr(self, "titleBar", None), LaceStandardTitleBar):
            try:
                self.setTitleBar(LaceStandardTitleBar(self))  # type: ignore[attr-defined, arg-type]
            except (RuntimeError, TypeError):
                logger.debug("default Lace title-bar swap failed", exc_info=True)
        self._frameless_heal_queued = False
        self._last_healed_winid = 0

    def _schedule_frameless_heal(self) -> None:
        try:
            if getattr(self, "_frameless_heal_queued", False):
                return
            self._frameless_heal_queued = True  # type: ignore[attr-defined]
            QTimer.singleShot(0, self._heal_frameless_chrome)  # type: ignore[attr-defined]
        except RuntimeError:
            pass

    def _heal_frameless_chrome(self) -> None:
        try:
            self._frameless_heal_queued = False  # type: ignore[attr-defined]
        except RuntimeError:
            return
        try:
            current = int(self.winId())  # type: ignore[attr-defined]
        except (RuntimeError, TypeError, ValueError):
            return
        last = getattr(self, "_last_healed_winid", 0)
        if current != 0 and current == last:
            return
        try:
            self.restore_frameless_chrome()  # type: ignore[attr-defined]
        except RuntimeError:
            pass

    def restore_frameless_chrome(self) -> bool:
        """Immediately re-apply frameless chrome and taskbar presence.

        Manual escape hatch for cases where the automatic ``WinIdChange``
        heal has not run yet (or event delivery is in doubt). Idempotent.
        """
        try:
            return ensure_frameless_chrome(self)  # type: ignore[arg-type]
        except RuntimeError:
            return False


#: Widget types inside a title bar that never start a window drag.
#: ``QAbstractButton`` covers push/check/tool buttons including the
#: min/max/close buttons' siblings; add your own type to the walk in
#: :func:`titlebar_blocks_drag` only for exotic controls.
TITLEBAR_NON_DRAG_TYPES = (QMenuBar, QMenu, QAbstractButton, QLineEdit)


def titlebar_child_blocks_drag(child: QObject | None, root: QObject) -> bool:
    """Whether *child* (walked up to *root*) vetoes a title-bar drag."""
    while child is not None and child is not root:
        if isinstance(child, TITLEBAR_NON_DRAG_TYPES):
            return True
        parent = child.parent()
        if parent is None:
            return False
        child = parent
    return False


def titlebar_blocks_drag(bar: QWidget, pos: QPoint) -> bool:
    """Whether the child under *pos* vetoes a drag on *bar*."""
    try:
        return titlebar_child_blocks_drag(bar.childAt(pos), bar)
    except RuntimeError:
        return True


class LaceStandardTitleBar(StandardTitleBar):
    """StandardTitleBar with a single, synchronous maximize mechanism.

    qframelesswindow's ``toggleMaxState`` posts an async ``WM_SYSCOMMAND``
    ``SC_MAXIMIZE`` / ``SC_RESTORE``.  On Windows that command is ignored
    while a mouse button is still held down — and a real double-click
    dispatches ``MouseButtonDblClick`` (and therefore the maximize request)
    while the second click's button is still pressed — so the maximize
    silently fails.  Depending on how quickly the button is released versus
    when the queued system command is processed, the double-click works or
    does nothing (the "stale" double-click).

    Overriding only :meth:`mouseDoubleClickEvent` fixed that one gesture and
    left ``maxBtn`` on the native path, which was worse than either: a
    frameless window maximized natively has a Win32 placement of
    ``SW_MAXIMIZED`` that ``showNormal()`` cannot undo, so a double-click
    could no longer restore it and Windows refused to move it.  The button
    is rewired here so every gesture on this bar goes through
    :meth:`toggle_max_state`, and that in turn restores through whichever
    mechanism maximized the window — the OS can still maximize it behind
    our back with Aero Snap or Win+Up.  See docs/archive/FRAMELESS_WINDOW_STATE.md.

    Right-clicking the window icon opens the standard system menu
    (Restore / Move / Size / Minimize / Maximize / Close).  On Windows the
    native ``TrackPopupMenu`` system menu is used so items are localized
    and enabled/disabled automatically; on other platforms a ``QMenu``
    fallback with the same actions is shown.
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.iconLabel.setContextMenuPolicy(Qt.CustomContextMenu)
        self.iconLabel.customContextMenuRequested.connect(self._show_system_menu)
        # TitleBarBase.__init__ connected maxBtn to its own name-mangled
        # __toggleMaxState, which cannot be overridden — disconnect it.
        try:
            self.maxBtn.clicked.disconnect()
        except (RuntimeError, TypeError):
            pass
        self.maxBtn.clicked.connect(self.toggle_max_state)
        # See eventFilter: the buttons do not clear their own pressed state.
        for button in self.findChildren(TitleBarButton):
            button.installEventFilter(self)

    # -- custom-bar helpers (findings §1) --------------------------------

    def content_index_after_title(self) -> int:
        """Layout index just after ``titleLabel`` (anchored, not hardcoded).

        The base layout order changed before; never assume a literal index.
        Falls back to 2 (after icon) when the label cannot be found.
        """
        try:
            idx = self.hBoxLayout.indexOf(self.titleLabel)
        except (AttributeError, RuntimeError):
            return 2
        return idx + 1 if idx >= 0 else 2

    def insert_content_widget(self, widget: QWidget, stretch: int = 0,
                              alignment: Qt.AlignmentFlag = Qt.AlignVCenter) -> int:
        """Insert *widget* after the title and return its layout index."""
        index = self.content_index_after_title()
        self.hBoxLayout.insertWidget(index, widget, stretch, alignment)
        return index

    def canDrag(self, pos: QPoint) -> bool:  # type: ignore[override]
        """Never start the OS move loop from an interactive child.

        The base ``canDrag`` only excludes the min/max/close buttons; a
        press on an embedded menu, button or line edit would otherwise drag
        the window instead of activating the control. Subclasses inherit
        this and do not need their own walk.
        """
        if titlebar_blocks_drag(self, pos):
            return False
        return super().canDrag(pos)

    def paintEvent(self, event) -> None:
        """Fill the theme background so QSS gaps cannot show through.

        The styler QSS does not always reach a custom bar; painting the
        current theme colour first guarantees embedded widgets share one
        exact surface. Reads the live theme (no subscription needed).
        Subclasses that fill the same colour may drop their own override.
        """
        bg = None
        try:
            from lace.dock_style_manager import get_dock_style_manager
            from lace.dock_theme import DockStyleCategory
            sm = get_dock_style_manager()
            bg = sm.get(DockStyleCategory.SIDEBAR, "bg_color")
            if bg is None:
                bg = sm.get(DockStyleCategory.TITLE_BAR, "bg_normal")
        except Exception:
            bg = None
        # A QColor either way: palette().window() is a QBrush, which has no
        # alpha() for the opaque test below.
        fill = QColor(bg) if bg is not None else self.palette().window().color()
        try:
            painter = QPainter(self)
            painter.fillRect(self.rect(), fill)
            painter.end()
        except (RuntimeError, TypeError, ValueError):
            pass
        # This bar is one flat fill of its whole rect, so an opaque colour
        # means nothing behind it needs painting.  Set from the colour in use,
        # so a translucent theme keeps compositing.
        if fill.alpha() == 255:
            if not self.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent):
                self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        elif self.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent):
            self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        super().paintEvent(event)

    # -- button state ----------------------------------------------------

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Release the pressed state of a title-bar button on mouse release.

        ``TitleBarButton`` sets ``PRESSED`` in ``mousePressEvent`` and clears
        it only from ``enterEvent`` / ``leaveEvent``, so the state outlives
        the click unless something happens to move the button away from the
        cursor.  While any button reads as pressed, ``canDrag()`` is False for
        the *whole* bar — ``_isDragRegion(pos) and not _hasButtonPressed()`` —
        and the floating container's drag routing declines every press, so the
        window cannot be dragged at all.

        A maximize normally resizes the window out from under the pointer and
        clears it by accident, which made this intermittent rather than
        permanent.  Clearing it here does not depend on that side effect.
        """
        if (event.type() is QEvent.Type.MouseButtonRelease
                and isinstance(watched, TitleBarButton)):
            watched.setState(TitleBarButtonState.HOVER if watched.underMouse()
                             else TitleBarButtonState.NORMAL)
        return super().eventFilter(watched, event)

    # -- maximize --------------------------------------------------------

    def toggle_max_state(self) -> None:
        """Maximize or restore this window. The only maximize path on this bar."""
        toggle_window_maximized(self.window())

    # -- system menu -----------------------------------------------------

    def _show_system_menu(self, pos: QPoint) -> None:
        """Show the window's system menu for a right-click on the icon."""
        global_pos = self.iconLabel.mapToGlobal(pos)
        if sys.platform == "win32":
            self._show_native_system_menu(global_pos)
        else:
            self._show_qt_system_menu(global_pos)

    def _show_native_system_menu(self, global_pos: QPoint) -> None:
        """Show the real Windows system menu via ``TrackPopupMenu``.

        The menu is owned by the window (``GetSystemMenu``) so it is
        localized and its items are enabled/disabled to match the current
        window state.  Selecting an item returns its ``SC_*`` command id,
        which is then posted back to the window as ``WM_SYSCOMMAND`` — the
        same mechanism the native title bar uses.
        """
        try:
            import win32con
            import win32gui
        except ImportError:
            self._show_qt_system_menu(global_pos)
            return

        hwnd = int(self.window().winId())
        hmenu = win32gui.GetSystemMenu(hwnd, False)
        if not hmenu:
            return
        flags = (
            win32con.TPM_RETURNCMD
            | win32con.TPM_NONOTIFY
            | win32con.TPM_LEFTALIGN
            | win32con.TPM_TOPALIGN
        )
        # Qt global coordinates are device-independent (logical) pixels,
        # but TrackPopupMenu positions the menu on the Win32 virtual
        # desktop, which is in physical device pixels.  On scaled displays
        # (e.g. 125% / 150%) the two differ, so convert before showing or
        # the menu appears offset from the cursor.
        dpr = self.window().devicePixelRatioF()
        x = round(global_pos.x() * dpr)
        y = round(global_pos.y() * dpr)
        cmd = win32gui.TrackPopupMenu(
            hmenu, flags, x, y, 0, hwnd, None
        )
        if cmd:
            win32gui.PostMessage(hwnd, win32con.WM_SYSCOMMAND, cmd, 0)

    def _show_qt_system_menu(self, global_pos: QPoint) -> None:
        """Fallback system menu for non-Windows platforms."""
        window = self.window()
        maximized = is_window_maximized(window)
        minimized = window.isMinimized()

        menu = QMenu(self)
        if maximized or minimized:
            menu.addAction("Restore", lambda: restore_window(window))
        menu.addAction("Move", self._start_system_move).setEnabled(not maximized)
        menu.addAction("Size", self._start_system_resize).setEnabled(not maximized)
        menu.addSeparator()
        menu.addAction("Minimize", window.showMinimized)
        menu.addAction("Maximize", window.showMaximized).setEnabled(not maximized)
        menu.addSeparator()
        menu.addAction("Close", window.close)
        menu.exec(global_pos)

    def _start_system_move(self) -> None:
        """Start an OS move loop for the parent window (cross-platform)."""
        handle = self.window().windowHandle()
        if handle is not None:
            handle.startSystemMove()

    def _start_system_resize(self) -> None:
        """Start an OS resize loop for the parent window (cross-platform)."""
        handle = self.window().windowHandle()
        if handle is not None:
            handle.startSystemResize(
                Qt.Edges(
                    Qt.Edge.LeftEdge
                    | Qt.Edge.RightEdge
                    | Qt.Edge.TopEdge
                    | Qt.Edge.BottomEdge
                )
            )

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        if event.button() != Qt.LeftButton or not self._isDoubleClickEnabled:
            return
        self.toggle_max_state()


# ── Frameless MainWindow ───────────────────────────────────────────────

class FramelessLaceMainWindow(_FramelessChromeHealMixin, FramelessMainWindow):
    """A frameless main window that uses PySideSix-Frameless-Window for
    custom title bars and non-client area handling.

    Inherits from the platform-specific ``FramelessMainWindow`` which
    already provides:
    - ``Qt.FramelessWindowHint`` window flag
    - Custom ``titleBar`` widget with min/max/close buttons
    - ``nativeEvent`` handler for resize borders (WM_NCHITTEST)
    - DWM shadow and window animation effects (Windows)

    Uses a stacked container (title bar + optional menu bar) as the
    QMainWindow menu widget so the central widget is positioned below
    both.  A :class:`.frameless_titlebar.FramelessTitleBarStyler` handles
    automatic theme colour updates.

    Parameters
    ----------
    parent:
        Optional parent widget.
    title_bar:
        Optional title-bar descriptor.  ``None`` uses the standard Lace
        title bar.  May also be a QWidget instance, a QWidget subclass, or
        a callable that returns a QWidget for this window.
    """

    _chrome_layout_queued: bool = False

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        title_bar: TitleBarDescriptor = None,
    ):
        super().__init__(parent)
        self._chrome_layout_queued = False
        # Parent-owned timer: when the window is destroyed the timer is
        # destroyed with it, so no bound callback can outlive the test/app.
        self._chrome_layout_timer = QTimer(self)
        self._chrome_layout_timer.setSingleShot(True)
        self._chrome_layout_timer.timeout.connect(self._sync_chrome_layout)
        self._menu_bar: Optional[QMenuBar] = None
        self._menu_bar_container: Optional[QWidget] = None
        self._titlebar_styler: Optional["FramelessTitleBarStyler"] = None
        # Resolve the title bar before integrating it into the main-window
        # layout.
        self._init_lace_chrome(title_bar)
        # Integrate title bar into QMainWindow layout so the central
        # widget is positioned below it.
        self.setMenuWidget(self.titleBar)

    def event(self, e: QEvent) -> bool:
        # A GL child (WebEngine first setHtml, QOpenGLWidget, …) recreates
        # the top-level native handle, stripping the DWM bits. Heal
        # deferred + coalesced: Chromium delivers WinIdChange twice.
        if e.type() == QEvent.Type.WinIdChange:
            self._schedule_frameless_heal()
            self._schedule_chrome_layout()
        elif e.type() in (
            QEvent.Type.WindowStateChange,
            QEvent.Type.Show,
            QEvent.Type.ScreenChangeInternal,
            QEvent.Type.DevicePixelRatioChange,
        ):
            self._schedule_chrome_layout()
        return super().event(e)

    # -- menu-widget layout ------------------------------------------------

    def _schedule_chrome_layout(self) -> None:
        """Coalesce a QMainWindow relayout after a chrome change.

        ``QMainWindow.setMenuWidget()`` and ``QLayout.setMenuBar()`` do not
        invalidate the main-window layout.  Reparenting the title bar into
        (or out of) the menu-widget slot clears Qt's internal menu-bar
        pointer; a layout pass in that window places the central widget at
        y=0, under the still-visible title bar.  This can happen while the
        native window is being resized, restored or recreated, so defer a
        single relayout instead of relying on the next user resize.
        """
        if not shiboken6.isValid(self):
            return
        timer = getattr(self, "_chrome_layout_timer", None)
        if timer is None or getattr(self, "_chrome_layout_queued", False):
            return
        self._chrome_layout_queued = True
        try:
            timer.start(0)
        except RuntimeError:
            self._chrome_layout_queued = False

    def _sync_chrome_layout(self) -> None:
        """Re-activate the main-window layout without forcing geometry."""
        if not shiboken6.isValid(self):
            return
        try:
            layout = self.layout()
            if layout is not None:
                layout.invalidate()
                layout.activate()
            central = self.centralWidget()
            if central is not None:
                central.updateGeometry()
            title_bar = getattr(self, "titleBar", None)
            if title_bar is not None:
                title_bar.raise_()
            menu = self.menuWidget()
            if menu is not None and central is not None:
                trace(
                    "chrome.layout",
                    action="sync",
                    menu_bottom=menu.geometry().bottom(),
                    central_top=central.geometry().top(),
                    overlap=central.geometry().top()
                    < menu.geometry().bottom() + 1,
                )
        except RuntimeError:
            pass
        finally:
            self._chrome_layout_queued = False

    def resizeEvent(self, e) -> None:
        # Keep qframelesswindow's title-bar resize, then repair the
        # QMainWindow layout after the event has settled.
        super().resizeEvent(e)
        self._schedule_chrome_layout()

    def setMenuWidget(self, menuBar: QWidget) -> None:
        """Install the title-bar/container and repair the layout.

        Qt's setMenuWidget() only swaps the layout's menu pointer; it does
        not invalidate the layout.  See _schedule_chrome_layout().
        """
        super().setMenuWidget(menuBar)
        self._schedule_chrome_layout()

    # -- title bar --------------------------------------------------------

    def setTitleBar(self, titleBar: QWidget) -> None:
        """Replace the title bar and update the QMainWindow menu widget.

        If a menu bar has already been created, rebuild the stacked
        container so the new title bar sits above the existing menu bar.
        """
        # Preserve existing menu bar before super() potentially resets
        # references.
        saved_menu_bar = self._menu_bar
        super().setTitleBar(titleBar)

        if saved_menu_bar is not None:
            # Rebuild stacked container with the new title bar.
            self._build_stacked_container(saved_menu_bar)
        else:
            self.setMenuWidget(self.titleBar)

        # Notify the styler about the new title bar.
        if self._titlebar_styler is not None:
            self._titlebar_styler.title_bar = self.titleBar
        self._schedule_chrome_layout()

    # -- menu bar ---------------------------------------------------------

    def _build_stacked_container(self, menu_bar: QMenuBar) -> None:
        """Create (or recreate) a stacked widget with title bar + menu bar
        and set it as the QMainWindow menu widget."""
        container = QWidget(self)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.titleBar)
        layout.addWidget(menu_bar)

        self.setMenuWidget(container)
        self._menu_bar_container = container
        self._schedule_chrome_layout()

    def menuBar(self) -> QMenuBar:
        """Return a separate menu bar positioned below the title bar.

        QMainWindow.menuBar() auto-creates a default QMenuBar and sets
        it as the menu widget, which would replace our custom title bar.
        Instead, we create a stacked container (title bar + menu bar)
        and set it as the menu widget so both remain visible.
        """
        if self._menu_bar is not None:
            return self._menu_bar

        menu_bar = QMenuBar(self)
        self._menu_bar = menu_bar
        self._build_stacked_container(menu_bar)

        # Notify the styler about the new menu bar.  Use add_menu_bar() so
        # any menu bars already registered by a custom title bar are kept.
        if self._titlebar_styler is not None:
            self._titlebar_styler.add_menu_bar(menu_bar)

        return menu_bar

    def setCentralWidget(self, widget: QWidget) -> None:
        """Override to keep the title bar above the central widget."""
        super().setCentralWidget(widget)
        self.titleBar.raise_()
        self._schedule_chrome_layout()

    # -- theme integration ------------------------------------------------

    def titlebar_styler(self) -> Optional["FramelessTitleBarStyler"]:
        """Return the active :class:`.frameless_titlebar.FramelessTitleBarStyler`,
        or ``None`` if the window has not been registered with the dock style
        manager yet.

        Custom title bars can use this to register additional menu bars (for
        example an embedded menu bar) so they receive dock-theme colour
        updates.
        """
        return self._titlebar_styler

    def register_menu_bar_with_styler(self, menu_bar: QMenuBar) -> None:
        """Register an additional menu bar with the dock-theme styler.

        This is useful for custom title bars that embed a ``QMenuBar``
        directly inside the title-bar layout: the styler will apply the same
        background colour and palette to it as the rest of the chrome.
        """
        styler = self._titlebar_styler
        if styler is not None:
            styler.add_menu_bar(menu_bar)

    def _register_titlebar_theme(self) -> None:
        """Create a :class:`.frameless_titlebar.FramelessTitleBarStyler` that
        subscribes to ``DockStyleManager`` and applies theme colours to the
        title bar and menu bar.

        Call this once from DockManager or the application's setup code.
        """
        try:
            from lace.frameless_titlebar import FramelessTitleBarStyler
        except ImportError:
            return

        # A second call replaces the styler; the old one must stop listening.
        if self._titlebar_styler is not None:
            self._titlebar_styler.dispose()
        self._titlebar_styler = FramelessTitleBarStyler(
            title_bar=self.titleBar,
            menu_bar=self._menu_bar,
            parent=self,
        )


# ── Frameless Floating Window ──────────────────────────────────────────

class FramelessLaceWindow(_FramelessChromeHealMixin, FramelessWindow):
    """A frameless floating window that uses PySideSix-Frameless-Window
    for custom title bars on floating dock containers.

    Inherits from the platform-specific ``FramelessWindow`` which
    provides the same frameless infrastructure as
    ``FramelessLaceMainWindow`` but for plain ``QWidget`` windows.

    Parameters
    ----------
    parent:
        Optional parent widget.
    title_bar:
        Optional title-bar descriptor.  ``None`` keeps the default title bar
        created by the base class.  May also be a QWidget instance, a
        QWidget subclass, or a callable that returns a QWidget for this
        window.
    """

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        title_bar: TitleBarDescriptor = None,
    ):
        super().__init__(parent)
        self._init_lace_chrome(title_bar)

    def event(self, e: QEvent) -> bool:
        # Same auto-heal as the main window. FramelessFloatingDockContainer
        # reaches this via super().event(e) from its own event() override.
        if e.type() == QEvent.Type.WinIdChange:
            self._schedule_frameless_heal()
        return super().event(e)


__all__ = [
    "FramelessLaceMainWindow",
    "FramelessLaceWindow",
    "LaceStandardTitleBar",
    "TITLEBAR_NON_DRAG_TYPES",
    "ensure_frameless_chrome",
    "titlebar_blocks_drag",
    "titlebar_child_blocks_drag",
]
