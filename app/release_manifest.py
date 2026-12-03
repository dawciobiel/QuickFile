# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Read and write the ``SHA256SUMS`` release manifest.

Both the release publisher and the application downloader use this module, so
the wire format has one implementation. The format is the usual
``sha256sum`` one: a 64-character lowercase SHA-256, whitespace (optionally a
``*`` for binary mode) and a bare file name.
"""

import os
import re
from typing import Dict, Mapping

CHECKSUM_MANIFEST_NAME = "SHA256SUMS"

_LINE_PATTERN = re.compile(r"^([0-9a-f]{64})\s+\*?(\S+)$")


def parse_checksum_manifest(content: str) -> Dict[str, str]:
    """Return ``{file name: sha256}`` or raise ``ValueError``."""
    entries: Dict[str, str] = {}

    for number, line in enumerate(content.splitlines(), start=1):
        if not line.strip():
            continue
        match = _LINE_PATTERN.match(line)
        if match is None:
            raise ValueError(f"invalid checksum line {number}: {line!r}")

        digest, name = match.groups()
        if (
            not name
            or name in (".", "..")
            or os.path.basename(name) != name
            or "\\" in name
        ):
            raise ValueError(f"invalid file name on line {number}: {name!r}")
        if name in entries:
            raise ValueError(f"duplicate file name on line {number}: {name!r}")
        entries[name] = digest

    if not entries:
        raise ValueError("the checksum manifest is empty")
    return entries


def render_checksum_manifest(entries: Mapping[str, str]) -> str:
    """Render ``entries`` deterministically, sorted by file name."""
    lines = []
    for name in sorted(entries):
        digest = entries[name]
        if _LINE_PATTERN.match(f"{digest}  {name}") is None:
            raise ValueError(f"invalid manifest entry: {name!r}")
        lines.append(f"{digest}  {name}")
    return "\n".join(lines) + "\n"
