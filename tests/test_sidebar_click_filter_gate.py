# -*- coding: utf-8 -*-
"""The sidebar's outside-click filter is installed only while its overlay is up.

It is an application-wide filter, so it is charged for every event in the
window (a resize frame delivers ~1600) while doing nothing at all: its handler
returns on its first line when the overlay is hidden.  The overlay's Show/Hide
is the gate — the one every show and hide path goes through — and the
behaviour it exists for (a click outside closes the overlay) must be
unchanged.
"""

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from lace.enums import DockWidgetArea



@pytest.fixture
def stage(qapp, make_desk):
    """A shown desk with one pinned dock; animations off for determinism."""
    desk = make_desk()
    dock_widget = desk.widget("Alpha", text="x")
    desk.add(DockWidgetArea.left, dock_widget)
    desk.show()
    sidebar = desk.manager.sidebar_manager
    sidebar.set_animations_enabled(False)
    assert sidebar.pin_widget(dock_widget, area=DockWidgetArea.left)
    qapp.processEvents()
    return desk.win, sidebar, dock_widget


def _is_on_app(app, obj) -> bool:
    """Whether Qt is delivering this application's events to *obj*."""
    # QObject does not expose its filter list, so send a probe event and
    # watch: a filter that is installed still returns False (never consumes),
    # so counting its calls is the only visible signal.
    calls = []
    original = obj.eventFilter

    def counted(watched, event):
        calls.append(event.type())
        return original(watched, event)

    obj.eventFilter = counted
    try:
        QApplication.sendEvent(app, QEvent(QEvent.Type.ApplicationActivate))
    finally:
        obj.eventFilter = original
    return bool(calls)


def test_not_installed_while_the_overlay_is_hidden(stage, qapp):
    win, sidebar, dock = stage
    assert not sidebar._overlay.isVisible()
    assert not _is_on_app(qapp, sidebar._click_filter)


def test_installed_while_the_overlay_is_up(stage, qapp):
    win, sidebar, dock = stage
    sidebar._overlay_controller.show_for_button(
        sidebar._sidebars[DockWidgetArea.left]._widget_map[dock])
    qapp.processEvents()
    assert sidebar._overlay.isVisible()
    assert _is_on_app(qapp, sidebar._click_filter)
    assert sidebar._click_filter_installed


def test_removed_again_once_the_overlay_closes(stage, qapp):
    win, sidebar, dock = stage
    button = sidebar._sidebars[DockWidgetArea.left]._widget_map[dock]
    sidebar._overlay_controller.show_for_button(button)
    qapp.processEvents()
    sidebar._overlay_controller.close_overlay()
    qapp.processEvents()
    qapp.processEvents()          # the removal is deferred past the Hide event
    assert not sidebar._overlay.isVisible()
    assert not _is_on_app(qapp, sidebar._click_filter)
    assert not sidebar._click_filter_installed


def test_a_click_outside_still_closes_the_overlay(stage, qapp):
    win, sidebar, dock = stage
    button = sidebar._sidebars[DockWidgetArea.left]._widget_map[dock]
    sidebar._overlay_controller.show_for_button(button)
    qapp.processEvents()

    outside = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(0.0, 0.0),
                          QPointF(2000.0, 2000.0), Qt.MouseButton.LeftButton,
                          Qt.MouseButton.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(win, outside)
    qapp.processEvents()
    assert not sidebar._overlay.isVisible()


def test_the_filter_keeps_seeing_events_after_a_reopen(stage, qapp):
    """Show/Hide cycles must not double-install or lose the filter."""
    win, sidebar, dock = stage
    button = sidebar._sidebars[DockWidgetArea.left]._widget_map[dock]
    for _ in range(3):
        sidebar._overlay_controller.show_for_button(button)
        qapp.processEvents()
        assert _is_on_app(qapp, sidebar._click_filter)
        sidebar._overlay_controller.close_overlay()
        qapp.processEvents()
        qapp.processEvents()
        assert not _is_on_app(qapp, sidebar._click_filter)


def test_sync_is_idempotent(stage, qapp):
    win, sidebar, dock = stage
    sidebar._sync_click_filter(True)
    sidebar._sync_click_filter(True)
    assert sidebar._click_filter_installed
    sidebar._sync_click_filter(False)
    sidebar._sync_click_filter(False)
    assert not sidebar._click_filter_installed
