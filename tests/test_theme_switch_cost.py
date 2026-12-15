# -*- coding: utf-8 -*-
"""The switch path must do each piece of work once, and only when it moved.

Three guarantees, each one bought with a measurable chunk of the ~30 ms a
theme switch costs on a 12-panel desk, so each one gets a test that fails if
it is quietly given back:

- a subscriber is notified **once per switch**, however many categories it
  reads (it used to be one call per category);
- re-applying the theme that is already live notifies **nobody** — no
  stylesheet rebuild, no palette write, no repaint;
- a tab's title colour travels on the palette alone: the label carries no
  ``color:`` stylesheet restating what the palette already says.
"""

import pytest

from lace.dock_style_manager import get_dock_style_manager
from lace.dock_theme import DockStyleCategory
from lace.enums import DockWidgetArea


class Spy:
    """A style subscriber that records every call the manager makes."""

    def __init__(self, manager, categories):
        self.calls = []
        for category in categories:
            manager.register(self, category)
        self._manager = manager
        self._categories = categories

    def on_style_changed(self, category, changes):
        self.calls.append((category, dict(changes)))

    def stop(self):
        self._manager.unregister(self)


@pytest.fixture
def spy_factory():
    made = []
    manager = get_dock_style_manager()

    def make(*categories):
        spy = Spy(manager, categories)
        made.append(spy)
        return spy

    yield make
    for spy in made:
        spy.stop()


def _apply(theme_key):
    from lace.dock_custom_theme import DOCK_THEMES
    manager = get_dock_style_manager()
    assert manager.apply_theme_dict(DOCK_THEMES[theme_key])


def test_subscriber_is_notified_once_per_switch(spy_factory):
    """PANEL and CORE both moving is one switch, not two notifications."""
    spy = spy_factory(DockStyleCategory.PANEL, DockStyleCategory.CORE)

    _apply("light")

    assert len(spy.calls) == 1, f"notified {len(spy.calls)}x for one switch"
    category, changes = spy.calls[0]
    assert category in (DockStyleCategory.PANEL, DockStyleCategory.CORE)
    # ... and the merged changes carry tokens of *both* categories, so a
    # subscriber that looks up a key it registered for still finds it.
    panel = get_dock_style_manager().get_all(DockStyleCategory.PANEL)
    core = get_dock_style_manager().get_all(DockStyleCategory.CORE)
    assert set(changes) == set(panel) | set(core)


def test_style_changed_signal_keeps_one_emission_per_category(qapp):
    """The public signal must not lose emissions to the dispatch dedupe."""
    manager = get_dock_style_manager()
    seen = []
    manager.style_changed.connect(lambda category, changes: seen.append(category))
    try:
        _apply("light")
    finally:
        manager.style_changed.disconnect()

    assert sorted(seen, key=lambda c: c.value) == sorted(
        DockStyleCategory, key=lambda c: c.value), \
        "style_changed no longer emits once per category"
    assert len(seen) == len(list(DockStyleCategory))


def test_reapplying_the_same_theme_notifies_nobody(spy_factory):
    """A second identical apply must not restyle, rebuild or repaint."""
    spy = spy_factory(DockStyleCategory.TAB)

    # The autouse fixture leaves the default theme (dark) applied, so "light"
    # is the first switch that really moves; the second one must not.
    _apply("light")
    _apply("light")
    assert len(spy.calls) == 1, (
        f"re-applying the live theme notified {len(spy.calls) - 1} more time(s)")

    _apply("dark")
    assert len(spy.calls) == 2, "a theme that really changed must notify"


def test_reapplying_the_same_theme_writes_no_widget_state(qapp, make_desk):
    """The skip is at the manager, so no widget sees a setter at all."""
    desk = make_desk()
    area = desk.add(DockWidgetArea.center, "panel")
    desk.show(area)
    _apply("light")          # the default (dark) is already on screen
    qapp.processEvents()

    tab = area.dock_widget(0).tab_widget()
    writes = []
    label = tab._title_label
    original = label.setPalette
    label.setPalette = lambda pal: (writes.append(pal), original(pal))[1]
    try:
        _apply("light")
        qapp.processEvents()
    finally:
        label.setPalette = original

    assert not writes, "an unchanged theme still wrote a palette"


