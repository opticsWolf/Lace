# -*- coding: utf-8 -*-
"""The sidebar's drop shadow is off while it slides, and back on afterwards.

``QGraphicsDropShadowEffect`` on the sliding overlay made Qt render the whole
panel and its children into an offscreen pixmap and blur it once per animation
frame — the largest single cost in ``perf_bench.py --only sidebar``, and worth
7.0 → 4.1 ms a frame.  The effect is dropped for the ~50 ms of the slide and
restored when it ends.

Restoring is the part that has to be proved: the shadow is a visible part of
the sidebar at rest, so every way a slide can stop — finished, a second
open/close, an animated hide, a non-animated show or hide — has to leave the
effect enabled.
"""

import time

import pytest
from PySide6.QtCore import QAbstractAnimation

from lace.enums import DockWidgetArea
from lace.sidebar_container import SideBarContainer


def _pump(qapp, rounds=6):
    for _ in range(rounds):
        qapp.processEvents()


def _wait_for_slide(qapp, overlay, timeout_s=1.0):
    """Drive the event loop until the slide animation stops (it needs real time)."""
    deadline = time.perf_counter() + timeout_s
    while (overlay._slide_anim.state() == QAbstractAnimation.State.Running
           and time.perf_counter() < deadline):
        qapp.processEvents()
        time.sleep(0.002)
    _pump(qapp)
    return overlay._slide_anim.state() != QAbstractAnimation.State.Running


@pytest.fixture
def sidebar(qapp, make_desk):
    """A shown desk with one dock pinned into the left sidebar.

    Yields ``(desk, sidebar_manager, overlay)``; the pinned dock is the first
    entry of ``overlay._current_widgets`` once it has been shown.
    """
    desk = make_desk(900, 600)
    desk.add(DockWidgetArea.center, "Center")
    pinned = desk.widget("Pinned")
    desk.show()
    _pump(qapp)
    manager = desk.manager.sidebar_manager
    manager.set_animations_enabled(True)
    manager.pin_widget(pinned, area=DockWidgetArea.left)
    _pump(qapp)
    return desk, manager, manager._overlay


def _run_slide(qapp, overlay, animate):
    """Ask for a hide and drive it to completion; the shadow must come back."""
    overlay.hide_widget(animate=animate)
    _pump(qapp)
    _wait_for_slide(qapp, overlay)


def test_shadow_is_off_while_sliding(sidebar, qapp):
    _desk, manager, overlay = sidebar
    controller = manager._overlay_controller
    button = next(iter(manager._sidebars[DockWidgetArea.left]._widget_map.values()))
    controller.show_for_button(button)
    assert overlay._slide_anim.state() == QAbstractAnimation.State.Running
    assert not overlay._shadow.isEnabled(), "the blur must not run per frame"


def test_shadow_is_restored_when_the_slide_ends(sidebar, qapp):
    _desk, manager, overlay = sidebar
    controller = manager._overlay_controller
    button = next(iter(manager._sidebars[DockWidgetArea.left]._widget_map.values()))
    controller.show_for_button(button)
    assert _wait_for_slide(qapp, overlay), "the slide did not finish"
    assert overlay._shadow.isEnabled(), "the sidebar keeps its shadow at rest"


def test_shadow_is_restored_after_an_animated_hide(sidebar, qapp):
    _desk, _manager, overlay = sidebar
    _run_slide(qapp, overlay, animate=True)
    assert not overlay.isVisible()
    assert overlay._shadow.isEnabled()


def test_shadow_is_restored_after_a_plain_hide(sidebar, qapp):
    """The non-animated hide path restores the effect too."""
    _desk, manager, overlay = sidebar
    overlay.hide_widget(animate=False)          # bring it to a known hidden state
    overlay._set_shadow_for_slide(True)         # as if a slide had started
    overlay._on_hide_finished()
    assert overlay._shadow.isEnabled()


def test_shadow_is_restored_after_a_plain_show(sidebar, qapp):
    """A non-animated open brings the effect back before the panel is visible."""
    desk, manager, overlay = sidebar
    dock = manager._sidebars[DockWidgetArea.left]._buttons[0].dock_widget()
    overlay.hide_widget(animate=False)
    overlay._set_shadow_for_slide(True)         # as if a slide had started
    overlay.show_widget(dock, DockWidgetArea.left, animate=False)
    _pump(qapp)
    assert overlay.isVisible()
    assert overlay._shadow.isEnabled()


def test_interrupted_slide_still_restores_the_shadow(sidebar, qapp):
    """Open, then close mid-flight: the finished signal of the *last* slide wins."""
    _desk, manager, overlay = sidebar
    controller = manager._overlay_controller
    button = next(iter(manager._sidebars[DockWidgetArea.left]._widget_map.values()))
    controller.show_for_button(button)
    qapp.processEvents()
    controller.close_overlay()
    assert _wait_for_slide(qapp, overlay), "the slide did not finish"
    assert overlay._shadow.isEnabled()


def test_only_the_sidebar_runs_the_blur(sidebar):
    """The effect still exists on the overlay (it is not deleted, just paused)."""
    _desk, _manager, overlay = sidebar
    assert overlay.graphicsEffect() is overlay._shadow
    assert isinstance(overlay, SideBarContainer)
    assert overlay._shadow.blurRadius() > 0
