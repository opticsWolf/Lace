# -*- coding: utf-8 -*-
"""DockSplitterHandle.sizeHint: the cached hint and its invalidation.

Qt asks every handle for its size hint on every layout pass, so the handle
caches the answer the style gives it.  These tests pin down that the cache is
transparent (the same values the uncached computation produces) and that it is
dropped whenever that answer can change: a theme change, a style or font
change, an orientation change, and the splitter's handle width.
"""

import pytest
from PySide6.QtCore import QEvent, QSize, Qt

from lace.dock_splitter import DockSplitter, DockSplitterHandle
from lace.dock_style_manager import get_dock_style_manager
from lace.dock_theme import DockStyleCategory


def _uncached_hint(handle: DockSplitterHandle) -> QSize:
    """The hint ``sizeHint`` returns with the cache bypassed."""
    handle._invalidate_size_hint()
    return handle.sizeHint()


def _first_handle(splitter: DockSplitter) -> DockSplitterHandle:
    for index in range(splitter.count()):
        handle = splitter.handle(index)
        if isinstance(handle, DockSplitterHandle):
            return handle
    raise AssertionError("the splitter made no DockSplitterHandle")


@pytest.fixture
def splitter(qapp):
    """A shown horizontal splitter with two panes and real handles."""
    from PySide6.QtWidgets import QLabel

    split = DockSplitter(Qt.Orientation.Horizontal)
    split.addWidget(QLabel("left"))
    split.addWidget(QLabel("right"))
    split.resize(400, 200)
    split.show()
    qapp.processEvents()
    yield split
    split.close()


def test_hint_sets_the_handle_width(splitter):
    handle = _first_handle(splitter)
    hint = handle.sizeHint()
    assert hint.width() == handle._total_width
    # The other axis is whatever the style gives a splitter handle, untouched.
    assert hint.height() == splitter.handleWidth()


def test_hint_is_cached_and_gives_each_caller_its_own_size(splitter):
    handle = _first_handle(splitter)
    expected = _uncached_hint(handle)

    first = handle.sizeHint()
    cached = handle._hint
    second = handle.sizeHint()
    third = handle.sizeHint()

    assert handle._hint is cached, "the cached hint was recomputed"
    assert first == second == third == expected
    assert third is not first and second is not first

    # A caller may mutate what it was handed; the cache keeps the real hint.
    first.setWidth(9999)
    assert handle.sizeHint() == expected


def test_theme_change_invalidates(splitter, qapp):
    handle = _first_handle(splitter)
    assert handle.sizeHint().width() == handle._total_width

    get_dock_style_manager().update(DockStyleCategory.SPLITTER, total_width=11)
    qapp.processEvents()                     # refresh_style is debounced

    assert handle._total_width == 11
    assert handle.sizeHint().width() == 11
    assert handle.sizeHint() == _uncached_hint(handle)


def test_orientation_change_invalidates(splitter):
    handle = _first_handle(splitter)
    assert handle.sizeHint().width() == handle._total_width

    splitter.setOrientation(Qt.Orientation.Vertical)
    vertical = handle.sizeHint()
    assert handle.orientation() is Qt.Orientation.Vertical
    assert vertical.height() == handle._total_width
    assert vertical == _uncached_hint(handle)


@pytest.mark.parametrize("kind", [QEvent.Type.StyleChange, QEvent.Type.FontChange])
def test_style_and_font_change_invalidate(splitter, kind):
    handle = _first_handle(splitter)
    handle.sizeHint()
    assert handle._hint is not None

    handle.changeEvent(QEvent(kind))
    assert handle._hint is None


def test_other_change_events_keep_the_cache(splitter):
    handle = _first_handle(splitter)
    handle.sizeHint()
    cached = handle._hint

    handle.changeEvent(QEvent(QEvent.Type.PaletteChange))
    assert handle._hint is cached


def test_splitter_handle_width_change_invalidates(splitter):
    handle = _first_handle(splitter)
    handle.sizeHint()

    splitter.setHandleWidth(splitter.handleWidth() + 3)
    assert handle._hint is None
    assert handle.sizeHint() == _uncached_hint(handle)
