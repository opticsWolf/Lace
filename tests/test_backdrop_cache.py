# -*- coding: utf-8 -*-
"""``backdrop_color`` is memoised per widget, and every move of it drops the memo.

Resolving "the colour behind this widget" walks the parent chain and copies a
palette per ancestor — ~30 µs, and twelve times a frame while a desk resizes,
for an answer only a theme or palette change can move.  What matters is that
nothing can change that answer while a cached one is still live: a theme apply
(both broadcast paths), a category update, or a palette change on the widget.
"""

import pytest
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QWidget

from lace.dock_chrome import backdrop_color, invalidate_backdrop_cache
from lace.dock_style_manager import get_dock_style_manager
from lace.enums import DockWidgetArea
from tests.theme_sets import load


@pytest.fixture
def desk(make_desk, qapp):
    desk = make_desk()
    dock_widget = desk.widget("Alpha")
    desk.add(DockWidgetArea.left, dock_widget)
    desk.show()
    qapp.processEvents()
    return desk, dock_widget


def _memo(widget):
    return getattr(widget, "_backdrop_cache", None)


def _generation(widget):
    """The theme generation the answer cached on *widget* was resolved under."""
    return _memo(widget)[0]


def test_the_answer_is_cached_on_the_widget(desk):
    _, dock = desk
    first = backdrop_color(dock)
    assert _memo(dock) is not None
    assert _memo(dock)[1] == first
    assert backdrop_color(dock) == first


def test_a_cached_answer_is_handed_out_as_a_copy(desk):
    """Callers may keep or mutate the colour they get back."""
    _, dock = desk
    first = backdrop_color(dock)
    first.setAlpha(0)
    assert backdrop_color(dock).alpha() == _memo(dock)[1].alpha()


def test_a_theme_apply_drops_the_memo(desk, qapp):
    _, dock = desk
    backdrop_color(dock)
    before = _generation(dock)
    get_dock_style_manager().apply_theme_dict(load("kilim_dark"))
    qapp.processEvents()
    backdrop_color(dock)                      # rebuilds under the new generation
    assert _generation(dock) != before


def test_a_category_update_drops_the_memo(desk):
    from lace.dock_style_manager import DockStyleCategory

    _, dock = desk
    backdrop_color(dock)
    before = _generation(dock)
    get_dock_style_manager().update(DockStyleCategory.CORE, corner_radius=6)
    backdrop_color(dock)
    assert _generation(dock) != before


def test_a_palette_change_drops_the_memo(desk, qapp):
    _, dock = desk
    backdrop_color(dock)
    before = _generation(dock)
    pal = QPalette(dock.palette())
    pal.setColor(QPalette.ColorRole.Window, QColor("#123456"))
    dock.setPalette(pal)
    qapp.processEvents()
    backdrop_color(dock)
    assert _generation(dock) != before


def test_invalidate_drops_every_memo(qapp):
    first, second = QWidget(), QWidget()
    backdrop_color(first)
    backdrop_color(second)
    before = (_generation(first), _generation(second))
    invalidate_backdrop_cache()
    backdrop_color(first), backdrop_color(second)
    assert _generation(first) != before[0]
    assert _generation(second) != before[1]
    assert _generation(first) == _generation(second)


def test_the_walk_still_reports_the_painting_ancestor(qapp):
    """The memo must not change *what* it answers: a parent that fills wins."""
    parent = QWidget()
    parent.setAutoFillBackground(True)
    pal = QPalette(parent.palette())
    pal.setColor(QPalette.ColorRole.Window, QColor("#204060"))
    parent.setPalette(pal)
    child = QWidget(parent)
    assert backdrop_color(child) == QColor("#204060")


def test_reparenting_a_chrome_widget_drops_the_memo(qapp):
    """Docking a panel elsewhere (another area, a floating window) moves what
    is behind it without any theme or palette change."""
    from lace.dock_chrome import ChromeFrame

    def host(colour):
        w = QWidget()
        w.setAutoFillBackground(True)
        pal = QPalette(w.palette())
        pal.setColor(QPalette.ColorRole.Window, QColor(colour))
        w.setPalette(pal)
        return w

    class Painted(QWidget):
        """A host that paints its own fill, as chrome does: same palette."""
        def chrome_fill(self):
            return QColor("#602040")

    first = host("#204060")
    second = Painted()
    second.setPalette(first.palette())
    frame = ChromeFrame(first)
    assert backdrop_color(frame) == QColor("#204060")
    frame.setParent(second)
    assert backdrop_color(frame) == QColor("#602040")
