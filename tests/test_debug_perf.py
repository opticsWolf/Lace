# -*- coding: utf-8 -*-
"""The opt-in perf probes: the lag watchdog and the event counter.

``lace/_debug/perf.py`` is what ``dev_smoke/perf_bench.py`` (and any app with
``LACE_PERF_DEBUG=1``) uses to see a stall and to name the receivers making the
traffic. These tests keep both honest: the watchdog must fire on a real stall
and stay quiet when it is not running, the counter must count the paints it is
told to count, and importing ``lace`` must not drag the probes in.
"""

import logging
import os
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from lace._debug.perf import (
    ENV_VAR,
    EventCounter,
    LagWatchdog,
    install_from_env,
)

LOGGER = "lace.perf"
ROOT = Path(__file__).resolve().parent.parent


def pump(qapp, seconds=2.0, until=None):
    """Run the event loop by hand until *until* is true (or time runs out)."""
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        qapp.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.002)
    return True if until is None else bool(until())


def messages(caplog):
    return [record.getMessage() for record in caplog.records if record.name == LOGGER]


# ─────────────────────────────────────────────────────────────────────────
#  LagWatchdog
# ─────────────────────────────────────────────────────────────────────────

def test_the_watchdog_logs_a_forced_stall(qapp, caplog):
    watchdog = LagWatchdog(threshold_ms=30)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        watchdog.start()
        try:
            time.sleep(0.15)                 # the stall: no events for 150 ms
            fired = pump(qapp, until=lambda: bool(watchdog.spikes))
        finally:
            watchdog.stop()

    assert fired, "the watchdog never noticed a 150 ms stall"
    assert watchdog.max_gap_ms >= 100, watchdog.max_gap_ms
    logged = messages(caplog)
    assert any("lag" in line and "threshold" in line for line in logged), logged


def test_a_watchdog_that_was_not_started_stays_quiet(qapp, caplog):
    watchdog = LagWatchdog(threshold_ms=30)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        time.sleep(0.1)
        pump(qapp, 0.3)

    assert watchdog.spikes == []
    assert messages(caplog) == []
    assert watchdog.running is False


def test_stopping_the_watchdog_stops_the_reports(qapp, caplog):
    watchdog = LagWatchdog(threshold_ms=5).start()
    try:
        time.sleep(0.05)
        pump(qapp, until=lambda: bool(watchdog.spikes))
    finally:
        watchdog.stop()
    seen = len(watchdog.spikes)

    with caplog.at_level(logging.WARNING, logger=LOGGER):
        caplog.clear()
        time.sleep(0.05)
        pump(qapp, 0.2)

    assert len(watchdog.spikes) == seen, "a stopped watchdog kept measuring"
    assert messages(caplog) == []


# ─────────────────────────────────────────────────────────────────────────
#  EventCounter
# ─────────────────────────────────────────────────────────────────────────

def test_the_counter_counts_the_paints_of_a_named_widget(qapp):
    target = QWidget()
    target.setObjectName("paint_target")
    layout = QVBoxLayout(target)
    layout.addWidget(QLabel("painted"))
    counter = EventCounter(qapp, interval_ms=10 ** 6, top=5)
    counter.start()
    try:
        target.show()
        for _ in range(3):
            qapp.processEvents()
            target.repaint()
            qapp.processEvents()
    finally:
        counter.stop()

    counts = {(name, kind): count for name, kind, count in counter.snapshot()}
    assert counts.get(("paint_target", "Paint"), 0) >= 3, counts
    assert counter.total >= 3


def test_the_counter_counts_layout_requests(qapp):
    host = QWidget()
    host.setObjectName("layout_target")
    layout = QVBoxLayout(host)
    layout.addWidget(QLabel("laid out"))
    counter = EventCounter(qapp, interval_ms=10 ** 6, top=5)
    counter.start()
    try:
        host.show()
        qapp.processEvents()
        host.resize(321, 234)                 # asks for a layout
        qapp.processEvents()
    finally:
        counter.stop()

    counts = {(name, kind): count for name, kind, count in counter.snapshot()}
    assert counts.get(("layout_target", "LayoutRequest"), 0) >= 1, counts


