# -*- coding: utf-8 -*-
# Lace: Advanced PySide6 Docking System
# Copyright (c) 2026 opticsWolf
#
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of Lace.
# Licensed under the Apache License, Version 2.0.


import copy
import json
import logging
from dataclasses import fields
from functools import lru_cache
from pathlib import Path
from typing import Dict, Any, List, Optional, Set, Tuple, Union
from weakref import WeakSet

from PySide6.QtCore import QObject, Signal

from lace.dock_theme import (
    DockStyleCategory, DockCoreStyleSchema, DockTabStyleSchema,
    DockTitleBarStyleSchema, DockSidebarStyleSchema,
    DockSidePanelStyleSchema, DockSplitterStyleSchema, DockOverlayStyleSchema,
    DockPanelStyleSchema, deep_to_qcolor
)

logger = logging.getLogger(__name__)


# -------------------------------------------------------------------------
# The default theme
# -------------------------------------------------------------------------
#: The theme name that stands for "whatever the default is" rather than for a
#: preset of its own.  ``apply_theme("default")`` applies the default theme,
#: and menus list only the real presets.
DEFAULT_THEME_ALIAS = "default"

#: What the default resolves to: a preset key or a JSON theme file.  Change it
#: with :func:`set_default_theme` or a settings file (:func:`load_settings`).
_default_source: Union[str, Path] = "dark"
_default_tokens: Optional[Dict[DockStyleCategory, Dict[str, Any]]] = None


def _resolve_theme_source(source: Union[str, Path]) -> Dict[DockStyleCategory, Dict[str, Any]]:
    """Theme tokens for a preset key or a JSON theme file path."""
    from lace.dock_custom_theme import DOCK_THEMES
    if isinstance(source, str) and source in DOCK_THEMES:
        return DOCK_THEMES[source]
    path = Path(source)
    if path.suffix.lower() == ".json" and path.is_file():
        from lace.theme_models import load_theme_json
        return load_theme_json(path)
    raise ValueError(
        f"default theme {str(source)!r} is neither a preset nor a JSON theme file")


def default_theme_tokens() -> Dict[DockStyleCategory, Dict[str, Any]]:
    """The default theme's tokens: the look before any theme is applied, and
    the floor every theme is applied over, so a partial theme dict takes its
    missing tokens from here."""
    global _default_tokens
    if _default_tokens is None:
        _default_tokens = _resolve_theme_source(_default_source)
    return _default_tokens


def get_default_theme() -> Union[str, Path]:
    """The preset key or JSON theme file the default resolves to."""
    return _default_source


def set_default_theme(source: Union[str, Path]) -> None:
    """Point the default at a preset key (``"mocha"``) or a JSON theme file.

    Raises ``ValueError`` for anything else, leaving the default unchanged.  A
    manager currently showing the default switches to the new one at once.
    """
    global _default_source, _default_tokens
    tokens = _resolve_theme_source(source)
    _default_source, _default_tokens = source, tokens
    manager = DockStyleManager._instance
    if manager is not None and manager.current_theme == DEFAULT_THEME_ALIAS:
        manager.apply_theme(DEFAULT_THEME_ALIAS)


def load_settings(path: Union[str, Path]) -> Dict[str, Any]:
    """Read a Lace settings file (JSON) and apply what it sets.

    Recognised keys:

    - ``"default_theme"``: a preset key, or a JSON theme file path; a relative
      path is taken relative to the settings file.

    Returns the parsed settings, so an app can keep its own keys in the same
    file.
    """
    path = Path(path)
    settings = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(settings, dict):
        raise ValueError(f"{path}: settings must be a JSON object")
    source = settings.get("default_theme")
    if source is not None:
        from lace.dock_custom_theme import DOCK_THEMES
        if source not in DOCK_THEMES and not Path(source).is_absolute():
            source = path.parent / source
        set_default_theme(source)
    return settings


