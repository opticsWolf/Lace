# Changelog

All notable changes to Lace are recorded here.  Versions follow
[Semantic Versioning](https://semver.org/); Lace is pre-1.0, so removals from
the public API happen in minor/patch releases rather than being deprecated
through a cycle.

## [0.10.2] — 2026-12-16

Performance release: no visual change. All 37 presets render byte-identical
before and after, both when started in a theme and when switched to it live.
Measured with `dev_smoke/perf_bench.py --lace-style` (offscreen):

| Scenario            | 0.10.1           | 0.10.2           |
|---------------------|------------------|------------------|
| Theme switch        | 40.0 ms / theme  | ~25–27 ms / theme |
| Resize (12 areas)   | 19.9 ms / frame  | ~15.5 ms / frame |

### Added

- `lace._debug.perf`: opt-in probes for a live app. `LagWatchdog` logs
  event-loop stalls, and `EventCounter` logs the busiest paint/layout
  receivers. `LACE_PERF_DEBUG=1` with `install_from_env(app)` turns both on.
  Neither is imported by `lace` itself.
- `dev_smoke/perf_bench.py`: `sidebar`, `drag` and `idle` scenarios, `--json`
  output and `--only` to run a subset.

### Changed

- Colour conversions in `color_science` are memoised (bounded caches; public
  return types unchanged).
- Application-wide event filters return early for event types they ignore.
  The sidebar's outside-click filter is installed only while the overlay is
  shown.
- Hot paint, input and `sizeHint` paths use fully qualified Qt enums.
- `DockSplitterHandle.sizeHint` is cached until the theme, font, style or
  orientation changes.
- Static outline paths (tabs, rounded cards, corner caps) are cached per size
  and translated, instead of being rebuilt on every paint. The colour behind a
  corner cap is memoised per widget.
- `LaceStyle` memoises the few base-style answers it only passes through.
- Theme switching: each style subscriber is notified once per switch, not once
  per category. Re-applying the theme that is already live is skipped. No-op
  restyles (tab label stylesheet, fonts, menu bar sheet, title bar
  geometry/icons/tool tips) write nothing.
- The icon tint cache is no longer flushed on every theme apply.
- `WA_OpaquePaintEvent` is set on the frameless title bar and the sidebar tab
  bar when their fill is opaque.

### Fixed

- The frameless title bar's opaque-fill check no longer fails when the theme
  has no title-bar colour (it read a `QBrush` as a `QColor`).

## [0.10.1] — 2026-11-15

### Fixed

- Tab scroll arrows now appear only when at least two tabs are visible. A lone tab keeps its
  normal eliding minimum instead of the cramped minimum, so it can shrink to fit rather than
  being clipped with no arrows to reveal the rest. Hidden tabs from closed docks no longer
  count towards the arrow condition.

## [0.10.0] — 2026-11-15

### Added

- `DockWidget.description` and `description_changed`, composed into tab and sidebar tooltips.
  A tab tooltip appears automatically only when the title is elided or a description is set.
- Automatic `‹` / `›` tab scroll arrows (`DockFlags.dock_area_has_tab_scroll_buttons`, default
  on). Tabs stop shrinking at twice their eliding width so the arrows become useful before the
  two-character layout minimum.
- `demos/demo_app_overflow.py` for exercising overflow arrows, descriptions, icon-only tabs and
  live flag changes.
- `DockManager.sidebar_hover_delay`, `sidebar_hide_delay` and `sidebar_switch_delay`, plus the
  matching `SidebarManager` properties. The default hover delay is 150 ms; 0 opens immediately,
  and clicks are never delayed.

### Changed

- `LaceStyle` now gives `QTabWidget` tabs a selected accent tint of 12 %, rising to 18 % while
  the selected tab is hovered, with the existing 2 px accent underline. Unselected hover uses a
  slight lighten/darken of the tab-bar surface instead of the accent. Previously the selected
  tab kept the window colour, so only the underline distinguished it.
- Tab hover now enables `WA_Hover` on the `QTabBar` at its first paint and repaints the whole bar
  on pointer transitions. Qt's tab bar does not request hover events itself and can leave the
  previous tab's hover fill behind when moving directly to an adjacent tab.
  *Qt 6 workaround:* observed on Qt 6.11.2; re-checked against Qt 6.12.0 and the current
  6.12.1 branch, where the same `State_MouseOver`/`hoverRect` logic remains (the 6.12 hover
  fix, QTBUG-146116, only covers vertical tabs). Revisit and remove the tracker/pointer
  fallback if a future Qt release fixes horizontal `QTabBar` hover-state tracking.
- The default sidebar hover delay is now **150 ms** (hide 400 ms, switch 150 ms). Set any of
  the three delays to 0 to make that transition immediate.

### Fixed

- A sidebar tab strip no longer blocks window-edge resizing. Its window-facing edge carries a
  3 px transparent grip that starts a system resize, so frameless windows stay resizable where
  the sidebar meets the window border.
- Title-bar right-click tab lists now use each dock's own icon (falling back to the tab-list
  glyph, then the window/application icon) instead of the same generic tab icon for every dock.
- `QDateEdit` and `QDateTimeEdit` calendar popups now use the rounded themed popup panel,
  soft shadow and rounded accent nav bar, with antialiased bottom corners.