def test_the_counter_can_group_by_class_instead_of_name(qapp):
    target = QWidget()
    target.setObjectName("named_target")
    layout = QVBoxLayout(target)
    layout.addWidget(QLabel("x"))
    counter = EventCounter(qapp, interval_ms=10 ** 6, top=5, use_object_name=False)
    counter.start()
    try:
        target.show()
        for _ in range(2):
            qapp.processEvents()
            target.repaint()
            qapp.processEvents()
    finally:
        counter.stop()

    rows = counter.snapshot()
    assert any(kind == "Paint" for _name, kind, _count in rows), rows
    assert all(name != "named_target" for name, _kind, _count in rows), rows


def test_stop_removes_the_filter(qapp):
    target = QWidget()
    target.setObjectName("stopped_target")
    layout = QVBoxLayout(target)
    layout.addWidget(QLabel("x"))
    counter = EventCounter(qapp, interval_ms=10 ** 6, top=5).start()
    target.show()
    qapp.processEvents()
    target.repaint()
    qapp.processEvents()
    counter.stop()
    counted = counter.total
    assert counted >= 1

    for _ in range(3):
        target.repaint()
        qapp.processEvents()

    assert counter.total == counted, "a stopped counter kept counting"


def test_the_counter_logs_its_interval_report(qapp, caplog):
    target = QWidget()
    target.setObjectName("reported_target")
    layout = QVBoxLayout(target)
    layout.addWidget(QLabel("x"))
    counter = EventCounter(qapp, interval_ms=20, top=3)
    with caplog.at_level(logging.INFO, logger=LOGGER):
        counter.start()
        try:
            target.show()
            target.repaint()
            pump(qapp, 2.0, until=lambda: any(
                "reported_target" in line for line in messages(caplog)))
        finally:
            counter.stop()

    assert counter.reports >= 1
    reports = [line for line in messages(caplog) if line.startswith("lace events")]
    assert reports, messages(caplog)
    assert any("reported_target" in line for line in reports), reports


def test_reset_starts_the_counts_over(qapp):
    counter = EventCounter(qapp, interval_ms=10 ** 6)
    counter.start()
    try:
        qapp.processEvents()
        counter.reset()
        assert counter.total == 0
        assert counter.snapshot() == []
    finally:
        counter.stop()


# ─────────────────────────────────────────────────────────────────────────
#  install_from_env
# ─────────────────────────────────────────────────────────────────────────

def test_install_from_env_does_nothing_without_the_variable(qapp, monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    assert install_from_env(qapp) is None


def test_install_from_env_starts_both_probes(qapp, monkeypatch):
    monkeypatch.setenv(ENV_VAR, "1")
    probes = install_from_env(qapp)
    assert probes is not None
    watchdog, counter = probes
    try:
        assert isinstance(watchdog, LagWatchdog) and watchdog.running
        assert isinstance(counter, EventCounter)
        target = QWidget()
        target.setObjectName("env_target")
        target.show()
        target.repaint()
        qapp.processEvents()
        assert counter.total >= 1, "the counter installed by the env var counts nothing"
    finally:
        watchdog.stop()
        counter.stop()


# ─────────────────────────────────────────────────────────────────────────
#  Keeping it opt-in
# ─────────────────────────────────────────────────────────────────────────

def test_importing_lace_does_not_import_the_debug_package():
    script = (
        "import sys; import lace; "
        "print(any(m == 'lace._debug' or m.startswith('lace._debug.') "
        "for m in sys.modules))"
    )
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    out = subprocess.run([sys.executable, "-c", script], capture_output=True,
                         text=True, cwd=str(ROOT), env=env, timeout=120, check=False)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "False", out.stdout
