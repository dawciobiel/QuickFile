# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Persistent state of resumable remote uploads between application runs.

The host keeps the URI of a provider-side resumable session, its confirmed
byte offset and provider metadata in a dedicated JSON file in the QuickFile
configuration directory. The file is written atomically with owner-only
permissions and is never ``settings.json``: it never contains passwords,
OAuth tokens or any other credential. Only task fields needed to plan and
resume an upload are stored.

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
TASK_FIELDS = (
    "task_id",
    "task_type",
    "source_paths",
    "destination_path",
    "options",
    "uploads",
    "updated_at",
)
SAFE_OPTIONS = (
    "direction",
    "overwrite",
    "move",
    "preserve_timestamp",
    "speed_limit_bytes_per_second",
    "action",
)
UPLOAD_FIELDS = (
    "source_path",
    "remote_path",
    "destination_path",
    "size",
    "session",
    "updated_at",
)
SESSION_FIELDS = ("uri", "offset", "metadata")
SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "credential",
    "authorization",
    "apikey",
    "api_key",
)


def quickfile_upload_state_path() -> str:
    """Returns the QuickFile-owned upload state file path."""
    return os.path.join(
        os.path.expanduser("~"),
        ".config",
        "QuickFile",
        "remote_uploads.json",
    )


def _safe_json(value, depth=0):
    """Returns a JSON-friendly copy with credential-looking keys dropped."""
    if depth > 8:
        return None
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if value == value else None  # drop NaN
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        items = [_safe_json(item, depth + 1) for item in value]
        return [item for item in items if item is not None]
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            name = str(key)
            lowered = name.casefold()
            if any(part in lowered for part in SENSITIVE_KEY_PARTS):
                continue
            converted = _safe_json(item, depth + 1)
            if converted is not None:
                cleaned[name] = converted
        return cleaned
    return None


def _safe_int(value, minimum=0):
    if isinstance(value, bool):
        return minimum
    try:
        return max(minimum, int(value))
    except (TypeError, ValueError):
        return minimum


def _sanitize_session(payload):
    if isinstance(payload, dict):
        raw_uri = payload.get("uri", "")
        raw_offset = payload.get("offset", 0)
        raw_metadata = payload.get("metadata", {})
    else:
        raw_uri = getattr(payload, "uri", "")
        raw_offset = getattr(payload, "offset", 0)
        raw_metadata = getattr(payload, "metadata", {})
    metadata = _safe_json(raw_metadata)
    if not isinstance(metadata, dict):
        metadata = {}
    return {
        "uri": str(raw_uri or ""),
        "offset": _safe_int(raw_offset),
        "metadata": metadata,
    }


def _sanitize_upload(payload):
    if not isinstance(payload, dict):
        return None
    cleaned = {
        "source_path": str(payload.get("source_path") or ""),
        "remote_path": str(payload.get("remote_path") or ""),
        "destination_path": str(payload.get("destination_path") or ""),
        "size": _safe_int(payload.get("size")),
        "session": _sanitize_session(payload.get("session") or {}),
        "updated_at": float(payload.get("updated_at") or time.time()),
    }
    return cleaned


def _sanitize_options(options):
    if not isinstance(options, dict):
        return {}
    cleaned = {}
    for key in SAFE_OPTIONS:
        if key not in options:
            continue
        value = _safe_json(options[key])
        if value is not None:
            cleaned[key] = value
    return cleaned


def _sanitize_task(record):
    if not isinstance(record, dict):
        return None
    task_id = str(record.get("task_id") or "").strip()
    if not task_id:
        return None
    sources = record.get("source_paths", [])
    if not isinstance(sources, (list, tuple)):
        sources = [sources]
    uploads = {}
    raw_uploads = record.get("uploads")
    if isinstance(raw_uploads, dict):
        for key, value in raw_uploads.items():
            upload = _sanitize_upload(value)
            if upload is not None:
                uploads[str(key)] = upload
    return {
        "task_id": task_id,
        "task_type": str(record.get("task_type") or "remote_transfer"),
        "source_paths": [str(item) for item in sources],
        "destination_path": str(record.get("destination_path") or ""),
        "options": _sanitize_options(record.get("options")),
        "uploads": uploads,
        "updated_at": float(record.get("updated_at") or time.time()),
    }


