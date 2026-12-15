"""Performance check (plan Phase 6 + Phase 0): theme switching, resize, sidebar,
floating drag and idle event storms.

    <python> dev_smoke/perf_bench.py [--root TREE] [--repeat N] [--lace-style]
                                    [--only a,b] [--json PATH]

Imports Lace from ``--root`` (default: this checkout), so the same script
times an older tree checked out elsewhere, e.g. the 0.7.6 baseline:

    git worktree add ../lace-076 f8f5358
    <python> dev_smoke/perf_bench.py --root ../lace-076

Measures, best of ``--repeat`` runs (the minimum is the least noisy, each run
is preceded by one discarded warm-up run):
- **switch**: apply every preset once, each followed by one event pass, so
  every subscribed widget restyles and repaints;
- **resize**: a 12-area layout resized 100 times, painting each frame;
- **sidebar**: open and close an auto-hide (pinned) sidebar overlay, driving
  the slide animation to completion with timed event passes;
- **drag**: a floating dock container moved over 200 positions in its drag
  state, with a paint per step;
- **idle**: events delivered through QApplication in one idle second with the
  12-area layout shown, plus the five busiest (receiver, event type) pairs.

``--only a,b`` runs a subset; ``--json PATH`` writes every result machine
readably, as ``{scenario: {total_ms, per_unit_ms, units, unit, ...},
"meta": {lace_version, style, repeat, root}}``. Scenarios the imported tree
cannot run (an older checkout without the API) are skipped with a reason
instead of failing, so ``--root`` keeps working against any version.

Each scenario reports one unit, and ``total_ms == per_unit_ms * units``:
a theme (switch), a frame (resize, sidebar) or a drag step (drag). The sidebar
frames are paced at ~4 ms so the 50 ms slide actually advances; only the work
inside a frame (event pass + overlay repaint) is timed, never the pacing wait,
so the number is what a frame costs, not how long the animation lasts. The
idle desk is given ``IDLE_SETTLE_S`` to finish its show/theming animations
first, then counted for one real event-loop second.
"""

import argparse
import json
import os
import sys
import time

ap = argparse.ArgumentParser()
ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ap.add_argument("--repeat", type=int, default=5)
ap.add_argument("--lace-style", action="store_true",
                help="paint with LaceStyle (0.8+) instead of the platform style")
ap.add_argument("--only", default=None, metavar="a,b",
                help="comma-separated scenarios to run (default: all)")
ap.add_argument("--json", default=None, metavar="PATH",
                help="also write every result to PATH as JSON")
args = ap.parse_args()
sys.path.insert(0, os.path.abspath(args.root))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import logging  # noqa: E402

logging.disable(logging.CRITICAL)

from PySide6.QtCore import QAbstractAnimation, QEvent, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QTextEdit  # noqa: E402

app = QApplication(sys.argv)

import lace  # noqa: E402
from lace import DockManager, DockWidget  # noqa: E402
from lace.dock_custom_theme import DOCK_THEMES  # noqa: E402
from lace.dock_style_manager import get_dock_style_manager  # noqa: E402
from lace.enums import DockWidgetArea  # noqa: E402

AREAS = 12
FRAMES = 100
DRAG_STEPS = 200
SIDEBAR_CYCLES = 10
IDLE_SECONDS = 1.0
IDLE_SETTLE_S = 0.6
SCENARIOS = ("switch", "resize", "sidebar", "drag", "idle")


class Skip(Exception):
    """The imported tree cannot run this scenario (no such API yet)."""


def _selected(text):
    """Scenario names asked for on the command line, in ``SCENARIOS`` order."""
    if not text:
        return list(SCENARIOS)
    names = [name.strip() for name in text.split(",") if name.strip()]
    unknown = [name for name in names if name not in SCENARIOS]
    if unknown:
        ap.error(f"unknown scenario(s): {', '.join(unknown)} "
                 f"(choose from {', '.join(SCENARIOS)})")
    return [name for name in SCENARIOS if name in names]


