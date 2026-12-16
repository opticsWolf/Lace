# -*- coding: utf-8 -*-
"""LaceStyle's memoised base-style answers (Phase 4).

A resize frame asks Fusion for the same scroll-bar metrics and sizes hundreds
of times — once per scroll bar per layout pass — so ``LaceStyle`` memoises the
handful whose answer can only move with the theme.  These pin down that the
memo answers exactly what Fusion did, that a theme generation never leaks an
old answer, and that handing the same ``QSize`` object back cannot corrupt it.
"""

from PySide6.QtCore import QSize
from PySide6.QtWidgets import (QScrollArea, QScrollBar, QStyle, QStyleOptionSlider,
                               QTextEdit)

from lace.lace_style import MEMO_LIMIT, MEMO_METRICS, LaceStyle

PM = QStyle.PixelMetric
CT = QStyle.ContentsType


def _uncached(style, method, *args):
    """Ask the base style directly, bypassing LaceStyle's override."""
    return getattr(super(LaceStyle, style), method)(*args)


def test_memoised_metrics_match_the_base_style(qapp):
    style = LaceStyle()
    bar = QScrollBar()
    for metric in sorted(MEMO_METRICS, key=str):
        once = style.pixelMetric(metric, None, bar)
        twice = style.pixelMetric(metric, None, bar)
        assert once == twice == _uncached(style, "pixelMetric", metric, None, bar)


def test_memoised_metrics_are_keyed_per_widget_class(qapp):
    style = LaceStyle()
    bar, area = QScrollBar(), QScrollArea()
    for metric in sorted(MEMO_METRICS, key=str):
        assert (style.pixelMetric(metric, None, bar)
                == _uncached(style, "pixelMetric", metric, None, bar))
        assert (style.pixelMetric(metric, None, area)
                == _uncached(style, "pixelMetric", metric, None, area))
        assert (style.pixelMetric(metric, None, None)
                == _uncached(style, "pixelMetric", metric, None, None))


def test_scrollbar_contents_size_matches_the_base_style(qapp):
    style = LaceStyle()
    bar = QScrollBar()
    option = QStyleOptionSlider()
    size = QSize(30, 11)
    for _ in range(3):
        assert (style.sizeFromContents(CT.CT_ScrollBar, option, size, bar)
                == _uncached(style, "sizeFromContents", CT.CT_ScrollBar, option, size, bar))


def test_scrollbar_contents_size_is_handed_out_as_a_copy(qapp):
    """Callers get their own QSize: mutating it must not poison the memo."""
    style = LaceStyle()
    bar = QScrollBar()
    option = QStyleOptionSlider()
    first = style.sizeFromContents(CT.CT_ScrollBar, option, QSize(30, 11), bar)
    first.setWidth(first.width() + 100)             # a caller scribbling on it
    second = style.sizeFromContents(CT.CT_ScrollBar, option, QSize(30, 11), bar)
    assert second == _uncached(style, "sizeFromContents", CT.CT_ScrollBar, option,
                               QSize(30, 11), bar)


def test_set_tokens_drops_the_memo_and_starts_a_new_generation(qapp):
    style = LaceStyle()
    style.pixelMetric(PM.PM_ScrollBarSliderMin, None, QScrollBar())
    generation = style._answer_generation
    assert style._answers                           # something was memoised

    style.set_tokens(contrast="high")
    assert style._answer_generation == generation + 1
    assert not style._answers


def test_set_tokens_still_answers_the_same_after_the_memo_is_dropped(qapp):
    """A scrollbar mode change moves PM_ScrollBarExtent; nothing may be stale."""
    style = LaceStyle()
    bar = QScrollBar()
    expanding = style.pixelMetric(PM.PM_ScrollBarExtent, None, bar)
    style.set_tokens(scrollbar="thin")
    thin = style.pixelMetric(PM.PM_ScrollBarExtent, None, bar)
    style.set_tokens(scrollbar="expanding")
    assert style.pixelMetric(PM.PM_ScrollBarExtent, None, bar) == expanding
    assert thin < expanding


def test_memo_does_not_grow_past_its_limit(qapp):
    style = LaceStyle()
    for _ in range(MEMO_LIMIT * 2):
        style.sizeFromContents(CT.CT_ScrollBar, QStyleOptionSlider(),
                               QSize(len(style._answers) + 1, 11), QScrollBar())
    assert len(style._answers) <= MEMO_LIMIT


def test_other_contents_types_still_pass_through(qapp):
    """Only CT_ScrollBar takes the memo; a text edit's size is Fusion's."""
    style = LaceStyle()
    edit = QTextEdit()
    assert (style.sizeFromContents(CT.CT_LineEdit, QStyleOptionSlider(), QSize(4, 5), edit)
            == _uncached(style, "sizeFromContents", CT.CT_LineEdit,
                         QStyleOptionSlider(), QSize(4, 5), edit))
