# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Frozen Windows and macOS builds must call ``freeze_support`` first.

Without it, every sandboxed plugin starts a new copy of the whole application,
which starts more plugins and hangs the binary. Linux uses ``fork`` and does
not expose the bug, so this is covered separately from the smoke test.
"""

import main


def test_run_enables_frozen_multiprocessing_before_starting(monkeypatch):
    calls = []
    monkeypatch.setattr(
        main.multiprocessing,
        "freeze_support",
        lambda: calls.append("freeze_support"),
    )
    monkeypatch.setattr(main, "main", lambda: calls.append("main"))

    main.run()

    assert calls == ["freeze_support", "main"]