- Frameless main windows now re-activate the `QMainWindow` layout after title-bar/menu-widget
  changes, native state changes, screen/DPI changes and native-handle recreation. A layout pass
  during `setMenuWidget()` could leave the central widget at `y=0`, under the still-visible custom
  title bar, until the next manual resize.
- Selecting a tab beyond the visible strip now scrolls it into view after layout.
- The mouse wheel over a tab now scrolls the center tab strip and sidebar, not just the empty
  strip or the arrows.
- The title-bar right-click tab list now follows `DockManager.menu_insertion_order`:
  `by_spelling` sorts alphabetically, `by_insertion` keeps tab-strip order.
- Sidebar tab tooltips follow title and description changes.

## [0.9.7] — 2026-10-04

### Changed

- `QCompleter` popups are rounded with a soft shadow, like menus and combo lists. The panel
  keeps the field's left edge and width, is placed again as the list grows and shrinks while
  typing, and grows upward when the popup opens above the field.

### Fixed

- Deleting a dock that never reached a `DockManager` after giving it an icon no longer
  corrupts the heap when it is garbage-collected (Windows `0xc0000374`). The gap beside a
  tab's icon is now a fixed-width widget instead of a layout-created `QSpacerItem` that the tab
  held a Python wrapper on. The tab's layout is unchanged.

## [0.9.6] — 2026-10-04

### Changed

- Menu and combo-box popup corners follow the chassis. Their radius sits a third of the way
  from `control_radius` to the dock cards' `corner_radius`,
  `control + (corner - control) / 3`, rounded to whole pixels and never below
  `control_radius`: 4 px on the classic basics (4 / 4), 6 px on the neo ones (4 / 10).
  Popups were `control_radius + 2`, 6 px on every theme. `LaceStyle` takes a new
  `corner_radius` token, which `DockThemeBridge` passes from the theme.

## [0.9.5] — 2026-10-03

### Fixed

- Opening any Lace dialog on a dock window (`dialogs.get_text`, `information` and the
  other helpers, or a `FramelessLaceDialog(parent)`) no longer freezes the docks until
  restart. The dialog's `winId()` made its sibling, the root dock container, a native
  window, which loses the docks' mouse input. `DockManager` now sets
  `Qt.AA_DontCreateNativeWidgetSiblings`, also with `native_frames=False`.

### Deprecated

Duplicate names for the same call. Each still works but warns with a
`DeprecationWarning` naming its replacement, and will be removed in a later version.

- `DockWidget.is_pinned()`: use `is_in_sidebar()`.
- `SideTabBar.tab_count()`: use `count()`, as on `DockAreaTabBar`.
- `SidebarManager.focus_sidebar(area)`: use `toggle_sidebar(area)`; it only ever toggled.
- `SideBarContainer._update_resize_margins()`: use `_update_layout_margins()`.

## [0.9.4] — 2026-10-03

### Fixed

- A sidebar whose window was deleted before the sidebar first showed no longer raises
  `RuntimeError` ("Internal C++ object (VerticalTabButton) already deleted") from its deferred
  show.

## [0.9.3] — 2026-10-03

### Fixed

- Removing a pinned dock with `remove_dock_widget()` left its sidebar tab behind, holding a
  dangling pointer to the deleted dock; the next layout restore could crash on it. The dock is
  now released from its sidebar first, a pinned dock deleted any other way cleans up after
  itself, and sidebar tabs no longer read a deleted dock.
- Restoring a layout that has a pinned dock docked left it docked *and* pinned. The layout's
  sidebar state is now authoritative: every pinned dock is released before the restore, and
  only the docks the layout pins are pinned again.
- `pin_widget()` added another tab on each call, and pinning to the other side left the old
  tab; restoring a pinned layout repeatedly piled up tabs the same way. Pinning a pinned dock
  again is a no-op, and pinning it to another side moves its tab.
- A pinned dock's closed flag was saved but not restored. A closed pinned dock now comes back
  closed, with its tab hidden; pinning a closed dock keeps its tab hidden.
- `pin_widget()` pinned docks without `DockWidgetFeature.pinnable`, which `unpin_widget()` then
  refused to unpin. It now refuses them too; the host can still put one in a sidebar with
  `add_sidebar_widget()`, where it stays locked.

### Added

- `DockManager.set_sidebar_areas(areas)` / `sidebar_areas()`: the sides sidebars may use.
  Pinning never makes a sidebar outside the allow-list, and a layout restores a pin on a
  disallowed side to the closest allowed one. Setting it also creates the sidebars, which
  turns pinning on. The default allows all four sides.
- `DockManager.pin_dock_widget()`, `unpin_dock_widget()`, `is_dock_widget_pinned()` and
  `pinned_dock_widgets()`.
- `DockSignals.dock_pinned_changed(dock_widget, area or None)`, emitted when a dock is pinned,
  moved to another sidebar or unpinned, and once per changed dock after a layout restore.
- `SidebarManager.release_widget()` takes a dock out of its sidebar without docking it.

### Changed

- `SidebarManager.pin_widget()` returns whether the dock is pinned, and takes `force=True` to
  pin a dock without `pinnable`.

## [0.9.2] — 2026-10-03

### Fixed

- The native-frame theme no longer turns widgets into native windows. A widget shown before it
  had a parent was a window for a moment; when it was put into a layout, Qt sent it
  `WinIdChange` after its handle was gone, and `apply_native_frame` called `winId()`, which
  created a native handle for good. Qt then made the widget's ancestors and their siblings
  native, and the dock title bars stopped taking clicks for the rest of the session.
  `apply_native_frame` now reads the handle with `internalWinId()` and never creates one.