def test_tab_title_colour_is_carried_by_the_palette_alone(qapp, make_desk):
    """A ``color:`` sheet on the label is dead weight and a repolish each time."""
    desk = make_desk()
    area = desk.add(DockWidgetArea.center, "panel")
    desk.show(area)

    _apply("light")
    qapp.processEvents()
    _apply("dark")
    qapp.processEvents()

    tab = area.dock_widget(0).tab_widget()
    label = tab._title_label
    assert label.styleSheet() == "", (
        "the tab label carries a stylesheet again; its colour belongs in the "
        "palette, or every theme change repolishes it for the same pixels")
    assert tab._applied_text_color is not None
    assert label.palette().windowText().color().name() == \
        tab._applied_text_color.name(), "the palette no longer carries the colour"


def test_font_tokens_are_what_the_tab_font_follows(qapp, make_desk):
    """_apply_font's guard must let a real change through, not freeze the font."""
    desk = make_desk()
    area = desk.add(DockWidgetArea.center, "panel")
    desk.show(area)
    qapp.processEvents()

    tab = area.dock_widget(0).tab_widget()
    manager = get_dock_style_manager()
    manager.update(DockStyleCategory.TAB, font_size=17, font_family="Courier New")
    tab.refresh_style()
    assert tab._title_label.font().pointSize() == 17

    # The same values again must not drop the tab back to the previous font.
    tab.refresh_style()
    assert tab._title_label.font().pointSize() == 17


def test_menu_bar_writes_nothing_when_its_colour_did_not_move(qapp):
    """A CORE change the bar does not read must not rebuild its sheet.

    DockMenuBarStyler reads SIDEBAR.bg_color and CORE.canvas_bg, but it is
    registered for both categories, so it hears about every CORE change:
    without a cache each one re-copied the sheet into every menu action and
    repolished the bar.
    """
    from PySide6.QtWidgets import QMainWindow, QMenuBar

    from lace.dock_menu_bar import DockMenuBarStyler

    window = QMainWindow()
    bar = QMenuBar(window)
    window.setMenuBar(bar)
    DockMenuBarStyler(bar, window)
    qapp.processEvents()

    writes = []
    original = bar.setStyleSheet
    bar.setStyleSheet = lambda qss: (writes.append(qss), original(qss))[1]
    try:
        # Colour tokens the menu bar's background is not built from.
        get_dock_style_manager().update(
            DockStyleCategory.CORE, border_color=[1, 2, 3, 255], splitter_length=60)
        qapp.processEvents()
    finally:
        bar.setStyleSheet = original

    assert not writes, "the menu bar rebuilt an unchanged stylesheet"
    window.close()


def test_reapplying_after_a_token_update_notifies(spy_factory):
    """``update()`` moves the screen off the applied theme, so re-applying
    that theme must broadcast again to put the widgets back."""
    manager = get_dock_style_manager()
    _apply("light")
    spy = spy_factory(DockStyleCategory.TAB)
    radius = manager.get(DockStyleCategory.TAB, "corner_radius")
    manager.update(DockStyleCategory.TAB, corner_radius=radius + 7)
    spy.calls.clear()
    _apply("light")
    assert spy.calls, "re-applying the theme after update() notified nobody"
    assert manager.get(DockStyleCategory.TAB, "corner_radius") == radius


def test_a_failed_broadcast_is_not_remembered_as_applied(qapp):
    """A subscriber that raises must not turn the theme into a lost update.

    The fingerprint is what allows the next identical apply to skip, so it has
    to be recorded only once the broadcast actually finished.
    """
    class Exploding:
        def __init__(self):
            self.calls = 0
            get_dock_style_manager().register(self, DockStyleCategory.TAB)

        def on_style_changed(self, category, changes):
            self.calls += 1
            # Not RuntimeError: the dispatcher deliberately swallows that one
            # as "the C++ object is gone".
            raise ValueError("boom")

    manager = get_dock_style_manager()
    spy = Exploding()
    try:
        with pytest.raises(ValueError):
            _apply("light")
        with pytest.raises(ValueError):
            _apply("light")
        assert spy.calls == 2, "the retry was skipped as already applied"
    finally:
        manager.unregister(spy)