class RemoteUploadStateStore:
    """Reads and updates persisted resumable upload state."""

    def __init__(self, path: str | None = None):
        self._path = str(path) if path else quickfile_upload_state_path()
        self._lock = threading.Lock()

    @property
    def path(self) -> str:
        return self._path

    @staticmethod
    def _empty_state():
        return {"version": STATE_VERSION, "tasks": {}}

    def _load_unlocked(self):
        if not os.path.isfile(self._path):
            return self._empty_state()
        try:
            with open(self._path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, UnicodeError, ValueError) as error:
            logging.warning(
                "Could not read the remote upload state file %s: %s",
                self._path,
                error,
            )
            return self._empty_state()
        if not isinstance(payload, dict):
            return self._empty_state()
        raw_tasks = payload.get("tasks")
        if not isinstance(raw_tasks, dict):
            return self._empty_state()
        tasks = {}
        for key, value in raw_tasks.items():
            task_id = str(key).strip()
            if not task_id:
                continue
            task = _sanitize_task(value)
            if task is None:
                continue
            task["task_id"] = task_id
            tasks[task_id] = task
        return {"version": STATE_VERSION, "tasks": tasks}

    def _save_unlocked(self, state):
        directory = os.path.dirname(self._path) or "."
        content = (
            json.dumps(
                {"version": STATE_VERSION, "tasks": state.get("tasks", {})},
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
                prefix=".remote_uploads.", dir=directory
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
                "Could not write the remote upload state file %s: %s",
                self._path,
                error,
            )
            if temporary:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass

    def list_tasks(self) -> list[dict]:
        with self._lock:
            state = self._load_unlocked()
            return [
                json.loads(json.dumps(task))
                for task in state["tasks"].values()
            ]

    def get_task(self, task_id: str) -> dict | None:
        key = str(task_id or "").strip()
        if not key:
            return None
        with self._lock:
            task = self._load_unlocked()["tasks"].get(key)
            if task is None:
                return None
            return json.loads(json.dumps(task))

    def save_task(self, task_id: str, record: dict) -> None:
        key = str(task_id or "").strip()
        if not key:
            return
        payload = dict(record or {})
        payload["task_id"] = key
        sanitized = _sanitize_task(payload)
        if sanitized is None:
            return
        with self._lock:
            state = self._load_unlocked()
            previous = state["tasks"].get(key)
            if previous is not None and "uploads" not in (record or {}):
                sanitized["uploads"] = previous.get("uploads", {})
            state["tasks"][key] = sanitized
            self._save_unlocked(state)

    def remove_task(self, task_id: str) -> bool:
        key = str(task_id or "").strip()
        if not key:
            return False
        with self._lock:
            state = self._load_unlocked()
            if key not in state["tasks"]:
                return False
            del state["tasks"][key]
            self._save_unlocked(state)
            return True

    def _task_for_upload(self, state, task_id):
        task = state["tasks"].get(task_id)
        if task is None:
            task = {
                "task_id": task_id,
                "task_type": "remote_transfer",
                "source_paths": [],
                "destination_path": "",
                "options": {},
                "uploads": {},
                "updated_at": time.time(),
            }
        uploads = task.get("uploads")
        if not isinstance(uploads, dict):
            uploads = {}
            task["uploads"] = uploads
        return task

    def get_upload(self, task_id: str, destination_path: str) -> dict | None:
        key = str(task_id or "").strip()
        destination = str(destination_path or "")
        if not key or not destination:
            return None
        with self._lock:
            task = self._load_unlocked()["tasks"].get(key)
            if task is None:
                return None
            upload = task.get("uploads", {}).get(destination)
            if not isinstance(upload, dict):
                return None
            return json.loads(json.dumps(upload))

    def set_upload(
        self,
        task_id: str,
        destination_path: str,
        session,
        *,
        source_path: str = "",
        remote_path: str = "",
        size: int = 0,
    ) -> None:
        key = str(task_id or "").strip()
        destination = str(destination_path or "")
        if not key or not destination:
            return
        upload = {
            "source_path": str(source_path or ""),
            "remote_path": str(remote_path or ""),
            "destination_path": destination,
            "size": _safe_int(size),
            "session": _sanitize_session(session),
            "updated_at": time.time(),
        }
        with self._lock:
            state = self._load_unlocked()
            task = self._task_for_upload(state, key)
            uploads = task["uploads"]
            previous = uploads.get(destination)
            if isinstance(previous, dict):
                if not upload["source_path"]:
                    upload["source_path"] = str(
                        previous.get("source_path") or ""
                    )
                if not upload["remote_path"]:
                    upload["remote_path"] = str(
                        previous.get("remote_path") or ""
                    )
                if not upload["size"]:
                    upload["size"] = _safe_int(previous.get("size"))
            uploads[destination] = upload
            task["updated_at"] = time.time()
            state["tasks"][key] = _sanitize_task(task)
            self._save_unlocked(state)

    def remove_upload(self, task_id: str, destination_path: str) -> bool:
        key = str(task_id or "").strip()
        destination = str(destination_path or "")
        if not key or not destination:
            return False
        with self._lock:
            state = self._load_unlocked()
            task = state["tasks"].get(key)
            if task is None:
                return False
            uploads = task.get("uploads", {})
            if destination not in uploads:
                return False
            del uploads[destination]
            task["updated_at"] = time.time()
            state["tasks"][key] = _sanitize_task(task)
            self._save_unlocked(state)
            return True