def build():
    """A shown 12-area desk; the window and its DockManager."""
    win = QMainWindow()
    win.resize(1200, 800)
    dm = DockManager(win)
    placements = [DockWidgetArea.left, DockWidgetArea.right, DockWidgetArea.top,
                  DockWidgetArea.bottom]
    area = None
    for i in range(AREAS):
        dw = DockWidget(f"Panel {i}", win)
        dw.setObjectName(f"panel_{i}")
        dw.set_widget(QTextEdit(f"panel {i}\n" * 30) if i % 2 else QLabel(f"panel {i}"))
        area = dm.add_dock_widget(placements[i % 4] if i else DockWidgetArea.center, dw,
                                  area if i % 3 == 0 and i else None)
    win.show()
    for _ in range(5):
        app.processEvents()
    _darken()
    return win, dm


def _darken():
    get_dock_style_manager().apply_theme_dict(DOCK_THEMES["dark"])
    app.processEvents()


# ─────────────────────────────────────────────────────────────────────────
#  Scenarios: one run each, returning a result dict (unit = what per_unit
#  divides by, so total_ms == per_unit_ms * units for every scenario).
# ─────────────────────────────────────────────────────────────────────────

def run_switch(state):
    sm = get_dock_style_manager()
    names = list(DOCK_THEMES)
    t0 = time.perf_counter()
    for name in names:
        sm.apply_theme_dict(DOCK_THEMES[name])
        app.processEvents()
        state["win"].repaint()
    total_ms = (time.perf_counter() - t0) * 1000.0
    return {"total_ms": total_ms, "units": len(names), "unit": "theme",
            "per_unit_ms": total_ms / len(names), "themes": len(names)}


def run_resize(state):
    win = state["win"]
    t0 = time.perf_counter()
    for i in range(FRAMES):
        win.resize(1000 + (i % 20) * 10, 700 + (i % 10) * 10)
        app.processEvents()
        win.repaint()
    total_ms = (time.perf_counter() - t0) * 1000.0
    return {"total_ms": total_ms, "units": FRAMES, "unit": "frame",
            "per_unit_ms": total_ms / FRAMES, "frames": FRAMES}


def _sidebar_parts(dm):
    """The sidebar manager, its overlay and the slide animation, if they exist."""
    sm = getattr(dm, "sidebar_manager", None)
    if sm is None:
        raise Skip("no DockManager.sidebar_manager in this tree")
    overlay = getattr(sm, "_overlay", None)
    if overlay is None:
        raise Skip("no sidebar overlay in this tree")
    anim = getattr(overlay, "_slide_anim", None)
    if anim is None:
        raise Skip("sidebar overlay has no slide animation in this tree")
    for name in ("_overlay_controller", "_sidebars"):
        if not hasattr(sm, name):
            raise Skip(f"SidebarManager has no {name} in this tree")
    return sm, overlay, anim


def _pin_one(dm, sm):
    """Pin one dock to the left sidebar; its tab button, and the widget."""
    dw = next(iter(dm.dock_widgets_map().values()))
    if hasattr(sm, "set_animations_enabled"):
        sm.set_animations_enabled(True)      # the slide must actually run
    pinned = sm.pin_widget(dw, area=DockWidgetArea.left)
    if pinned is False:
        raise Skip("this tree refused to pin a dock to a sidebar")
    app.processEvents()
    bar = sm._sidebars.get(DockWidgetArea.left)
    button = bar._widget_map.get(dw) if bar is not None else None
    if button is None:
        raise Skip("no sidebar tab button for the pinned dock")
    return dw, button


def _drive_slide(anim, overlay, budget_s=5.0):
    """Drive *anim* to completion in ~4 ms steps; frames and their work cost.

    Each pass is one animation frame: deliver the pending events (the slide's
    geometry change, so the move and paint they cause) and force the overlay to
    repaint. Only the time spent doing that work is measured — the sleep is
    what lets the 50 ms animation advance, not part of a frame's cost.
    """
    frames = 0
    work_s = 0.0
    deadline = time.perf_counter() + budget_s
    while anim.state() == QAbstractAnimation.State.Running and time.perf_counter() < deadline:
        t0 = time.perf_counter()
        app.processEvents()
        overlay.repaint()
        work_s += time.perf_counter() - t0
        frames += 1
        time.sleep(0.004)
    app.processEvents()
    return max(1, frames), work_s