_SCHEMA_MAP: Dict[DockStyleCategory, type] = {
    DockStyleCategory.CORE:      DockCoreStyleSchema,
    DockStyleCategory.TAB:       DockTabStyleSchema,
    DockStyleCategory.TITLE_BAR: DockTitleBarStyleSchema,
    DockStyleCategory.SIDEBAR:   DockSidebarStyleSchema,
    DockStyleCategory.SIDEPANEL: DockSidePanelStyleSchema,
    DockStyleCategory.SPLITTER:  DockSplitterStyleSchema,
    DockStyleCategory.OVERLAY:   DockOverlayStyleSchema,
    DockStyleCategory.PANEL:     DockPanelStyleSchema,  # <--- Added to map
}

#: The declared type every colour token uses. Matching on the exact annotation
#: rather than a substring matters: PANEL.content_margin is declared
#: Union[int, float, List[int], Tuple[int, ...]] and *contains* List[int]
#: without being a colour.
_COLOR_ANNOTATIONS = frozenset((
    Optional[List[int]],
    "Optional[List[int]]",
    "typing.Optional[typing.List[int]]",
))


@lru_cache(maxsize=None)
def _color_fields(schema_type: type) -> frozenset:
    """Names of the fields on *schema_type* that hold a colour."""
    return frozenset(
        f.name for f in fields(schema_type)
        if f.type in _COLOR_ANNOTATIONS or str(f.type) in _COLOR_ANNOTATIONS
    )


def _coerce(schema: Any, key: str, value: Any) -> Any:
    """Convert *value* for storage, by what the field is rather than how it looks.

    deep_to_qcolor() used to run on every token, and its is_color_list() decides
    purely by shape — "a list/tuple of 3 to 4 numbers". A CSS-style
    content_margin of [6, 4, 6] is exactly that shape, so it was stored as a
    QColor and DockWidget.refresh_style() then matched neither the numeric nor
    the list branch and silently fell back to a uniform margin.
    """
    if key in _color_fields(type(schema)):
        return deep_to_qcolor(value)
    return value


@lru_cache(maxsize=None)
def _field_names(schema_type: type) -> tuple:
    """The field names of a schema, in declaration order.

    Used to fingerprint the live theme (see
    :meth:`DockStyleManager._state_signature`), which runs once per theme
    apply, so the field walk itself is done once per schema type.
    """
    return tuple(f.name for f in fields(schema_type))


def _create_default_schema(category: DockStyleCategory) -> Any:
    schema = _SCHEMA_MAP[category]()
    defaults = default_theme_tokens()
    if category in defaults:
        for key, val in copy.deepcopy(defaults[category]).items():
            # setattr on a non-slotted dataclass *creates* attributes that are
            # not fields, so an undeclared token here would become a "ghost":
            # visible to get(), invisible to get_all(), which iterates fields().
            if not hasattr(schema, key):
                logger.warning(
                    "Default theme sets unknown token %s.%s — ignored. "
                    "Declare it as a field on %s.",
                    category.name, key, type(schema).__name__
                )
                continue
            # Store colours natively as QColor (converted once here) so reads
            # are free; geometry and typography pass through unchanged.
            setattr(schema, key, _coerce(schema, key, val))
    return schema


def _invalidate_derived_caches() -> None:
    """Drop the colour-derived caches other modules keep, before a broadcast.

    ``dock_chrome.backdrop_color`` memoises "the colour behind this widget",
    an ancestor's chrome fill, on every widget that paints a corner cap.  Only
    a theme change can move it, and this runs on the way into every one — the
    whole-theme path and the single-category one — so no subscriber has to
    remember to ask.  Imported here rather than at module scope: dock_chrome
    imports the style categories, and the manager is the lower layer.
    """
    from lace.dock_chrome import invalidate_backdrop_cache
    invalidate_backdrop_cache()


