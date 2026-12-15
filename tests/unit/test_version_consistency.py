# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""The package metadata version must match the application version.

The release workflow builds the wheel from ``pyproject.toml`` while the
application and archive names use ``__version__.py``. If those drift apart,
a release publishes a wheel whose filename and metadata name an older
version.
"""

import re
from pathlib import Path

from __version__ import __version__

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_package_metadata_version_matches_application_version():
    pyproject = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    project_section = pyproject.split("[project]", 1)[1].split("\n[", 1)[0]
    match = re.search(
        r'^version\s*=\s*"([^"]+)"', project_section, re.MULTILINE
    )

    assert match is not None
    assert match.group(1) == __version__
