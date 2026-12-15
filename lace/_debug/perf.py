# -*- coding: utf-8 -*-
# Lace: Advanced PySide6 Docking System
# Copyright (c) 2026 opticsWolf
#
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of Lace.
# Licensed under the Apache License, Version 2.0.
#

"""Opt-in performance probes for a live Lace application.

Two probes, both logging to the ``lace.perf`` logger and both inert until
started:

- :class:`LagWatchdog` — a 16 ms timer that notices when the event loop missed
  its slot (a stall of more than ``threshold_ms``), i.e. the frames a user
  feels as a stutter.
- :class:`EventCounter` — an application-wide event filter that counts chosen
  event types per receiver and logs the busiest receivers every interval, i.e.
  *what* is producing all that work.

:func:`install_from_env` turns both on when ``LACE_PERF_DEBUG=1``.

Nothing here is imported by ``lace/__init__.py``; importing this module is the
opt-in.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Dict, FrozenSet, Iterable, List, Optional, Tuple

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication

LOGGER_NAME = "lace.perf"
"""Logger every probe writes to (``logging.getLogger(LOGGER_NAME)``)."""

ENV_VAR = "LACE_PERF_DEBUG"
"""Set to ``1`` to make :func:`install_from_env` install the probes."""

DEFAULT_EVENT_TYPES: FrozenSet[QEvent.Type] = frozenset(
    {QEvent.Type.Paint, QEvent.Type.LayoutRequest})
"""Event types :class:`EventCounter` counts unless told otherwise."""


def _type_name(event_type: QEvent.Type) -> str:
    """``QEvent.Type.Paint`` -> ``"Paint"`` (works on every PySide6 version)."""
    name = getattr(event_type, "name", None)
    return name if isinstance(name, str) else str(event_type)


def _receiver_name(receiver: QObject, use_object_name: bool = True) -> str:
    """A receiver as a short, log-friendly label.

    The object name when it has one (``panel_3`` says more than ``DockWidget``),
    else the class name; ``use_object_name=False`` groups by class alone.
    """
    try:
        name = receiver.objectName() if use_object_name else ""
    except RuntimeError:                    # the C++ object is already gone
        return "<deleted>"
    return name or type(receiver).__name__


class LagWatchdog(QObject):
    """Logs when the event loop stalls for longer than *threshold_ms*.

    A 16 ms timer asks to be woken up; the real gap since the previous tick is
    what a frame took. When that gap exceeds the threshold the loop was busy
    (a theme switch, a big repaint, a blocking call), so a warning with the
    measured gap goes to the ``lace.perf`` logger.

    Parameters:
        threshold_ms: gap, in milliseconds, that counts as a stall.
        interval_ms: timer period; 16 ms ≈ one 60 Hz frame.
    """

    def __init__(self, threshold_ms: float = 30, interval_ms: int = 16,
                 parent: Optional[QObject] = None):
        super().__init__(parent)
        self._threshold_ms = float(threshold_ms)
        self._logger = logging.getLogger(LOGGER_NAME)
        self._last = time.perf_counter()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(max(1, int(interval_ms)))
        self._timer.timeout.connect(self._on_tick)
        self.spikes: List[float] = []      # every gap over the threshold, in ms
        self.max_gap_ms: float = 0.0

    # -- state ------------------------------------------------------------
    @property
    def threshold_ms(self) -> float:
        return self._threshold_ms

    @property
    def running(self) -> bool:
        return self._timer.isActive()

    # -- control ----------------------------------------------------------
    def start(self) -> LagWatchdog:
        self._last = time.perf_counter()
        self.spikes.clear()
        self.max_gap_ms = 0.0
        self._timer.start()
        self._logger.debug("lag watchdog started (threshold %.1f ms)", self._threshold_ms)
        return self

    def stop(self) -> None:
        self._timer.stop()

    # -- probe ------------------------------------------------------------
    def _on_tick(self) -> None:
        now = time.perf_counter()
        gap_ms = (now - self._last) * 1000.0
        self._last = now
        self.max_gap_ms = max(self.max_gap_ms, gap_ms)
        if gap_ms > self._threshold_ms:
            self.spikes.append(gap_ms)
            self._logger.warning(
                "lace lag %.1f ms (> %.1f ms threshold): the event loop stalled "
                "for %d time(s) so far", gap_ms, self._threshold_ms, len(self.spikes))


class EventCounter(QObject):
    """Count events delivered through *app*, per receiver, every interval.

    Installs itself as an application-wide event filter (so it sees every
    object's events, not just one widget's) and counts only *types*. Each
    interval the busiest ``top`` receivers are logged, which names the widgets
    repainting or re-laying-out the most.

    Parameters:
        app: the ``QApplication`` to watch.
        interval_ms: how often to log a report.
        top: how many receivers each report lists.
        types: event types to count (default: ``Paint`` and ``LayoutRequest``).
        use_object_name: group by widget object name when there is one; False
            groups by class, which is what you want for "who gets all these
            events" totals.
    """

    def __init__(self, app: QApplication, interval_ms: int = 1000, top: int = 5,
                 types: Optional[Iterable[QEvent.Type]] = None,
                 use_object_name: bool = True,
                 parent: Optional[QObject] = None):
        super().__init__(parent)
        if app is None:
            raise ValueError("EventCounter needs a QApplication")
        self._app = app
        self._top = max(1, int(top))
        self._by_name = bool(use_object_name)
        self._types: FrozenSet[QEvent.Type] = (
            frozenset(types) if types is not None else DEFAULT_EVENT_TYPES)
        self._logger = logging.getLogger(LOGGER_NAME)
        self._counts: Dict[Tuple[str, str], int] = {}
        self.total = 0                 # events counted since start()/reset()
        self.reports = 0               # intervals logged so far
        self._started_at = 0.0
        self._installed = False
        self._timer = QTimer(self)
        self._timer.setInterval(max(1, int(interval_ms)))
        self._timer.timeout.connect(self._on_interval)

    # -- control ----------------------------------------------------------
    def start(self) -> EventCounter:
        if not self._installed:
            self._app.installEventFilter(self)
            self._installed = True
        self.reports = 0
        self.reset()
        self._timer.start()
        self._logger.debug("event counter started, counting %s",
                           ", ".join(sorted(_type_name(t) for t in self._types)))
        return self

    def stop(self) -> None:
        """Stop counting and remove the application event filter."""
        self._timer.stop()
        if self._installed:
            self._app.removeEventFilter(self)
            self._installed = False

    def reset(self) -> None:
        """Forget the counts and start the next interval's clock.

        ``reports`` is deliberately left alone: it counts the logged intervals
        over the counter's whole life, not since the last reset.
        """
        self._counts.clear()
        self.total = 0
        self._started_at = time.perf_counter()

    # -- results ----------------------------------------------------------
    def snapshot(self, top: Optional[int] = None) -> List[Tuple[str, str, int]]:
        """``[(receiver name, event type name, count), ...]``, busiest first."""
        rows = [(name, type_name, count)
                for (name, type_name), count in self._counts.items()]
        rows.sort(key=lambda row: (-row[2], row[0], row[1]))
        return rows if top is None else rows[:top]

    def report(self) -> List[Tuple[str, str, int]]:
        """Log the busiest receivers now; returns what was logged."""
        rows = self.snapshot(self._top)
        self.reports += 1
        elapsed_ms = (time.perf_counter() - self._started_at) * 1000.0
        headline = ", ".join(f"{name}:{type_name}={count}"
                             for name, type_name, count in rows) or "no events"
        self._logger.info("lace events %d in %.0f ms — top %d: %s",
                          self.total, elapsed_ms, len(rows), headline)
        return rows

    # -- probe ------------------------------------------------------------
    def _on_interval(self) -> None:
        self.report()
        self.reset()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:   # noqa: N802
        try:
            event_type = event.type()
        except RuntimeError:               # already-deleted event object
            return False
        if event_type in self._types:
            key = (_receiver_name(watched, self._by_name), _type_name(event_type))
            self._counts[key] = self._counts.get(key, 0) + 1
            self.total += 1
        return False                       # never swallow the event


def install_from_env(app: Optional[QApplication] = None
                     ) -> Optional[Tuple[LagWatchdog, EventCounter]]:
    """Install both probes when ``LACE_PERF_DEBUG=1``; ``None`` otherwise.

    Meant to be called once, right after the ``QApplication`` is created::

        app = QApplication(sys.argv)
        probes = install_from_env(app)

    Returns the ``(LagWatchdog, EventCounter)`` pair that was started, or
    ``None`` when the variable is unset (or no application exists).
    """
    if os.environ.get(ENV_VAR) != "1":
        return None
    app = app if app is not None else QApplication.instance()
    if app is None:
        return None
    watchdog = LagWatchdog().start()
    counter = EventCounter(app).start()
    logging.getLogger(LOGGER_NAME).info(
        "lace perf probes on (LACE_PERF_DEBUG=1): lag watchdog %.0f ms, "
        "event counter", watchdog.threshold_ms)
    return watchdog, counter


__all__ = [
    "DEFAULT_EVENT_TYPES",
    "ENV_VAR",
    "LOGGER_NAME",
    "EventCounter",
    "LagWatchdog",
    "install_from_env",
]