def run_sidebar(state):
    dm = state["dm"]
    sm, overlay, anim = _sidebar_parts(dm)
    if state.get("sidebar_button") is None:
        state["sidebar_dw"], state["sidebar_button"] = _pin_one(dm, sm)
    button = state["sidebar_button"]
    controller = sm._overlay_controller

    frames = 0
    work_s = 0.0
    wall0 = time.perf_counter()
    for _ in range(SIDEBAR_CYCLES):
        controller.show_for_button(button)
        passed, seconds = _drive_slide(anim, overlay)
        frames += passed
        work_s += seconds
        controller.close_overlay()
        passed, seconds = _drive_slide(anim, overlay)
        frames += passed
        work_s += seconds
    wall_s = time.perf_counter() - wall0
    total_ms = work_s * 1000.0
    return {"total_ms": total_ms, "units": frames, "unit": "frame",
            "per_unit_ms": total_ms / frames, "frames": frames,
            "cycles": SIDEBAR_CYCLES,
            "ms_per_cycle": total_ms / SIDEBAR_CYCLES,
            "wall_ms": wall_s * 1000.0}


def run_drag(state):
    dm = state["dm"]
    if not hasattr(dm, "floating_widgets"):
        raise Skip("no DockManager.floating_widgets in this tree")
    fw = state.get("float")
    if fw is None:
        try:
            from lace.floating_dock_container import FloatingDockContainer
        except ImportError:
            raise Skip("no FloatingDockContainer in this tree")
        dw = next(iter(dm.dock_widgets_map().values()))
        try:
            fw = FloatingDockContainer(dock_widget=dw)
        except Exception as exc:                       # older signatures differ
            raise Skip(f"cannot create a floating container ({exc})")
        fw.show()
        app.processEvents()
        state["float"] = fw

    _enter_drag_state(fw)          # the state a real title-bar move puts it in
    x0, y0 = fw.x(), fw.y()
    try:
        t0 = time.perf_counter()
        for i in range(DRAG_STEPS):
            fw.move(x0 + i, y0 + (i % 40))
            app.processEvents()
            fw.repaint()
        total_ms = (time.perf_counter() - t0) * 1000.0
    finally:
        _leave_drag_state(fw)
    return {"total_ms": total_ms, "units": DRAG_STEPS, "unit": "step",
            "per_unit_ms": total_ms / DRAG_STEPS, "steps": DRAG_STEPS}


def _enter_drag_state(fw):
    """Put the float in its dragging state, as a real move would; best effort."""
    if not hasattr(fw, "_set_state"):
        return
    try:
        from lace.enums import DragState
    except ImportError:
        return
    try:
        fw._set_state(DragState.floating_widget)
        fw._perf_drag_state_set = True
    except Exception:
        pass


def _leave_drag_state(fw):
    if not getattr(fw, "_perf_drag_state_set", False):
        return
    try:
        from lace.enums import DragState
        fw._set_state(DragState.inactive)
    except Exception:
        pass


def _settle(seconds):
    """Drain events for *seconds*, so startup animations are out of the way."""
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        app.processEvents()
        time.sleep(0.002)


def _after_show(state, counter_type):
    """What the first ``IDLE_SETTLE_S`` after showing a desk costs, once.

    The desk is only fresh on the first run of the scenario, so the figure is
    measured then and kept: it is the show/theming churn a window pays while
    settling, which the idle second (measured after it) deliberately excludes.
    """
    probe = counter_type(app, interval_ms=1_000_000, top=5,
                         types=list(QEvent.Type), use_object_name=False)
    probe.start()
    try:
        _settle(IDLE_SETTLE_S)
    finally:
        probe.stop()
    return {"seconds": IDLE_SETTLE_S, "events": probe.total,
            "top": [{"receiver": name, "type": type_name, "count": count}
                    for name, type_name, count in probe.snapshot(5)]}


def run_idle(state):
    """Events per second with the 12-area layout shown and idle.

    Counts every event type (an idle desk still gets timer, meta and update
    traffic; counting only paints would read zero), grouped by receiver class,
    and reports the five busiest (class, type) pairs. The layout is given
    ``IDLE_SETTLE_S`` to finish its show/theming animations, then one real
    event loop runs for ``IDLE_SECONDS``: ``processEvents`` polling sees
    nothing while idle, an event loop sees what a user's idle app sees.
    """
    try:
        from lace._debug.perf import EventCounter
    except ImportError:
        raise Skip("no lace._debug.perf in this tree (0.10+ only)")
    if state.get("after_show") is None:
        state["after_show"] = _after_show(state, EventCounter)
    else:
        _settle(IDLE_SETTLE_S)
    counter = EventCounter(app, interval_ms=1_000_000, top=5,
                           types=list(QEvent.Type), use_object_name=False)
    counter.start()
    try:
        QTimer.singleShot(int(IDLE_SECONDS * 1000), app.quit)
        t0 = time.perf_counter()
        app.exec()
        total_s = time.perf_counter() - t0
    finally:
        counter.stop()
    total_ms = total_s * 1000.0
    events = counter.total
    top = [{"receiver": name, "type": type_name, "count": count}
           for name, type_name, count in counter.snapshot(5)]
    paints = sum(count for name, type_name, count in counter.snapshot(None)
                 if type_name == "Paint")
    return {"total_ms": total_ms, "units": max(1, events), "unit": "event",
            "per_unit_ms": total_ms / max(1, events), "events": events,
            "events_per_s": events / total_s if total_s else 0.0,
            "seconds": total_s, "paints": paints, "top": top,
            "after_show": state["after_show"]}


