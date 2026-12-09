# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The main window must load the bundled application icon.

``MainWindow`` used to point at ``resources/icons/app_icon.png``, a file that
does not exist, so Qt silently installed a null icon.
"""


def test_main_window_loads_the_bundled_application_icon(main_window):
    window, _env = main_window

    icon = window.windowIcon()

    assert not icon.isNull()
    assert icon.availableSizes()