- Widgets embedded in a `QGraphicsScene` are no longer themed: they are windows only to Qt and
  have no OS frame.
- Toggling `chromeless_float` on a floating dock no longer makes the host window's widgets
  native. The float re-themed its frame after the window-flag change through `winId()`,
  which hit the same fault as above.
- `DockManager(native_frames=False)` now leaves floating docks' frames alone too, as
  documented. A float used to theme its own title bar after a window-flag change (such as
  turning `chromeless_float` off), so its frame changed colour although the option was off.

### Added

- `lace.native_frame.native_frame_theme_installed()`: whether the frame theme is in effect.

### Changed

- `apply_native_frame` on a window that has no native handle yet (never shown) returns False
  and does nothing; the window is themed when it is shown.

## [0.9.1] — 2026-10-02

### Changed

- Framed scroll areas are rounded without painting over their corners. The old `FrameCap`
  overlay (`lace/style/_frame_cap.py`, removed) painted the corners with a guessed backdrop
  colour. That guess failed over gradients, and under a translucent window such as a
  `QGraphicsProxyWidget`'s root, where the corners came out black. `RoundedArea`
  (`lace/style/_rounded_area.py`) turns off the viewport's own fill and paints it as a rounded
  shape beneath. It then masks the viewport, scroll bars and corner widget to the rounded inside,
  so the corners show whatever is really behind the area. The viewport's fill comes back on
  unpolish.

## [0.9.0] — 2026-10-01

### Added

- `lace.frameless_dialog.FramelessLaceDialog`: a frameless `QDialog` with the main window's
  themed title bar, following theme switches live. `buttons="close"` / `"min_close"` / `"all"`
  picks the title-bar buttons (and, on Windows, whether Snap may maximize it);
  `resizable=False` fixes the size to the content. Content goes in `contentLayout()` or
  `setContentWidget()`. Sizes to its content and centres on the parent at first show.
- `lace.dialogs`: themed drop-ins for Qt's static dialogs, returning what Qt returns.
  `information`, `question`, `warning`, `critical`, `message` and `about` for message boxes;
  `get_text`, `get_multi_line_text`, `get_item`, `get_int`, `get_double`; `get_color`; and
  `get_open_file_name(s)`, `get_save_file_name`, `get_existing_directory`, which open the OS
  dialog unless `native=False`. `set_default_frameless(False)` routes every helper to Qt.
- `FramelessTitleBarStyler.dispose()`: unregisters the styler from the style manager. It runs
  when the styler's parent is destroyed, so closed dialogs and floats no longer leave a
  subscriber behind.
- The demos' Standard Editor has a "Dialog…" button opening `demos/demo_dialog.py`'s
  `NewLayerDialog`, a `FramelessLaceDialog` subclass with its own form.
- `docs/theming_and_geometry.md` §14 "Title Bars": the title-bar tokens, custom and system
  title bars, a platform table and the opt-outs. `docs/QUICK_REFERENCE.md` lists the
  dialog helpers.
- `screenshot_themes.py` captures `dialog_<theme>.png`, a message box over the main window.

### Changed

- `FramelessLaceMainWindow`, `FramelessLaceWindow` and `FramelessLaceDialog` share one
  constructor step (`_init_lace_chrome`). A failed default title-bar swap on the main window is
  now logged at debug level instead of raising, as on the floating window.
- `FramelessLaceMainWindow._register_titlebar_theme()` called twice disposes the first styler.
- Theme Studio's colour picker and the demos' message boxes and file dialogs use `lace.dialogs`.
- The README grid is retaken with the demo's new "Dialog…" button.

## [0.8.5] — 2026-10-01

### Added

- Native window frames follow the theme. Dialogs, message boxes, tool windows and the native
  floating container get the theme's title-bar colour, title text (dimmed while inactive) and
  outline on Windows 11, and its light/dark mode on Windows 10 (`lace.native_frame`).
  `DockManager` installs this for the application; `DockManager(native_frames=False)` leaves
  frames to the system, `install_native_frame_theme()` sets it up without a `DockManager`, and a
  window opts out with `setProperty("laceNativeFrame", False)`.
- `title_bar_colors()` / `TitleBarColors`: the title-bar colours of the active theme, read by
  both the custom title bar and the native frame.
- `outline_contrast` theme token (ThemeSpec, theme JSON, CORE, `LaceStyle.set_tokens`): the
  contrast level unfocused outlines are held to, `"auto"` (default) following `contrast`.
  Lets a theme keep outlines faint without lowering the focus ring's floor.

### Changed

- `FloatingDockContainer._apply_dwm_dark_frame(is_dark)` is now `_apply_native_frame()`, which
  sets caption, text and border colours as well as dark mode.
- Classic basics (`midnight` … `light`, not `*_neo`) keep their inactive outlines, faint, instead
  of dropping them: an unfocused area's frame is the border colour at alpha 85, and fields,
  views, buttons and containers are outlined at `outline_strength` 0.08 with
  `outline_contrast="low"` (was `field_outline` False). Focus outlines are unchanged.

## [0.8.4] — 2026-09-30

### Added

- `DockManager(parent, app_style=...)`: `"lace"` installs LaceStyle app-wide, any other
  name that Qt style. The default (`None`) still leaves the application's style to the host
  app; the dock theme sets the palette either way.
