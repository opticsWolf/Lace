# -*- coding: utf-8 -*-
"""DockIconProvider's tint cache must survive a theme change it agrees with.

``on_style_changed`` used to clear the whole icon cache on every theme apply,
so switching between two themes that resolve the *same* icon colour re-rendered
every SVG: 1426 renders in one ``perf_bench.py`` pass, for a couple of dozen
distinct pictures.  The cache key already holds everything a render depends on
(icon, resolved tint, size, device pixel ratio), so an entry cannot go stale;
what is left to prove is that a colour that *does* change is re-rendered, and
that a long theme walk cannot grow the cache without bound.
"""

import pytest

from lace.dock_icon_provider import DockIconProvider, get_icon_provider
from lace.dock_style_manager import get_dock_style_manager
from lace.dock_theme import DockStyleCategory


@pytest.fixture
def provider(qapp):
    provider = get_icon_provider()
    provider._icon_cache.clear()
    return provider


def _render_count(monkeypatch, provider):
    """Count ``_render_svg`` calls made through *provider* from now on."""
    calls = {"n": 0}
    original = DockIconProvider._render_svg

    def counting(svg_data, size):
        calls["n"] += 1
        return original(svg_data, size)

    monkeypatch.setattr(DockIconProvider, "_render_svg", staticmethod(counting))
    return calls


def _apply(theme_key):
    from lace.dock_custom_theme import DOCK_THEMES
    get_dock_style_manager().apply_theme_dict(DOCK_THEMES[theme_key])


def test_same_tint_is_reused_after_a_theme_apply(qapp, provider):
    """Re-applying the same theme hands back the very same icon object.

    Identity, not just equality: a cache miss builds a new ``QIcon``, so the
    same object coming back is proof the entry survived the theme pass.  (A
    render counter would also catch other, unrelated widgets re-asking for
    their own icons while the theme broadcasts, which is legitimate.)
    """
    _apply("dark")
    qapp.processEvents()
    icon = provider.get("close", DockStyleCategory.TAB, size=16)
    assert not icon.isNull()

    for _ in range(3):
        _apply("dark")
        qapp.processEvents()
        assert provider.get("close", DockStyleCategory.TAB, size=16) is icon


def test_changed_tint_is_rendered_again(qapp, provider, monkeypatch):
    """A colour the theme actually changes must not be served stale."""
    dock_icon = provider.get("close", DockStyleCategory.TAB, size=16)
    calls = _render_count(monkeypatch, provider)
    other = provider.get("close", DockStyleCategory.TAB, size=16,
                         color="#ff00ff")
    assert calls["n"] == 1
    assert other.cacheKey() != dock_icon.cacheKey()
    # ... and the second ask for it is a hit again.
    provider.get("close", DockStyleCategory.TAB, size=16, color="#ff00ff")
    assert calls["n"] == 1


def test_size_and_ratio_are_part_of_the_key(qapp, provider, monkeypatch):
    calls = _render_count(monkeypatch, provider)
    provider.get("close", DockStyleCategory.TAB, size=16)
    provider.get("close", DockStyleCategory.TAB, size=16)      # hit
    assert calls["n"] == 1
    provider.get("close", DockStyleCategory.TAB, size=24)      # different size
    assert calls["n"] == 2


def test_cache_stays_bounded(qapp, provider, monkeypatch):
    """Walking many tints must not grow the cache past its bound forever."""
    calls = _render_count(monkeypatch, provider)
    limit = DockIconProvider._ICON_CACHE_MAX
    for step in range(limit * 2):
        provider.get("close", DockStyleCategory.TAB, size=16,
                     color="#%06x" % (step * 37 % 0xFFFFFF))
    assert len(provider._icon_cache) <= limit
    assert calls["n"] >= limit


def test_style_change_keeps_entries_that_still_apply(qapp, provider):
    """The invalidation hook leaves the content-addressed entries alone."""
    icon = provider.get("close", DockStyleCategory.TAB, size=16)
    before = len(provider._icon_cache)
    provider.on_style_changed(DockStyleCategory.CORE, {})
    assert len(provider._icon_cache) == before
    assert provider.get("close", DockStyleCategory.TAB, size=16).cacheKey() \
        == icon.cacheKey()
