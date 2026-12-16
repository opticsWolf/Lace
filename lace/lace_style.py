# -*- coding: utf-8 -*-
# Lace: Advanced PySide6 Docking System
# Copyright (c) 2026 opticsWolf
#
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of Lace.
# Licensed under the Apache License, Version 2.0.


"""LaceStyle: a modern, flat Fusion.

A ``QProxyStyle`` over Fusion. Fusion keeps the layout (identical on every
OS) and paints anything LaceStyle doesn't override, reading the same palette;
LaceStyle replaces the dated drawing -- gradients, bevels, pixmap-cached
glyphs -- with flat fills, one stroke and vector paths.

Sizes stay Fusion's: ``pixelMetric``, ``sizeFromContents`` and
``subControlRect`` pass through, except the scrollbar extent and sub-control
rects in the ``thin`` and ``expanding`` scrollbar modes, a wider split
button menu arrow, a splitter handle wide enough to pad its grip, and menu
section headers tall and wide enough for their titles.

    app.setStyle(LaceStyle())               # standalone, default tokens
    DockThemeBridge()                        # installs it, tokens follow the theme
"""

from typing import Callable, Dict, Optional

from PySide6.QtWidgets import (QCalendarWidget, QComboBox, QProxyStyle, QStyle, QStyleFactory,
                               QWidget)
from PySide6.QtCore import QSize

from lace.style import (_buttons, _chrome, _containers, _inputs, _popup, _primitives,
                        _range, _rounded_area)
from lace.theme_contrast import CONTRAST_TARGETS

SCROLLBAR_MODES = ("thin", "expanding", "fusion")
CONTRAST_LEVELS = tuple(CONTRAST_TARGETS["ui"])

PM = QStyle.PixelMetric
CC = QStyle.ComplexControl
CT = QStyle.ContentsType

#: Metrics the base style (Fusion) answers from the metric and the widget's
#: class alone: no option, no palette, no font.  A resize frame asks for each of
#: them over and over — every scroll bar in the desk recomputes its geometry, and
#: each recomputation queries these — so the answer is memoised for the life of
#: a theme generation instead of crossing into C++ every time.
#: ``perf_bench.py --only resize --lace-style``: ~220 of these calls a frame.
MEMO_METRICS = frozenset((PM.PM_ScrollBarSliderMin, PM.PM_ScrollView_ScrollBarOverlap))
#: Cap on the memo, so a stream of throwaway widget classes cannot grow it.
MEMO_LIMIT = 256


def _merge(*tables: Dict) -> Dict:
    out: Dict = {}
    for t in tables:
        out.update(t)
    return out


