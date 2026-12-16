# Speeding up PySide6 apps

Making a PySide6 (QtWidgets) app feel genuinely smooth comes down to two things: **eliminating
main-thread stalls** so frames never drop, and **upgrading the "feel"** with pixel-level scrolling
and subtle animations.

Measure first, then fix. This guide starts with the three tools that tell you where the frame budget
goes, then covers the fixes in the order they usually pay off.

## Contents

- [Measure before you optimise](#measure-before-you-optimise)
- [Keep the main thread strictly under ~16 ms](#keep-the-main-thread-strictly-under-16-ms)
- [Stop wasting repaints and layouts](#stop-wasting-repaints-and-layouts)
- [Speed up lists, tables and trees](#speed-up-lists-tables-and-trees)
- [Optimise custom painting](#optimise-custom-painting)
- [Improve "perceived smoothness"](#improve-perceived-smoothness)
- [Checklist](#checklist)

---

## Measure before you optimise

To find what is causing UI lag, isolate **when** the main thread stalls first, then pinpoint **which
function** or **Qt event** is responsible.

### 1. Catch main-thread stalls (event-loop heartbeat)

Before running a heavy profiler, drop a lightweight watchdog into your main window. It measures how
late a 16 ms timer fires; any spike over ~25–30 ms is a visible frame drop.

```python
from PySide6.QtCore import QElapsedTimer, QTimer


class LagWatchdog:
    def __init__(self, threshold_ms=30):
        self.threshold_ms = threshold_ms
        self.elapsed = QElapsedTimer()
        self.timer = QTimer()
        self.timer.setInterval(16)  # ~60 FPS target
        self.timer.timeout.connect(self._check)

    def start(self):
        self.elapsed.start()
        self.timer.start()

    def _check(self):
        dt = self.elapsed.restart()
        if dt > self.threshold_ms:
            print(f"[UI STALL] Main thread blocked for {dt} ms")


# In your MainWindow.__init__:
# self.watchdog = LagWatchdog(threshold_ms=30)
# self.watchdog.start()
```

Reproduce the lag (scroll, resize, click a tab). If the console prints stalls, your GUI thread is
being blocked.

### 2. Find the exact bottleneck with `py-spy`

`py-spy` is a sampling profiler that attaches to your running PySide6 app with almost zero overhead,
so it won't distort UI timing the way `cProfile` can.

Install it:

```bash
pip install py-spy
```

Record a flamegraph while you reproduce the lag (e.g. scrolling or resizing for 10–15 seconds), then
close the app:

```bash
py-spy record -o profile.svg -- python your_app.py
```

Open `profile.svg` in your browser. Look for the **widest horizontal bars** on the main thread —
those are the functions eating your frame budget.

> **Tip:** if the lag happens inside C++ Qt calls rather than pure Python, add the `--native` flag:
> `py-spy record --native -o profile.svg -- python your_app.py`.

### 3. Detect repaint and layout thrashing

Sometimes no single Python function looks slow, but Qt is repainting or recalculating layouts dozens
of times per second. Install a temporary event filter on `QApplication` to count `Paint` and
`LayoutRequest` events:

```python
from collections import Counter

from PySide6.QtCore import QEvent, QObject, QTimer


class EventCounter(QObject):
    def __init__(self, app):
        super().__init__()
        self.counts = Counter()
        app.installEventFilter(self)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._report)
        self.timer.start(1000)  # Report every second

    def eventFilter(self, obj, event):
        t = event.type()
        if t in (QEvent.Type.Paint, QEvent.Type.LayoutRequest):
            name = obj.objectName() or obj.__class__.__name__
            self.counts[(name, t.name)] += 1
        return False

    def _report(self):
        if self.counts:
            top = self.counts.most_common(5)
            print("Top events/sec:", top)
            self.counts.clear()


# Usage: counter = EventCounter(app)
```

If a widget logs hundreds of `Paint` or `LayoutRequest` events per second while idle or during a
simple hover, you have a repaint loop or unbatched layout updates.

### 4. How to read what you find

| What the profiler shows | Likely cause | Fix |
|---|---|---|
| Wide bars in `requests`, `sqlite3`, `json`, `open`, `numpy` | Blocking I/O or compute on the GUI thread | Move to `QThreadPool` + `QRunnable` and emit signals back |
| Wide bars in `paintEvent` / `QPainter` | Redrawing complex static geometry every frame | Cache static layers to a `QPixmap`; use `update(dirty_rect)` |
| Wide bars in `QAbstractItemModel.data()` | Heavy formatting or slow enum lookups during scroll | Cache formatted strings; use `Qt.ItemDataRole.DisplayRole` |
| Spikes in `setStyleSheet` / `QStyleSheetStyle::polish` | Mutating QSS at runtime in loops or hover events | Use QSS pseudo-states or custom painting instead |
| Hundreds of `LayoutRequest` events/sec | Adding/updating widgets one-by-one in a loop | Wrap batch changes in `setUpdatesEnabled(False)` / `True` |

---

## Keep the main thread strictly under ~16 ms

The single biggest reason QtWidgets apps feel janky is doing Python work on the GUI thread.

- **Offload all I/O and heavy math.** Move file loading, network calls and data processing to
  `QThreadPool` + `QRunnable` (or `QThread`), and emit signals back to the UI.
- **Throttle high-frequency signals.** If a worker or sensor emits 500 updates per second, don't
  update the UI on every signal. Buffer the latest value and flush it to the UI using a `QTimer`
  running at 30–60 Hz.
- **Avoid `QApplication.processEvents()`.** It is tempting as a quick fix for freezing, but it
  causes uneven frame pacing and re-entrancy bugs.

```python
from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal


class Loader(QRunnable):
    """Run blocking work off the GUI thread; report back through a signal."""

    class Signals(QObject):
        done = Signal(object)
        failed = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.signals = Loader.Signals()

    def run(self):
        try:
            self.signals.done.emit(self.fn())
        except Exception as exc:  # never let a worker die silently
            self.signals.failed.emit(str(exc))


# Fire and forget; the slot runs on the GUI thread.
loader = Loader(lambda: parse_large_file(path))
loader.signals.done.connect(self.on_loaded)
QThreadPool.globalInstance().start(loader)
```

Throttling a noisy producer instead of repainting per event:

```python
self._latest = None
self.timer = QTimer(self)
self.timer.setInterval(16)  # flush at most ~60 times per second
self.timer.timeout.connect(self._flush)
self.timer.start()


def _flush(self):
    value, self._latest = self._latest, None
    if value is not None:
        self.update_ui(value)
```

---

## Stop wasting repaints and layouts

- **Batch UI updates.** When inserting dozens of widgets or modifying a layout in a loop, wrap the
  block in `setUpdatesEnabled(False)` and re-enable it afterward. This prevents Qt from recalculating
  layouts and repainting on every single item.
- **Swap instead of rebuild.** Use `QStackedWidget` (and lazy-instantiate tabs only when first
  opened) rather than destroying and recreating complex panels on navigation.
- **Don't call `setStyleSheet()` in hot paths.** Changing QSS at runtime forces Qt to re-parse the
  stylesheet and re-polish the widget tree. For hover/active state changes, use QSS pseudo-states or
  custom `paintEvent` logic instead.

```python
container.setUpdatesEnabled(False)
try:
    for row in rows:
        container.layout().addWidget(RowWidget(row))
finally:
    container.setUpdatesEnabled(True)  # triggers one layout pass
```

---

## Speed up lists, tables and trees

Default QtWidgets item views feel clunky out of the box, mostly because of scrolling behaviour and
Python overhead:

- **Switch to pixel scrolling.** By default, views snap row-by-row. Call
  `view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)` (and the same for
  horizontal) for immediately modern-feeling scrolling.
- **Use model/view + uniform sizes.** For more than a few hundred items, use
  `QTableView`/`QListView` with a `QAbstractItemModel` instead of `QTableWidget`/`QListWidget`.
  Always set `setUniformRowHeights(True)` on `QTreeView` and `setUniformItemSizes(True)` on
  `QListView` so Qt skips measuring every row.
- **Use fully qualified enums in `data()` and `paintEvent()`.** In PySide6, `Qt.DisplayRole` does a
  slow lookup on the massive `Qt` namespace. Using `Qt.ItemDataRole.DisplayRole` is noticeably faster
  when `data()` is called thousands of times per second during scrolling.

```python
from PySide6.QtWidgets import QAbstractItemView, QListView, QTreeView

DisplayRole = Qt.ItemDataRole.DisplayRole  # resolve once, reuse in data()
ForegroundRole = Qt.ItemDataRole.ForegroundRole


class ItemsView(QListView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setUniformItemSizes(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)


class Tree(QTreeView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setUniformRowHeights(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
```

Also worth doing in `data()`: return cached strings and shared `QColor`/`QFont` objects rather than
building new ones per call, and keep the branch on `role` as cheap as possible.

---

## Optimise custom painting

If you draw custom widgets, charts or overlays:

- **Cache static layers to a `QPixmap`.** Render static elements (grids, backgrounds, complex vector
  shapes) once into a `QPixmap`, then blit that pixmap in `paintEvent()` and only draw the moving
  elements on top.
- **Partial redraws.** Pass a dirty rectangle to `self.update(rect)` instead of `self.update()`, and
  skip drawing anything outside `event.region()`.
- **Mark opaque widgets.** If your custom widget paints its entire background, set
  `self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)` so Qt doesn't waste time erasing it
  before every frame.

```python
from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QWidget


class GridCanvas(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self._grid = QPixmap()  # rebuilt only on resize, not per frame

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._grid = self._render_grid(self.size())

    def paintEvent(self, event):
        dirty = event.rect()  # Qt already clips the painter to the update region
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.drawPixmap(dirty, self._grid, dirty)  # copy only what changed
        self._paint_dynamic(painter, dirty)

    def mouseMoveEvent(self, event):
        # repaint one cell instead of the whole canvas
        self.update(self._cell_rect(event.position()).toRect())
```

---

## Improve "perceived smoothness"

Raw 60 FPS still feels rigid if UI transitions are instant snaps.

- **Add micro-animations.** Use `QPropertyAnimation` (150–250 ms) with
  `QEasingCurve.Type.OutCubic` or `OutQuart` for collapsible panels, sidebars and opacity fades.
- **Turn on antialiasing.** In custom `QPainter` code, enable `QPainter.RenderHint.Antialiasing` and
  `QPainter.RenderHint.SmoothPixmapTransform` so rounded corners, curves and scaled icons don't look
  jagged.
- **Use a GPU viewport for heavy canvases.** If you have a `QGraphicsView` or custom plotting canvas,
  calling `view.setViewport(QOpenGLWidget())` offloads the canvas rendering to the GPU without leaving
  QtWidgets.

```python
from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt

anim = QPropertyAnimation(sidebar, b"maximumWidth", self)
anim.setDuration(180)
anim.setStartValue(0)
anim.setEndValue(sidebar.sizeHint().width())
anim.setEasingCurve(QEasingCurve.Type.OutCubic)
anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)
```

Keep animations cheap: animate a single geometry property or a custom float property that only
triggers one repaint, not a chain of child layout invalidations. Avoid `QGraphicsOpacityEffect` on
large widget trees, which forces an offscreen render of the whole subtree on every frame.

---

## Checklist

1. Reproduce the lag with `LagWatchdog` running; note the exact interaction that stalls.
2. Record `py-spy record --native` during that interaction and open the flamegraph.
3. Fix in this order: GUI-thread blocking → layout/repaint churn → item-view settings → painting →
   animation polish.
4. Re-run the watchdog and the event counter; both should stay quiet while idle.
5. Only then tune perceived smoothness, and keep every animation between 150–250 ms.
