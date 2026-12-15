# -*- coding: utf-8 -*-
"""``WA_OpaquePaintEvent`` is claimed only where the paint really is opaque.

Qt treats that attribute as a promise: the widget fills every pixel of its
rect itself, so Qt may skip painting anything behind it.  Claiming it for a
rounded or translucent surface leaves stale pixels in the corners, so each
widget that sets it here has to *derive* it from the colour it is about to
fill with — which is what these tests pin down.  Every other Lace surface
(``ChromeFrame``, ``DockWidget``, ``CornerCap``, ``DockOverlay``) is rounded or
translucent and deliberately does not set it.
"""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor

from lace.dock_style_manager import get_dock_style_manager
from lace.dock_theme import DockStyleCategory

OPAQUE = Qt.WidgetAttribute.WA_OpaquePaintEvent


def _sidebar_bar(qapp, make_desk):
    from lace.enums import DockWidgetArea
    desk = make_desk(800, 500)
    desk.add(DockWidgetArea.center, "Center")
    desk.show()
    qapp.processEvents()
    manager = desk.manager.sidebar_manager
    manager.add_sidebar(DockWidgetArea.left)
    qapp.processEvents()
    bar = manager._sidebars[DockWidgetArea.left]
    assert bar is not None
    return bar


def test_sidebar_tab_bar_is_opaque_for_an_opaque_theme(qapp, make_desk):
    bar = _sidebar_bar(qapp, make_desk)
    get_dock_style_manager().update(DockStyleCategory.SIDEBAR,
                                   bg_color=QColor(30, 33, 39, 255))
    bar.refresh_style()
    assert bar.testAttribute(OPAQUE)
    assert bar._bg_color.alpha() == 255


def test_sidebar_tab_bar_drops_the_hint_for_a_translucent_bar(qapp, make_desk):
    bar = _sidebar_bar(qapp, make_desk)
    get_dock_style_manager().update(DockStyleCategory.SIDEBAR,
                                   bg_color=QColor(30, 33, 39, 120))
    bar.refresh_style()
    assert not bar.testAttribute(OPAQUE), "a translucent bar has to composite"


def test_sidebar_tab_bar_drops_the_hint_without_a_colour(qapp, make_desk):
    bar = _sidebar_bar(qapp, make_desk)
    get_dock_style_manager().update(DockStyleCategory.SIDEBAR, bg_color=None)
    bar.refresh_style()
    assert not bar.testAttribute(OPAQUE)


def test_rounded_and_translucent_surfaces_do_not_claim_it(qapp, make_desk):
    """The surfaces that paint rounded or translucent chrome must stay unmarked."""
    from lace.enums import DockWidgetArea
    from lace.dock_chrome import CornerCap, ChromeFrame

    desk = make_desk(800, 500)
    area = desk.add(DockWidgetArea.center, "Center")
    desk.show()
    qapp.processEvents()
    area.grab()
    assert isinstance(area, ChromeFrame)
    assert not area.testAttribute(OPAQUE), "rounded card: corners are not filled"
    dock = next(iter(desk.manager.dock_widgets_map().values()))
    dock.grab()
    assert not dock.testAttribute(OPAQUE), "rounded bottom corners"
    cap = getattr(dock, "_corner_cap", None)
    assert isinstance(cap, CornerCap)
    assert not cap.testAttribute(OPAQUE)


def test_title_bar_hint_follows_the_colour_it_paints(qapp, make_desk):
    """The frameless title bar fills its rect flatly, so it can claim the hint."""
    from lace.frameless_window import LaceStandardTitleBar

    manager = get_dock_style_manager()
    bar = LaceStandardTitleBar()
    try:
        manager.update(DockStyleCategory.SIDEBAR, bg_color=QColor(20, 22, 26, 255))
        bar.resize(200, 30)
        bar.grab()
        assert bar.testAttribute(OPAQUE)

        manager.update(DockStyleCategory.SIDEBAR, bg_color=QColor(20, 22, 26, 90))
        bar.grab()
        assert not bar.testAttribute(OPAQUE), "a translucent fill must composite"
    finally:
        pair = getattr(bar, "windowPair", None)
        if pair is not None:
            try:
                pair[0].hide()
            except RuntimeError:
                pass
        bar.deleteLater()