class LaceStyle(QProxyStyle):
    """Flat, rounded, vector-drawn Fusion. See the module docstring."""

    #: element -> draw(style, option, painter, widget) -> bool (True = painted)
    PRIMITIVES: Dict = _merge(_primitives.PRIMITIVES, _buttons.PRIMITIVES, _inputs.PRIMITIVES,
                              _containers.PRIMITIVES, _chrome.PRIMITIVES)
    CONTROLS: Dict = _merge(_buttons.CONTROLS, _range.CONTROLS, _containers.CONTROLS,
                            _chrome.CONTROLS)
    COMPLEX: Dict = _merge(_primitives.COMPLEX, _inputs.COMPLEX, _range.COMPLEX)
    SUBCONTROL_RECTS: Dict = _merge(_primitives.SUBCONTROL_RECTS)

    def __init__(self, control_radius: int = 4, scrollbar: str = "expanding",
                 contrast: str = "normal", focus_width: float = 2.0,
                 outline_strength: float = 0.22, splitter_length: int = 50,
                 field_outline: bool = True, outline_contrast: str = "auto",
                 corner_radius: int = 4):
        # QProxyStyle takes ownership of the base style.
        super().__init__(QStyleFactory.create("Fusion"))
        self.control_radius = 4
        self.corner_radius = 4
        self.scrollbar = "expanding"
        self.contrast = "normal"
        self.focus_width = 2.0
        self.outline_strength = 0.22
        self.splitter_length = 50
        self.field_outline = True
        self.outline_contrast = "auto"
        self._weekend_tint = _chrome.WeekendTint(self)
        self._popup_shift = _popup.ShadowShift(self)
        #: ``(widget class, metric | contents type, ...) -> answer`` for the
        #: queries only a theme generation can change — see
        #: :attr:`MEMO_METRICS`.  Emptied by every :meth:`set_tokens`.
        self._answers: Dict = {}
        #: Bumped whenever :attr:`_answers` is emptied, so a test can prove the
        #: invalidation happened.
        self._answer_generation = 0
        self.set_tokens(control_radius=control_radius, scrollbar=scrollbar, contrast=contrast,
                        focus_width=focus_width, outline_strength=outline_strength,
                        splitter_length=splitter_length, field_outline=field_outline,
                        outline_contrast=outline_contrast, corner_radius=corner_radius)

    # -- theme knobs -------------------------------------------------------------
    def set_tokens(self, control_radius: Optional[int] = None,
                   scrollbar: Optional[str] = None, contrast: Optional[str] = None,
                   focus_width: Optional[float] = None,
                   outline_strength: Optional[float] = None,
                   splitter_length: Optional[int] = None,
                   field_outline: Optional[bool] = None,
                   outline_contrast: Optional[str] = None,
                   corner_radius: Optional[int] = None) -> None:
        """Update the theme knobs; widgets repaint on their next paint event.

        ``contrast`` is the theme's level: it sets the ratio the non-text UI
        (indicator outlines, focus ring, scrollbar handle) is held to.
        ``focus_width`` is the keyboard focus ring's pen width; 0 hides it.
        ``outline_strength`` (0-1) is how much text colour is mixed over a
        control's fill for its 1 px outline; the contrast floor still applies.
        ``splitter_length`` is the length of a splitter handle's grip, in px.
        ``field_outline`` False drops the outline of unfocused input fields
        and framed views; a focused field keeps its accent ring, and
        containers (group boxes, tab-widget panes) keep their frame.
        ``outline_contrast`` is the level those unfocused outlines are held
        to (``"auto"`` follows ``contrast``), so a theme can keep them faint
        without lowering the focus ring's floor.
        ``corner_radius`` is the dock cards' radius; popups (menus, combo
        lists) take a radius between it and ``control_radius``.
        """
        if control_radius is not None:
            self.control_radius = max(0, int(control_radius))
        if corner_radius is not None:
            self.corner_radius = max(0, int(corner_radius))
        if scrollbar is not None:
            if scrollbar not in SCROLLBAR_MODES:
                raise ValueError(f"scrollbar must be one of {SCROLLBAR_MODES}, got {scrollbar!r}")
            self.scrollbar = scrollbar
        if contrast is not None:
            if contrast not in CONTRAST_LEVELS:
                raise ValueError(f"contrast must be one of {CONTRAST_LEVELS}, got {contrast!r}")
            self.contrast = contrast
        if focus_width is not None:
            self.focus_width = max(0.0, float(focus_width))
        if outline_strength is not None:
            self.outline_strength = min(1.0, max(0.0, float(outline_strength)))
        if splitter_length is not None:
            self.splitter_length = max(0, int(splitter_length))
        if field_outline is not None:
            self.field_outline = bool(field_outline)
        if outline_contrast is not None:
            if outline_contrast != "auto" and outline_contrast not in CONTRAST_LEVELS:
                raise ValueError(f"outline_contrast must be 'auto' or one of {CONTRAST_LEVELS}, "
                                 f"got {outline_contrast!r}")
            self.outline_contrast = outline_contrast
        self._forget_answers()

    def _forget_answers(self) -> None:
        """Empty the memoised base-style answers; starts a new generation.

        A token can move an answer LaceStyle only passes through — the
        scrollbar extent decides a scroll bar's ``sizeFromContents``, the
        splitter length its handle's width — so no cached answer survives one.
        """
        self._answers.clear()
        self._answer_generation += 1

    @property
    def ui_ratio(self) -> float:
        """Contrast floor for non-text UI at the current level."""
        return CONTRAST_TARGETS["ui"][self.contrast]

    @property
    def border_ratio(self) -> float:
        """Contrast floor for control outlines and frames at the current level."""
        level = self.contrast if self.outline_contrast == "auto" else self.outline_contrast
        return CONTRAST_TARGETS["border"][level]

    def _own_scrollbar(self) -> bool:
        return self.scrollbar != "fusion"

    # -- widgets -----------------------------------------------------------------
    def polish(self, *args):
        # QStyle.polish is overloaded (QWidget, QApplication, QPalette); only
        # widgets get rounded corners, a weekend tint or a rounded popup window.
        result = super().polish(*args)
        w = args[0] if args else None
        if (isinstance(w, QWidget) and _rounded_area.wants_rounding(w)
                and _rounded_area.rounding_of(w) is None):
            _rounded_area.RoundedArea(w, self)
        if isinstance(w, QCalendarWidget):
            self._weekend_tint.attach(w)
        if _popup.is_popup(w):
            _popup.round_popup(self, w, self._popup_shift)
        return result

    def unpolish(self, *args):
        w = args[0] if args else None
        rounding = _rounded_area.rounding_of(w) if isinstance(w, QWidget) else None
        if rounding is not None:
            rounding.detach()
        if isinstance(w, QCalendarWidget):
            self._weekend_tint.detach(w)
        if _popup.is_popup(w):
            _popup.unround_popup(self, w, self._popup_shift)
        return super().unpolish(*args)

    # -- dispatch ----------------------------------------------------------------
    @staticmethod
    def _run(fn: Optional[Callable], style, opt, painter, widget) -> bool:
        return fn is not None and opt is not None and bool(fn(style, opt, painter, widget))

    def drawPrimitive(self, element, option, painter, widget=None):
        if not self._run(self.PRIMITIVES.get(element), self, option, painter, widget):
            super().drawPrimitive(element, option, painter, widget)

    def drawControl(self, element, option, painter, widget=None):
        if not self._run(self.CONTROLS.get(element), self, option, painter, widget):
            super().drawControl(element, option, painter, widget)

    def drawComplexControl(self, control, option, painter, widget=None):
        fn = self.COMPLEX.get(control)
        if control == CC.CC_ScrollBar and not self._own_scrollbar():
            fn = None
        if not self._run(fn, self, option, painter, widget):
            super().drawComplexControl(control, option, painter, widget)

    def subControlRect(self, control, option, sub_control, widget=None):
        fn = self.SUBCONTROL_RECTS.get(control)
        if fn is not None and option is not None and not (
                control == CC.CC_ScrollBar and not self._own_scrollbar()):
            return fn(self, option, sub_control, widget)
        return super().subControlRect(control, option, sub_control, widget)

    def sizeFromContents(self, type_, option, size, widget=None):
        if type_ == CT.CT_ScrollBar:
            # Fusion adds the scrollbar extent to the handle's own size, along
            # the bar's axis: nothing else moves it, so the answer is the same
            # for every scroll bar of a class until the theme changes.
            # ``orientation`` is an attribute on a QStyleOptionSlider (PySide6
            # exposes the field, not a getter).
            key = ("c", None if widget is None else widget.__class__,
                   getattr(option, "orientation", None),
                   size.width(), size.height())
            answers = self._answers
            try:
                return QSize(answers[key])      # a QSize is mutable: hand out a copy
            except KeyError:
                value = super().sizeFromContents(type_, option, size, widget)
            if len(answers) < MEMO_LIMIT:
                answers[key] = QSize(value)
            return value
        size = super().sizeFromContents(type_, option, size, widget)
        if type_ == CT.CT_MenuItem:
            return _containers.menu_section_size(self, option, size) or size
        return size

    def pixelMetric(self, metric, option=None, widget=None):
        # A combo box reserves room for its popup's scrollbar out of this
        # metric; that room is text layout, so it keeps the base width and a
        # combo never reflows under LaceStyle.
        if (metric == PM.PM_ScrollBarExtent and self._own_scrollbar()
                and not isinstance(widget, QComboBox)):
            return _primitives.SCROLLBAR_EXTENT[self.scrollbar]
        if metric in MEMO_METRICS:
            key = (None if widget is None else widget.__class__, metric)
            answers = self._answers
            try:
                return answers[key]
            except KeyError:
                value = super().pixelMetric(metric, option, widget)
            if len(answers) < MEMO_LIMIT:
                answers[key] = value
            return value
        if metric == PM.PM_MenuButtonIndicator:
            # More room on each side of a split button's chevron.
            return super().pixelMetric(metric, option, widget) + 2 * _buttons.SPLIT_PAD
        if metric == PM.PM_SplitterWidth:
            return _chrome.SPLITTER_WIDTH
        if metric == PM.PM_MenuHMargin and _popup.is_rounded(widget):
            # Room for the shadow beside a rounded menu's panel.
            return super().pixelMetric(metric, option, widget) + _popup.SHADOW
        if metric == PM.PM_MenuVMargin and _popup.is_rounded(widget):
            # Room for the shadow, and rows that clear the panel's arcs.
            return super().pixelMetric(metric, option, widget) + _popup.SHADOW + _popup.pad(self)
        if (metric == PM.PM_DefaultFrameWidth and _popup.is_list_popup(widget)
                and _popup.is_rounded(widget)):
            # A rounded list popup's frame takes in the shadow margin, so the
            # viewport and scroll bar sit inside the panel.
            return super().pixelMetric(metric, option, widget) + _popup.SHADOW
        return super().pixelMetric(metric, option, widget)


__all__ = ["LaceStyle", "SCROLLBAR_MODES", "CONTRAST_LEVELS"]
