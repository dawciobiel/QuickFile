# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Shared ``.checksum`` file naming and formatting for local and remote results.

A checksum result is stored next to the source file as
``<file name>.checksum``. With one algorithm the file keeps the standard
``<digest>  <file name>`` format understood by tools such as ``sha256sum``.
When more than one digest was calculated, every line is labelled with its
algorithm: ``<algorithm>: <digest>  <file name>``.
"""

from __future__ import annotations

import os
from typing import Mapping

from utils.win_paths import extended_path


def checksum_file_path(file_path: str) -> str:
    """Returns the local ``.checksum`` path stored next to ``file_path``."""
    return f"{file_path}.checksum"


def format_checksum_content(
    digests: Mapping[str, str], file_name: str
) -> str:
    """Formats the text written to a ``.checksum`` file."""
    entries = sorted(digests.items())
    if len(entries) == 1:
        digest = entries[0][1]
        return f"{digest}  {file_name}\n"
    return "".join(
        f"{algorithm}: {digest}  {file_name}\n"
        for algorithm, digest in entries
    )


def write_local_checksum(file_path: str, digests: Mapping[str, str]) -> str:
    """Writes the local ``.checksum`` file next to ``file_path``."""
    target = checksum_file_path(file_path)
    content = format_checksum_content(
        digests, os.path.basename(file_path)
    )
    with open(
        extended_path(target), "w", encoding="utf-8", newline="\n"
    ) as handle:
        handle.write(content)
    return target
