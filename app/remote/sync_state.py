# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Persistent snapshots used for two-way synchronization deletions.

Two-way synchronization can only tell a new file from a deleted one by
remembering the state of the last successful run. The snapshot is stored in a
dedicated JSON file in the QuickFile configuration directory, written
atomically with owner-only permissions and never in ``settings.json``. It
contains only relative paths, entry kinds, sizes and modification times; no
password, token or other credential ever reaches the file.

Specification: ``docs/architecture/plugins/ftp-filesystem.md``.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time

STATE_VERSION = 1
ENTRY_KINDS = ("file", "dir")


def quickfile_sync_state_path() -> str:
    """Returns the QuickFile-owned synchronization state file path."""
    return os.path.join(
        os.path.expanduser("~"),
        ".config",
        "QuickFile",
        "sync_state.json",
    )


def _safe_int(value, minimum=0):
    if isinstance(value, bool):
        return minimum
    try:
        return max(minimum, int(value))
    except (TypeError, ValueError):
        return minimum


def _safe_relative_path(value):
    if not isinstance(value, str) or not value or value.startswith("/"):
        return None
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    return value


def _sanitize_entry(value):
    if isinstance(value, dict):
        kind = str(value.get("kind") or "")
        size = value.get("size", 0)
        mtime = value.get("mtime", 0)
    elif isinstance(value, (list, tuple)) and len(value) == 3:
        kind = str(value[0] or "")
        size = value[1]
        mtime = value[2]
    else:
        return None
    if kind not in ENTRY_KINDS:
        return None
    try:
        mtime_value = max(0, int(float(mtime or 0)))
    except (TypeError, ValueError):
        mtime_value = 0
    if kind == "dir":
        return {"kind": "dir"}
    return {
        "kind": "file",
        "size": _safe_int(size),
        "mtime": mtime_value,
    }


def sanitize_tree(entries):
    """Returns a JSON-friendly ``{relative_path: entry}`` mapping."""
    if entries is None:
        return {}
    if isinstance(entries, dict):
        items = entries.items()
    else:
        items = entries
    cleaned = {}
    for path, value in items:
        safe_path = _safe_relative_path(path)
        if safe_path is None:
            continue
        entry = _sanitize_entry(value)
        if entry is None:
            continue
        cleaned[safe_path] = entry
    return cleaned


def _entry_tuple(entry):
    if not isinstance(entry, dict):
        return None
    kind = str(entry.get("kind") or "")
    if kind == "dir":
        return ("dir", 0, 0)
    if kind == "file":
        return (
            "file",
            _safe_int(entry.get("size")),
            _safe_int(entry.get("mtime")),
        )
    return None


class SyncStateStore:
    """Reads and updates persisted synchronization snapshots."""

    def __init__(self, path: str | None = None):
        self._path = str(path) if path else quickfile_sync_state_path()
        self._lock = threading.Lock()

    @property
    def path(self) -> str:
        return self._path

    @staticmethod
    def _empty_state():
        return {"version": STATE_VERSION, "pairs": {}}

    def _load_unlocked(self):
        if not os.path.isfile(self._path):
            return self._empty_state()
        try:
            with open(self._path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, UnicodeError, ValueError) as error:
            logging.warning(
                "Could not read the synchronization state file %s: %s",
                self._path,
                error,
            )
            return self._empty_state()
        if not isinstance(payload, dict):
            return self._empty_state()
        raw_pairs = payload.get("pairs")
        if not isinstance(raw_pairs, dict):
            return self._empty_state()
        pairs = {}
        for key, value in raw_pairs.items():
            pair_key = str(key or "").strip()
            if not pair_key or not isinstance(value, dict):
                continue
            pairs[pair_key] = {
                "left": sanitize_tree(value.get("left")),
                "right": sanitize_tree(value.get("right")),
                "updated_at": float(value.get("updated_at") or 0),
            }
        return {"version": STATE_VERSION, "pairs": pairs}

    def _save_unlocked(self, state):
        directory = os.path.dirname(self._path) or "."
        content = (
            json.dumps(
                {"version": STATE_VERSION, "pairs": state.get("pairs", {})},
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n"
        ).encode("utf-8")
        temporary = ""
        try:
            os.makedirs(directory, mode=0o700, exist_ok=True)
            handle, temporary = tempfile.mkstemp(
                prefix=".sync_state.", dir=directory
            )
            with os.fdopen(handle, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, self._path)
            try:
                os.chmod(self._path, 0o600)
            except OSError:
                pass
        except OSError as error:
            logging.warning(
                "Could not write the synchronization state file %s: %s",
                self._path,
                error,
            )
            if temporary:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass

    def get_pair(self, pair_key: str):
        """Returns ``{"left": {rel: tuple}, "right": {...}}`` or ``None``."""
        key = str(pair_key or "").strip()
        if not key:
            return None
        with self._lock:
            pair = self._load_unlocked()["pairs"].get(key)
            if pair is None:
                return None
            result = {}
            for side in ("left", "right"):
                entries = {}
                for path, entry in pair.get(side, {}).items():
                    parsed = _entry_tuple(entry)
                    if parsed is not None:
                        entries[path] = parsed
                result[side] = entries
            return result

    def save_pair(
        self,
        pair_key: str,
        left_entries,
        right_entries,
    ) -> None:
        key = str(pair_key or "").strip()
        if not key:
            return
        record = {
            "left": sanitize_tree(left_entries),
            "right": sanitize_tree(right_entries),
            "updated_at": time.time(),
        }
        with self._lock:
            state = self._load_unlocked()
            state["pairs"][key] = record
            self._save_unlocked(state)