class DockStyleManager(QObject):
    """
    Central manager for visual styles across the docking framework.
    Designed to easily interface with external style systems (like Weave).
    """
    style_changed = Signal(object, dict)
    
    _instance: Optional['DockStyleManager'] = None
    
    @classmethod
    def instance(cls) -> 'DockStyleManager':
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance
    
    def __init__(self):
        super().__init__()
        self._schemas: Dict[DockStyleCategory, Any] = {
            cat: _create_default_schema(cat) for cat in DockStyleCategory
        }
        self._subscribers: Dict[DockStyleCategory, WeakSet] = {
            cat: WeakSet() for cat in DockStyleCategory
        }
        self._dict_cache: Dict[DockStyleCategory, Optional[Dict[str, Any]]] = {
            cat: None for cat in DockStyleCategory
        }
        self._suppress_signals = False
        # Monotonic counter bumped on every mutation; lets consumers cache
        # resolved colour snapshots and invalidate them cheaply (see
        # dock_palette_bridge.resolve_dock_colors).
        self.generation = 0
        # The preset last applied by name, "default" at start-up, None after
        # a theme dict of unknown origin.
        self.current_theme: Optional[str] = DEFAULT_THEME_ALIAS
        # Fingerprint of the token state the subscribers were last told about;
        # None until the first apply, so that one always broadcasts.
        self._applied_signature: Optional[tuple] = None

    def _reset_to_defaults(self) -> None:
        """Resets all schemas back to the default theme (see set_default_theme)."""
        self._schemas = {
            cat: _create_default_schema(cat) for cat in DockStyleCategory
        }
        for cat in DockStyleCategory:
            self._dict_cache[cat] = None
        self.generation += 1

    def apply_theme(self, theme_name: str) -> bool:
        """
        Applies a named theme from dock_custom_theme.py. 
        Resets to defaults before applying overrides so that missing keys revert cleanly.
        """
        from lace.dock_custom_theme import DOCK_THEMES
        if theme_name == DEFAULT_THEME_ALIAS:
            # The default is the reset floor itself, so nothing goes on top.
            ok = self.apply_theme_dict({})
        elif theme_name in DOCK_THEMES:
            ok = self.apply_theme_dict(DOCK_THEMES[theme_name])
        else:
            logger.warning(f"Theme '{theme_name}' not found in DOCK_THEMES.")
            return False
        self.current_theme = theme_name
        return ok

    def _state_signature(self) -> tuple:
        """A value fingerprint of every token in every category.

        Token values are compared, not object ids: a ``QColor`` read out of a
        schema is the live object, and two applies build new ones for the same
        colour, so identity would report a difference on every pass.
        """
        return tuple(
            (category, tuple(getattr(self._schemas[category], name)
                             for name in _field_names(type(self._schemas[category]))))
            for category in DockStyleCategory
        )

    def apply_theme_dict(self, theme_data: Dict[DockStyleCategory, Dict[str, Any]]) -> bool:
        """
        Applies a complete theme dict (``{DockStyleCategory: {token: value}}``) such as
        those produced by :func:`dock_theme.build_theme` or ``load_theme_json``.
        Resets to defaults before applying overrides so that missing keys revert cleanly.
        Re-applying the theme that is already live notifies nobody: every
        subscriber would rebuild the same sheet, palette and icons, and the
        window would repaint to the same pixels.  That is a common path — a
        settings dialog re-applying the current preset, or ``ThemeManager``
        syncing on every OS ``PaletteChange`` — so the whole broadcast is
        skipped when the resulting tokens are the ones already applied.
        """
        self.current_theme = None  # apply_theme names it again afterwards
        # Suppress signals during the piecemeal update
        self._suppress_signals = True
        try:
            self._reset_to_defaults()
            for category, changes in theme_data.items():
                self.update(category, **changes)
        finally:
            self._suppress_signals = False

        signature = self._state_signature()
        if signature == self._applied_signature:
            return True

        # Force a single full broadcast of all categories to ensure everything refreshes
        try:
            self._broadcast_every_category()
        except BaseException:
            # A subscriber raised, so the broadcast did not finish: forget the
            # fingerprint, or the retry would be skipped as "already applied"
            # and leave the remaining subscribers on the old theme for good.
            self._applied_signature = None
            raise
        self._applied_signature = signature

        return True

    def _broadcast_every_category(self) -> None:
        """Tell every subscriber once that the whole theme changed.

        A subscriber is registered for the categories it *reads*, so a widget
        reading PANEL and CORE used to be called twice per switch — once per
        category — and one registered for eight categories eight times.  The
        ones that debounce (``DockStyled.on_style_changed``) turned the extra
        calls into a cheap flag test, but a subscriber that restyles
        immediately (``DockMenuBarStyler``) rebuilt the same stylesheet and
        palette once per category, and every caller paid for the per-category
        ``get_all()`` copies in between.

        So: gather the subscribers first, then dispatch one call each, with the
        changes of every category it subscribed to merged into one dict.  The
        ``category`` handed to a multi-category subscriber is the first one it
        registered for — a category it asked for, and one whose tokens are in
        the merged dict.  ``style_changed`` keeps its per-category emission, so
        signal consumers see exactly what they saw before.
        """
        pending: Dict[int, list] = {}
        _invalidate_derived_caches()
        for category in DockStyleCategory:
            qt_changes = self.get_all(category)
            self.style_changed.emit(category, qt_changes)
            for subscriber in list(self._subscribers[category]):
                key = id(subscriber)
                entry = pending.get(key)
                if entry is None:
                    # The dict holds the subscriber alive for the duration of
                    # the broadcast, so id() cannot be recycled mid-loop.
                    pending[key] = [subscriber, category, dict(qt_changes)]
                else:
                    entry[2].update(qt_changes)
        for subscriber, category, changes in pending.values():
            self._dispatch(subscriber, category, changes)

    def register(self, subscriber: Any, category: DockStyleCategory) -> None:
        self._subscribers[category].add(subscriber)
        
    def unregister(self, subscriber: Any, category: Optional[DockStyleCategory] = None) -> None:
        if category is not None:
            self._subscribers[category].discard(subscriber)
        else:
            for sub_set in self._subscribers.values():
                sub_set.discard(subscriber)
                
    def get(self, category: DockStyleCategory, key: str, default: Any = None) -> Any:
        """Read one token.

        .. warning::
           The returned ``QColor`` is the live theme object, not a copy.
           Mutating it (``setAlpha``, ``setRgb``, …) corrupts the theme for
           every consumer in the process. Wrap it — ``QColor(value)`` — before
           changing anything. Copying here instead was rejected: this sits on
           the per-widget refresh path.
        """
        # Values are stored natively (QColor for colours, scalars otherwise),
        # so reads need no conversion.
        schema = self._schemas.get(category)
        if schema and hasattr(schema, key):
            value = getattr(schema, key)
            return value if value is not None else default
        return default

    def get_all(self, category: DockStyleCategory) -> Dict[str, Any]:
        """Every token in *category* as a dict.

        The dict is a fresh copy, but its values are **not** — see the warning
        on :meth:`get`. Treat the colours as read-only.
        """
        if self._dict_cache[category] is None:
            schema = self._schemas[category]
            self._dict_cache[category] = {f.name: getattr(schema, f.name) for f in fields(schema)}
        return dict(self._dict_cache[category])

    def update(self, category: DockStyleCategory, **kwargs) -> Set[str]:
        schema = self._schemas.get(category)
        if not schema:
            return set()

        changed = set()
        for key, value in kwargs.items():
            # Grouped sugar: button={"hover_bg": x, "size": 20} expands to the flat
            # tokens button_hover_bg / button_size. Schema fields are always flat
            # scalars/colours, so a dict value unambiguously means a group.
            if isinstance(value, dict):
                for sub_key, sub_val in value.items():
                    self._set_field(schema, f"{key}_{sub_key}", sub_val, changed)
                continue
            self._set_field(schema, key, value, changed)

        if changed:
            self._dict_cache[category] = None
            self.generation += 1

            if not self._suppress_signals:
                # The screen now differs from the last applied theme, so a
                # later apply_theme_dict() must broadcast even if it lands
                # on that same theme again.
                self._applied_signature = None
                qt_changes = {k: self.get(category, k) for k in changed}
                self._notify_subscribers(category, qt_changes)
                    
        return changed

    def _set_field(self, schema: Any, key: str, value: Any, changed: Set[str]) -> None:
        """Coerce and write one flat field; record it in ``changed`` if it moved."""
        if not hasattr(schema, key):
            logger.warning("Theme sets unknown token %s on %s — ignored.",
                           key, type(schema).__name__)
            return
        # Convert colours to QColor once, on write.
        store_value = _coerce(schema, key, value)
        if getattr(schema, key) != store_value:
            setattr(schema, key, store_value)
            changed.add(key)

    def _notify_subscribers(self, category: DockStyleCategory, changes: Dict[str, Any]) -> None:
        """Internal helper to safely broadcast updates to all listeners."""
        _invalidate_derived_caches()
        self.style_changed.emit(category, changes)
        for subscriber in list(self._subscribers[category]):
            self._dispatch(subscriber, category, changes)

    def _dispatch(self, subscriber: Any, category: DockStyleCategory,
                  changes: Dict[str, Any]) -> None:
        """Hand one category's changes to one subscriber, guarding dead objects."""
        # Guard against dead C++ objects
        if isinstance(subscriber, QObject):
            try:
                _ = subscriber.objectName()
            except RuntimeError:
                return
        try:
            if hasattr(subscriber, 'on_style_changed'):
                subscriber.on_style_changed(category, changes)
            elif hasattr(subscriber, 'refresh_style'):
                subscriber.refresh_style()
        except RuntimeError as e:
            # Only the deleted-C++-object case is swallowed.  A blanket
            # ``except Exception`` here turned every bug in a
            # refresh_style() into a log line and a widget that quietly
            # kept its old colours; those propagate now.
            logger.error(f"Subscriber notification failed: {e}")

