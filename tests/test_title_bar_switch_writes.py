# -*- coding: utf-8 -*-
"""A theme switch must not re-post the title bar's theme-independent geometry.

The bar writes its height, layout spacing and contents margins from
``refresh_style``, and each setter posts a layout request for the whole dock
area even when the value it writes is the one already in place.  Every preset
in the shipped set shares those three values, so a switch must write none of
them — and must still land the values the theme *does* own, plus its icons.
"""

import pytest

from lace.dock_style_manager import DockStyleCategory, get_dock_style_manager
from lace.enums import DockWidgetArea
from tests.theme_sets import load


@pytest.fixture
def bar(make_desk, qapp):
    desk = make_desk()
    area = desk.add(DockWidgetArea.left, "Alpha")
    desk.add(DockWidgetArea.left, "Beta")
    desk.show(active=area)
    qapp.processEvents()
    get_dock_style_manager().apply_theme_dict(load("dark"))
    qapp.processEvents()
    return desk, area._title_bar


class _Recorder:
    """Records the calls a switch makes into *owner*, by attribute name."""

    def __init__(self, *pairs):
        self.calls = []
        self._originals = []
        for owner, name in pairs:
            original = getattr(owner, name)
            self._originals.append((owner, name, original))
            setattr(owner, name, self._spy(name, original))

    def _spy(self, name, original):
        def spy(*args, **kwargs):
            self.calls.append((name, args[1:]))
            return original(*args, **kwargs)
        return spy

    def stop(self):
        for owner, name, original in self._originals:
            setattr(owner, name, original)

    def names(self):
        return [name for name, _ in self.calls]


def test_a_switch_writes_no_unchanged_geometry(bar, qapp):
    desk, title_bar = bar
    recorder = _Recorder((title_bar, "setFixedHeight"),
                         (title_bar._top_layout, "setSpacing"),
                         (title_bar._top_layout, "setContentsMargins"))
    try:
        get_dock_style_manager().apply_theme_dict(load("kilim_dark"))
        qapp.processEvents()
    finally:
        recorder.stop()
    assert recorder.names() == []


def test_the_guarded_values_are_still_the_theme_s(bar, qapp):
    """Guarding on "already equal" must not skip a value the theme changes."""
    desk, title_bar = bar
    styles = get_dock_style_manager().get_all(DockStyleCategory.TITLE_BAR)
    assert title_bar.height() == styles.get("height", 24)
    margins = title_bar._top_layout.contentsMargins()
    assert margins.left() == styles.get("padding_left", 0)
    assert margins.right() == styles.get("padding_right", 4)
    assert margins.top() == styles.get("padding_top", 0)
    assert title_bar._top_layout.spacing() == styles.get("button_spacing", 4)


def test_buttons_still_show_the_theme_s_tool_tips(bar, qapp):
    desk, title_bar = bar
    get_dock_style_manager().apply_theme_dict(load("light"))
    qapp.processEvents()
    assert title_bar._close_button.toolTip() in ("Close", "Close Group")
    assert title_bar._undock_button.toolTip() in ("Float", "Float Group", "Dock",
                                                  "Dock Group")
    assert not title_bar._close_button.icon().isNull()