- `DockThemeBridge(..., install_style=False)`: colours only, the target keeps its style.
  It replaces `style_name=""` (see Removed). `style_name="lace"` names LaceStyle.

### Changed

- The README screenshot grid is taken from visible native windows (system font rendering,
  the display's own scale) with one dock area active, so the focus highlight shows;
  `dev_smoke/screenshot_themes.py` activates a dock area before each grab.

### Removed

- `DockThemeBridge(style_name="")`: use `install_style=False`. An empty name now raises
  `ValueError` saying so.
- `dock_theme_bridge.DOCK_WIDGET_STYLE`, the module-wide default for `style_name=None`.
  `None` always means LaceStyle; pass `style_name` per bridge, or
  `DockManager(app_style=...)`.

## [0.8.3] — 2026-09-30

### Fixed

- Group boxes and tab-widget panes lost their frame in themes with `field_outline=False`
  (all the basics). `field_outline` now drops only the outline of fields and views; containers
  keep theirs.

## [0.8.2] — 2026-09-30

### Changed

- **New basic themes.** The Basics group is now eight palettes -- `midnight`, `dark`,
  `mocha`, `slate`, `caramel`, `neutral`, `cream`, `light` -- on the classic 4px chassis, and
  a new **Basics Neo** group puts the same eight on the 10px neo card chassis (`*_neo`).
  `dark`, `light`, `neutral` and `midnight` keep their names with new palettes; `dark` and
  `light` follow VS Code's Modern themes.
- Dock area cards fill the ring around the title bar in the bar's colour, so title bars no
  longer show a lighter or darker edge; the title bar's top corners round at least as much
  as the tabs.
- On light canvases the surface separation targets are scaled by
  `theme_contrast.LIGHT_SURFACE_SCALE` (0.75), so very light themes can keep white fields.

### Added

- ThemeSpec `field_outline` (CORE token, `LaceStyle.set_tokens`): False drops the
  unfocused outline of input fields and framed views.
- ThemeSpec `keep_tint`: derived active text stops short of pure white or black, and zebra
  rows off a white input take the panel's tint.
- **Settable default theme.** `set_default_theme(source)` points `"default"` at a preset key
  or a JSON theme file; `get_default_theme()` reads it back, and `load_settings(path)` takes
  it from a JSON settings file (`{"default_theme": "mocha"}`). The default seeds the style
  schemas and is the floor every theme is applied over. `DockStyleManager.current_theme`
  names the theme last applied.

### Removed

- The `warm` preset; `mocha` is its successor. The former `dark`, `light`, `neutral` and
  `midnight` palettes are replaced.
- **`"default"` is no longer a theme of its own.** It is an alias for the default theme,
  `dark` unless set otherwise, so `apply_theme("default")` still works but menus
  (`theme_choices()`, `theme_groups()`) and `DOCK_THEMES` list only real presets.
  `dock_theme.BASE_DOCK_DEFAULTS`, the separate VS Code-style palette it used to be, is
  removed; use `dock_style_manager.default_theme_tokens()`.

## [0.8.1] — 2026-09-29

### Changed

- **Python 3.11 or newer is required.** Python 3.10 is no longer supported or tested. Its
  `enum.Flag` rejects flag values with bits outside the named members, so PySide6 raises
  `ValueError` reading Qt options such as a `QDial`'s `subControls` (all sub-controls but the
  tick marks). 3.11 added the `KEEP` boundary PySide6 uses to accept them.

### Added

- **LaceStyle chrome** (`lace/style/_chrome.py`):
  - splitter handles with a faint, round-ended grip that turns accent and
    grows by 2 px on hover; the new theme keyword `splitter_length`
    (default 50) sets its length;
  - vector tab close buttons with a hover wash;
  - flat `QFrame` lines and boxes, with no bevels;
  - toolbar handles, separators and size grips as flat lines in the muted
    text colour;
  - `QCalendarWidget` weekends in the theme's accent instead of red.
- **Rounded menus and combo box popups**: translucent, frameless popup
  windows with a rounded fill and outline over a soft painted shadow, and
  padding so rows clear the corners. Panels land where Qt places the popup.
  Square, with no shadow, when `control_radius` is 0.
- **Flat `QDial`**: a round groove, an accent value arc, a round knob and
  muted notches.
- **Demo panels** show everyday widgets (buttons, checks, group boxes,
  tables, splitters, calendars) so themes are easier to compare.
- **Active edge strip**: `TITLE_BAR.active_edge_width` draws a strip in `active_edge_color`
  (the bright accent) along the top of the focused dock area's title bar, over its tabs, as in
  VS Code. The width now defaults to 0, so the strip is off until a theme sets one.
- **Italic and underlined labels**: `TAB.font_italic` / `font_underline` style the dock tab
  labels, and `TITLE_BAR.font_italic` / `font_underline` the frameless window title.
- **Bold open sidebar tab**: `SIDEBAR.tab_active_font_weight` sets the open tab's label
  weight. It now defaults to None, which keeps `tab_font_weight`. Sidebar tabs are sized for
  the wider of the two weights, so opening one doesn't change its length.

### Fixed

- **Menu section headers** (`QMenu.addSection`) show their title in muted
  text with the line after it; LaceStyle drew them as a bare line before.

### Removed