# Convenience Functions
def get_dock_style_manager() -> DockStyleManager:
    return DockStyleManager.instance()

def apply_dock_theme(theme_name: str) -> bool:
    return DockStyleManager.instance().apply_theme(theme_name)


def _label(key: str) -> str:
    """``"tokyo_night"`` -> ``"Tokyo Night"``."""
    return key.replace("_", " ").title()


def theme_choices() -> List[Tuple[str, str]]:
    """``(label, key)`` for every built-in theme, in presentation order.

    For building a flat themes menu: pair each label with
    :func:`apply_dock_theme`.  Derived from ``DOCK_THEMES`` so a menu cannot
    fall behind the presets -- every hand-written copy of this list in the
    demos had gone stale.

    The order is ``THEME_GROUPS``' order flattened, so even a flat menu keeps
    each family together and its members in dark-neutral-light order.  Prefer
    :func:`theme_groups` where submenus are an option: thirty-seven entries in
    one list is a scroll, and it hides which of them are variants of which.
    """
    return [choice for _, choices in theme_groups() for choice in choices]


def theme_groups() -> List[Tuple[str, List[Tuple[str, str]]]]:
    """``(group label, [(label, key), ...])`` for every built-in theme.

    The grouping a themes menu should be built from -- one submenu per pair,
    in order.  See ``THEME_GROUPS`` in ``dock_custom_theme`` for what the
    groups mean and why the order inside them is not alphabetical.

    Only real presets are listed: ``"default"`` is an alias for whichever of
    them :func:`set_default_theme` chose, not an entry of its own.  A preset in
    ``DOCK_THEMES`` without a group heads the first group rather than being
    dropped, so it is merely misfiled in the menu instead of missing from it.
    """
    from lace.dock_custom_theme import DOCK_THEMES, THEME_GROUPS

    grouped = {key for keys in THEME_GROUPS.values() for key in keys}
    orphans = [key for key in DOCK_THEMES if key not in grouped]

    out: List[Tuple[str, List[Tuple[str, str]]]] = []
    for index, (title, keys) in enumerate(THEME_GROUPS.items()):
        members = (orphans if index == 0 else []) + [
            key for key in keys if key in DOCK_THEMES]
        out.append((title, [(_label(key), key) for key in members]))
    return out


from lace.theme_manager import ThemeManager
__all__ = [
    "DockStyleCategory", "DockStyleManager", "get_dock_style_manager",
    "apply_dock_theme", "theme_choices", "theme_groups", "ThemeManager",
    "DEFAULT_THEME_ALIAS", "default_theme_tokens", "get_default_theme",
    "set_default_theme", "load_settings",
]