# ─────────────────────────────────────────────────────────────────────────
#  Driving the scenarios
# ─────────────────────────────────────────────────────────────────────────

def measure(run, state):
    """Best of ``--repeat`` runs of *run*, after one discarded warm-up run."""
    run(state)                                      # warm caches and imports
    runs = [run(state) for _ in range(max(1, args.repeat))]
    return min(runs, key=lambda result: result["total_ms"])


LINE = {
    "switch": "switch  {themes} themes  {total_ms:8.1f} ms  ({per_unit_ms:.2f} ms per theme)",
    "resize": "resize  {frames} frames  {total_ms:8.1f} ms  ({per_unit_ms:.2f} ms per frame)",
    "sidebar": "sidebar {cycles} open+close  {frames} frames  {total_ms:8.1f} ms  "
               "({per_unit_ms:.2f} ms per frame, {ms_per_cycle:.1f} ms work per cycle)",
    "drag": "drag    {steps} steps  {total_ms:8.1f} ms  ({per_unit_ms:.2f} ms per step)",
    "idle": "idle    {events} events in {seconds:.2f} s  {total_ms:8.1f} ms  "
            "({events_per_s:.0f} events/s)",
}

RUNNERS = {"switch": run_switch, "resize": run_resize, "sidebar": run_sidebar,
           "drag": run_drag, "idle": run_idle}
NEEDS_OWN_DESK = ("sidebar", "drag", "idle")       # they mutate the layout


def main():
    wanted = _selected(args.only)
    root = os.path.abspath(args.root)
    print(f"lace {lace.__version__} from {root}"
          + (" (LaceStyle)" if args.lace_style else ""))
    loaded = os.path.dirname(os.path.dirname(os.path.abspath(lace.__file__)))
    if os.path.normcase(loaded) != os.path.normcase(root):
        # A Lace installed in this interpreter wins over --root (an editable
        # install sits in sys.meta_path), so the numbers below are not from
        # the tree that was asked for.
        print(f"WARNING: imported lace from {loaded}, not --root; "
              "these numbers are not from the tree you named")

    if args.lace_style:
        from lace.dock_theme_bridge import DockThemeBridge  # noqa: E402
        DockThemeBridge()                           # LaceStyle on the app

    results = {}
    state = None
    for name in wanted:
        if name in NEEDS_OWN_DESK or state is None:
            win, dm = build()
            state = {"win": win, "dm": dm}
        try:
            results[name] = measure(RUNNERS[name], state)
        except Skip as exc:
            results[name] = {"skipped": True, "reason": str(exc)}
            print(f"{name:7s} skipped ({exc})")
            continue
        result = results[name]
        print(LINE[name].format(**result))
        if name == "idle":
            for row in result["top"]:
                print(f"        {row['count']:6d}  {row['receiver']}  {row['type']}")
            after = result["after_show"]
            busiest = after["top"][0] if after["top"] else None
            print(f"        after show, {after['events']} events in "
                  f"{after['seconds']:.2f} s"
                  + (f" (busiest: {busiest['receiver']} {busiest['type']} "
                     f"x{busiest['count']})" if busiest else ""))

    if args.json:
        path = os.path.abspath(args.json)
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        payload = dict(results)
        payload["meta"] = {
            "lace_version": lace.__version__,
            "style": "LaceStyle" if args.lace_style else app.style().objectName(),
            "repeat": args.repeat,
            "root": os.path.abspath(args.root),
        }
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=True)
            fh.write("\n")
        print(f"json    {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