- **Unused style tokens**: these were declared but no widget read them:
  - `CORE`: `font_family`, `font_size`, `font_weight`, `font_italic`, `font_underline`
  - `PANEL`: `border_width`, `corner_radius`, `padding`, `margin` (the dock area reads
    `CORE`'s, which `ThemeSpec.corner_radius` / `border_width` still set)
  - `TAB`: `padding`
  - `TITLE_BAR`: `bg_active`, `corner_radius`, `padding`
  - `SIDEBAR`: `corner_radius`, `margin`, `tab_padding`

  A theme dict that still sets one applies as before: `DockStyleManager` logs a warning for
  the token and ignores it.

### Documentation

- **Style token reference** (`docs/theming_and_geometry.md` §13): every `DockStyleManager`
  token by category, with its default, the `ThemeSpec` field that sets it and what it does;
  how to change tokens live with `update()` or keep them across theme switches.
  `ThemeSpec.title_border_focus_color` is listed in §1.
- **Layout persistence** (`docs/QUICK_REFERENCE.md`): `version` is an int, and relative
  filenames resolve against the working directory the `DockManager` was created in.

## [0.8.0] — 2026-09-28

Theming modernisation: an OKLCH colour engine, contrast floors, a complete
palette, a flat vector style, rounded content and a theme kit. 0.7 themes load
unchanged; every new keyword has a default that keeps the 0.7.6 look.

### Added

- **`lace.color_science`** — an OKLCH colour engine with pure functions on
  `[r, g, b, a]`: conversions, ΔE, WCAG contrast, `step`, `mix`,
  `ensure_contrast` and `on_color`.
- **Theme keywords** on `ThemeSpec` and JSON themes:
  - `contrast` (low/normal/high), `depth` (flat/subtle/raised) and
    `selection` (solid/tint);
  - `scrollbar` (thin/expanding/fusion) and `corner_clip` (cap/inset/none);
  - `control_radius`, `focus_width` and `outline_strength`.
- **Contrast floors** (`lace.theme_contrast`). After derivation, foregrounds
  move until they meet per-role WCAG targets. This includes text on buttons
  and input fields. Colours a preset sets explicitly move at most ΔE 0.04,
  and a floor they still miss is reported as *capped*.
- **Complete `QPalette`.** Every role in every colour group is themed.
  Disabled colours stay legible, and an inactive selection is quieter.
- **`LaceStyle`** — a flat, vector `QProxyStyle` over Fusion, installed by
  `DockThemeBridge` by default (`style_name=` keeps a named Qt style). It
  draws buttons, check and radio boxes, fields, combo and spin boxes,
  sliders, progress bars, tabs, headers, menus, item views, tooltips, the
  tool box and scroll bars. `set_tokens()` follows the theme.
- **Rounded content.** `corner_clip="cap"` paints an antialiased backdrop cap
  over square content in rounded cards. Content with a native child window
  falls back to `inset`.
- **`lace.theme_kit`** — `derive`, `compose` with seven chassis, `audit`
  (with `apply_fix`), `family` and `export`, plus a CLI
  (`python -m lace.theme_kit`) whose `audit` can gate CI.
- **Theme Studio** (`python -m lace.theme_kit studio`) — live editing with a
  dock preview, a control gallery, audit fixes, the family strip and export.
- `lace.style.gallery` renders every styled control in every state.
- Dev tooling:
  - staged theme sets (quick/regular/full/all) and a parallel smoke runner;
  - visual tests and the M0 baseline screenshots;
  - `dev_smoke/theme_drift.py`, `perf_bench.py`, `compare_grid.py` and
    `theme_grid.py`.

### Changed

- **Theme derivation moved from HLS to OKLCH.** `depth="subtle"` is
  calibrated to the median step 0.7.6 produced over every preset, so
  surfaces keep their look while the per-theme spread goes away. Drift
  against the 0.7.6 token snapshot:
  - explicit colours move ΔE ≤ 0.04, derived colours ≤ 0.15, and text as
    far as its floor needs;
  - 42 tokens stop short of their floor (capped or unreachable). These are
    reported, not failed.
- LaceStyle scroll bars default to `expanding`: a 4 px handle that widens
  to the full 10 px track on hover. Set `scrollbar="thin"` or `"fusion"` in
  a theme for the other looks.
- The title bar and input fields step off the canvas where they would
  otherwise vanish into it.
- `ThemeJson.is_light` is now optional (`None` decides from the base), and
  `title_margin` accepts fractions.
- Colours are derived once per theme apply: the dock palette is built once
  per theme and LaceStyle memoises its colour mixes. Theme switching is
  within +8 % of 0.7.6 and resizing within +1 %.

### Fixed

- `update_icon` includes directly-set icons in its memo key.
- `title_border_focus_color` is accepted in JSON themes.

## [0.7.6] — 2026-09-15

### Fixed

- **Sidebar Escape no longer swallows Esc for the whole window** — the
  window-wide `Escape` shortcut (whose only purpose is dismissing the hover
  overlay, which never takes focus) is now enabled only while an overlay is
  actually up. `SidebarManager` syncs it on overlay Show/Hide, so every
  show/hide path is covered with no per-call-site bookkeeping; with nothing
  open, Esc reaches focused widgets (terminals, editors, dialogs) instead of
  firing `close_current` — or worse, going ambiguous against a second same-key
  shortcut so neither fires. `close_overlay()` also honours
  `animations_enabled` now (was hardcoded animated), making the hide — and
  the gate — synchronous when animations are off.

## [0.7.5] — 2026-09-15

Frameless follow-through from `docs/archive/frameless-webengine-findings.md`
(Kilim WebEngine surface): the GL-child handle recreation now auto-heals,
and the custom-bar recipe is code instead of documentation.

### Fixed

- **Frameless chrome survives GL children** — a `QWebEngineView` first
  `setHtml()` (or `QOpenGLWidget`) makes Qt recreate the top-level native
  handle, stripping the CAPTION/THICKFRAME bits DWM rounding and Snap need.
  Both frameless window classes now watch `QEvent.WinIdChange` and re-apply
  `updateFrameless()` plus the float taskbar ex-style
  (`ensure_frameless_chrome()`, coalesced and idempotent — the heal keeps the
  `winId`, so it cannot loop). `restore_frameless_chrome()` remains as a
  manual escape hatch.

### Changed

- **`LaceStandardTitleBar` is a real base class** — `canDrag()` vetoes drags
  from `QMenuBar`/`QMenu`/`QAbstractButton`/`QLineEdit`, `paintEvent` fills
  the live theme background, and `insert_content_widget()` /
  `content_index_after_title()` anchor embeds after `titleLabel` instead of
  hardcoding indices. Both window classes default to it.
- **`DockManager` installs both palette bridges itself** (dock tree +
  app-wide for top-level `QMenu`s, host style untouched) — no manual
  `DockThemeBridge()` needed; demos dropped theirs.
- **`DockManager.main_title_bar` applies live** via `setTitleBar` when the
  parent is frameless (was write-only).

## [0.7.0] — 2026-09-03

The release the 0.6.6 – 0.6.18 patches roll up into: the seven phases of
`docs/archive/IMPROVEMENT_PLAN_v0.7.md`, one bug found while testing them, and the
theme work that followed.  Nothing new lands here that is not already in an
entry below — this is the version number catching up with the work.

Every phase shipped with at least one test that fails on the 0.6.5 baseline
(`2f16f8e`) and passes after, checked by stashing the source and running the
new tests against the old package.  The suite went from 443 tests to 613.

### Highlights

- **Docking** — one insertion path and one cache invalidator (0.6.6); one drop
  policy, one root-splitter lookup, one delegation (0.6.7); a floating widget
  can be dropped into the centre to tab (0.6.8); a drop onto a maximized area
  restores it first (0.6.9); one centre indicator rather than two over a
  solo-area float (0.6.13).
- **Signals** — `DockSignals` is a real bus reachable as `dock_manager.signals`,
  carrying `request_overlay_hide` and `floating_widget_dropped` (0.6.10).
- **Icons** — tabs tint and size their icons from the theme, sidebar tabs
  included (0.6.11).
- **Hygiene** — one focus handler on the manager instead of one connect per
  area, the `dock_context_menu` shim removed, and a `ruff` gate for F401/F811
  in CI (0.6.12).
- **Themes** — 14 presets became 27.  Light, neutral and dark counterparts for
  the four edge-treatment designs (0.6.14, 0.6.15), the neutrals corrected
  twice as what "neutral" should mean got pinned down (0.6.16, 0.6.18), and
  the whole set grouped so a menu can show it in four submenus (0.6.17).

### Breaking

- **`lace.dock_context_menu` is gone** (0.6.12).  Import `MenuSection`,
  `MenuContext` and `MenuActionTarget` from `lace` or `lace.dock_menu`.
  `DockMenuMixin` is no longer in `lace.__all__`.
- **`DockSignals.request_overlay_show` was removed** (0.6.10).  It was never
  emitted in any released version; its only would-be call site needs
  `show_overlay()`'s return value, which a signal cannot carry.
- **`style_title_bar_buttons()` lost its `color` and `disabled` parameters**
  (0.6.12).  Both were dead — the buttons take their colours from the theme.
- **`floating_widget_dropped` carries three arguments now** (0.6.10), the
  target container having been added between the widget and the position.
- **`cyberpunk_edge_neutral`, `violet_haze_neutral` and
  `midnight_haze_neutral` look substantially different** from their 0.6.14
  debut, and all three are now `is_light = True` (0.6.16, 0.6.18).  Anything
  reading that flag to sort themes into dark and light — OS auto-sync
  overrides included — will classify them the other way now.
- **`theme_choices()` returns a different order** (0.6.17): the grouped order
  flattened, rather than definition order.  Same pairs, same shape.

### Added

- `tests/test_version_is_consistent.py` — the package version, `pyproject`,
  the three doc headers and the newest CHANGELOG heading must agree.  At this
  bump the headers read 0.6.5, 0.5.0 and 0.5.0 against a package at 0.6.18.

### Known gaps

Five behaviours cannot be exercised headless and want a manual pass on
Windows: centre-drop tabbing, targeted splits sizing evenly, tab icons
dimming with their labels, junction co-drag after a perspective restore, and
a split drop onto a maximized area.

## [0.6.18] — 2026-09-03

### Changed

- **`cyberpunk_edge_neutral`, `violet_haze_neutral` and `midnight_haze_neutral`
  are now mid-tone**, sitting between their parent and their light counterpart
  and nearer the light — panel lightness 0.73 against 0.12 and 0.98 on
  `cyberpunk_edge`, 0.74 against 0.27 and 0.98 on `violet_haze`, 0.74 against
  0.17 and 0.98 on `midnight_haze`.  0.6.16 flattened the grounds without
  moving them, which left three near-blacks sitting beside their parents:
  close enough that a menu offered two entries hard to tell apart, and each
  family had a hole where its middle tier should be.  Flatness is unchanged
  and so is the rule that nothing meaning-bearing gets drained — the accent,
  the focus outlines and the four status tokens are all still kept.
- **All three carry `is_light = True` now**, which reverses every derived
  adjustment: body text, hover fills, shadow alphas and the default status
  colours.  Anything that read the flag to decide dark-versus-light — OS
  auto-sync overrides included — will now classify these three as light.
- **Their accents were re-solved rather than interpolated.**  A mid ground is
  the hardest of the three: a dark accent loses contrast as the ground darkens
  and a pale one loses it as the ground lightens.  `cyberpunk_edge_neutral`'s
  amber lands at `148,72,0` — *below* the light counterpart's `186,98,0`, not
  between it and the parent's `255,154,0`, because that colour measures 1.9:1
  here against 4.5:1 on near-white.  Its violet moves the other way, up from
  the parent's.
- **`midnight_haze_neutral`'s sidebar wash goes to alpha 34** (from 30).  The
  crossover it is capped against is mirrored rather than gone: the wash is a
  dark accent over a light bar now, so an idle tab reads darker than the bar
  and the hover it must not cross is darker still — bar `163,163,168`, idle
  `150,150,171`, hover `132,132,138`, ceiling at alpha 81.
- **Each family is now a real ordering by lightness**, so
  `test_theme_grouping.py` asserts the monotonic run it could only assert the
  end of before.

## [0.6.17] — 2026-09-03

### Added

- **`theme_groups()`** (`lace.theme_groups`) — `(group label, [(label, key), ...])`
  for building a themes menu as submenus.  Twenty-seven entries in one flat
  column is a scroll, and it hid the thing a reader most needs to see: that
  `violet_haze_neutral` is not a preset of its own but one key of a design that
  ships in three.
- **`THEME_GROUPS`** (`lace.dock_custom_theme`) — the grouping itself, in
  presentation order: **Basics** (5), **Editor Classics** (7), **Neon** (2) and
  **Edge Treatments** (12, the four families).  Full coverage of `THEME_SPECS`
  is asserted at import, not just in the tests — an ungrouped preset vanishes
  from every grouped menu, and by the time a test run catches it the wrong file
  has already been pushed.

### Changed

- **`THEME_SPECS` is now written in those four sections**, and each family runs
  dark, neutral, light — with `slate_amber`'s dark, light, lighter as the
  documented exception.  Source reordering only; no palette or geometry moved.
- **`theme_choices()` returns the grouped order flattened** rather than
  definition order.  Same twenty-seven pairs, same shape, so existing callers
  need no change; a flat menu now keeps each family together.
- **The three demos build submenus** from `theme_groups()`.  In
  `demo_app_custom_titlebar_menus` the flat column ran off the bottom of the
  short title bar; `add_themes_menu()` there now takes groups rather than
  choices.

## [0.6.16] — 2026-09-03

### Changed

- **`cyberpunk_edge_neutral`, `violet_haze_neutral` and `midnight_haze_neutral`
  were rebuilt.**  As shipped in 0.6.14 they drained the hue from everything,
  accent included, which cost each preset the thing that identified it.
  "Neutral" now means the *grounds* only: `base`, `surface` and `title_bg`
  flatten toward grey while keeping a trace of the parent's cast, and every
  colour that carries meaning stays — the accent (nudged, not drained),
  `cyberpunk_edge`'s violet/amber focus pair, `violet_haze`'s "comment"
  outline, and the four status tokens.  The effect is subtractive: the backdrop
  stops competing with the accent in front of it.

## [0.6.15] — 2026-09-03

### Added

- `slate_amber_light`, a brighter tier of `slate_amber` — not a counterpart in
  the sense of the seven added in 0.6.14, but the same light design with the
  greys lifted ~35 points.  `slate_amber` itself is unchanged.  The amber moves
  the other way (186,98,0 to 176,92,0): it draws 1.5px lines, and every point
  the ground gains is a point of separation they lose.  The family now runs
  `slate_amber_dark` / `slate_amber` / `slate_amber_light`.
- README and ARCHITECTURE now document the counterparts (both were still
  claiming 19 themes after 0.6.14 added seven).

## [0.6.14] — 2026-09-03

### Added

- Seven theme presets, each a counterpart of one of the four edge-treatment
  presets, keeping its parent's geometry exactly and changing only the palette:
  `cyberpunk_edge_light`, `violet_haze_light`, `midnight_haze_light`,
  `cyberpunk_edge_neutral`, `violet_haze_neutral`, `midnight_haze_neutral`,
  and `slate_amber_dark`.  25 presets ship now.
- `SIDEBAR.tab_icon_size` and `SIDEBAR.tab_icon_gap` were added in 0.6.11; the
  counterparts inherit them like every other token.

## [0.6.13] — 2026-09-03

### Fixed

- Dragging a dock onto a floating window holding a single tab drew **two**
  centre indicators.  The container cross was armed with all five areas
  whenever the container had one visible area or fewer, which was only right
  while a lone area was armed with `no_area` and so drew nothing; once a lone
  area got its own centre back in 0.6.8, the two collided.  Whichever cross
  the cursor is actually over owns the centre now — the dock area when one is
  under the cursor, the container otherwise.

## [0.6.12] — 2026-09-03

Phase 7 of `docs/archive/IMPROVEMENT_PLAN_v0.7.md`: cleanup and hygiene.

### Removed

- **`DockMenuMixin`** — an empty class whose own docstring called it a
  deprecated legacy mixin.  Gone from `lace.__all__` too.
- **`lace.dock_context_menu`** — a pure re-export shim over `lace.dock_menu`.
  Import the same names from `lace` or from `lace.dock_menu` instead; every
  one of them is still exported.
- **`style_title_bar_buttons()`'s `color` and `disabled` parameters** — both
  were accepted and dropped on the floor.  The icons are pre-coloured pixmaps
  and Qt greys them for the disabled state itself.
- **`DockContainerWidget._drop_into_container/_section/_center_of_section`
  delegation from `DockManager`** (0.6.7) — call
  `container.drop_controller()` and use `DropController` directly.
- The unused `paint_panel` import in `dock_chrome.py` (the function itself
  stays), a vestigial `setIconSize(QSize(16, 16))` on one title bar button out
  of five, eleven unused imports, and two sets of shadowed duplicate methods.

### Changed

- Focus dispatch is one manager-level `focusChanged` handler resolving the
  area from the focused widget, rather than one connection per open dock area
  each doing an `isAncestorOf()` walk on one of Qt's hottest signals.
- `DockStyleManager` no longer swallows every exception a subscriber's
  `refresh_style()` raises: only `RuntimeError` (the deleted-C++-object case)
  is caught, so a genuine bug is a traceback rather than an invisible styling
  failure.

### Added

- A `lint` job in CI running `ruff check --select F401,F811 lace/`.

## [0.6.11] — 2026-09-03

Phase 6: icon colour and size.

### Fixed

- Tab icons now dim with their labels.  They were tinted by
  `DockIconProvider`, which knows `active` and nothing about focus, so on the
  ten built-in themes with `tab_dimming` the label dimmed on focus loss and
  the icon beside it stayed bright.
- A tab icon named after a missing SVG falls back to the default icon and
  then to `windowIcon()`.  The fallback chain was a run of `elif`s, so an
  unresolvable name suppressed every later fallback and the tab painted no
  icon at all.
- Sidebar tabs re-render their icon in their own text colour instead of
  painting whatever `QIcon` they were handed, which left dark icons dark next
  to light text on a dark theme.
- The icon cache key carries the device pixel ratio that `_render_svg()` bakes
  into the pixmap, so a window dragged between monitors of different DPR no
  longer keeps a stale one.
- A tab whose icon comes from `windowIcon()` is memoised like any other; it
  used to re-run the full pixmap render on every tab switch.

### Added

- `DockIconProvider.get(color=...)`, for callers whose tint depends on
  something the provider cannot see.
- `TAB.tab_icon_size`, `SIDEBAR.tab_icon_size` and `SIDEBAR.tab_icon_gap`
  theme tokens, replacing hardcoded 16s and 8s, so a theme that scales its
  fonts can scale its icons with them.
- `VerticalTabButton.set_icon_name()`.

## [0.6.10] — 2026-09-03

Phase 5: the `DockSignals` bus carries the drag-and-drop lifecycle.

### Changed

- `floating_widget_dropped` carries the target container as well as the
  floating widget and the drop position; the old handler always routed to the
  root container, which is wrong for a drop onto another floating window.

### Removed

- `request_overlay_show` — its only call site consumes
  `DockOverlay.show_overlay()`'s return value inside the drag's mouse-move
  path, and a signal cannot return anything.

## [0.6.9] — 2026-09-03

Phase 4: maximize-aware drops.

### Fixed

- A split drop onto a maximized area restores it first.  The drop reshapes the
  splitter tree the pre-maximize sizes were captured against, so the hidden
  siblings were stranded with no route back.  A centre drop only adds a tab
  and stays maximized.
- Pre-maximize sizes are held on the splitter itself rather than in a dict
  keyed by `id()`, which CPython reuses after a splitter is freed.
- A saved size list that no longer matches its splitter's child count is
  discarded rather than partially applied — `setSizes()` applies as many
  values as it is given and silently leaves the rest.

## [0.6.8] — 2026-09-03

Phase 3: a floating widget can be dropped into the centre of a container
holding a single dock area, tabbing into it.  Previously the centre indicator
could not resolve, so the only way to tab into a lone area was to aim at its
title bar.

## [0.6.7] — 2026-09-03

Phase 2: one drop path.

### Changed

- One allowed-areas policy (`floating_behaviour.allowed_areas_for()`) instead
  of two that disagreed.
- One root-splitter lookup, via `root_splitter()`, instead of a `findChild()`
  that could pick up an unrelated splitter.
- `center` no longer aliases `bottom` in `dock_area_insert_parameters()`,
  which now raises `ValueError` for it.

## [0.6.6] — 2026-09-03

Phase 1: one insertion path (`_finish_area_insertion()`), one cache
invalidator (`_invalidate_layout_caches()`), and shared even-split arithmetic
(`util.split_share()`).

### Fixed

- Restoring a layout invalidates the splitter handle cache, which could
  otherwise serve handles belonging to a torn-down tree.

## [0.6.5] — earlier

The baseline this plan was written against.  See the git history for releases
up to and including it.
