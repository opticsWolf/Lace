# -*- coding: utf-8 -*-
# Lace: Advanced PySide6 Docking System
# Copyright (c) 2026 opticsWolf
#
# SPDX-License-Identifier: Apache-2.0
#
# This file is part of Lace.
# Licensed under the Apache License, Version 2.0.
#

"""Opt-in debugging helpers — nothing here is imported by ``lace/__init__.py``.

These modules are for measuring a running Lace app, not for shipping it: an
application that never imports ``lace._debug`` pays no cost at all (no extra
imports, timers or event filters).

Available modules:

- :mod:`lace._debug.perf` — event-loop lag watchdog and a window-wide event
  counter that names the hottest receivers.

Typical use, straight after the ``QApplication`` exists::

    from lace._debug.perf import install_from_env
    install_from_env(app)          # active when LACE_PERF_DEBUG=1
"""

__all__ = ["perf"]
