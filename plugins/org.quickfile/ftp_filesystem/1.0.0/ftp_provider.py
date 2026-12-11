# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""FTP/FTPS provider for the remote file system plugin API.

Only browsing is implemented in this version. Creating, renaming and deleting
entries belongs to the next phase; keeping the connection read-only here means
a wrong panel action cannot damage a server by accident.
"""

import datetime
import ftplib
import logging
import posixpath
import re

from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteEntry,
    RemoteFileSystem,
    RemoteFileSystemError,
)

DEFAULT_TIMEOUT = 20

_LIST_LINE = re.compile(
    r"^([bcdlps-])([rwxstST-]{9})\s+"
    r"(?:\d+\s+)?"
    r"(\S+)\s+(\S+)\s+(\d+)\s+"
    r"([A-Z][a-z]{2}\s+\d{1,2}\s+(?:\d{2}:\d{2}|\d{4}))\s+"
    r"(.*)$"
)

_MONTHS = {
    "Jan": 1,
    "Feb": 2,
    "Mar": 3,
    "Apr": 4,
    "May": 5,
    "Jun": 6,
    "Jul": 7,
    "Aug": 8,
    "Sep": 9,
    "Oct": 10,
    "Nov": 11,
    "Dec": 12,
}

_MLSD_UNSUPPORTED_CODES = ("500", "501", "502", "504")


def _join(path, name):
    return posixpath.join(path or "/", name)


def _format_mlsd_time(value):
    if not value:
        return ""
    value = str(value)
    for pattern in ("%Y%m%d%H%M%S", "%Y%m%d%H%M%S.%f"):
        try:
            return datetime.datetime.strptime(value, pattern).strftime(
                "%Y-%m-%d %H:%M:%S"
            )
        except ValueError:
            continue
    return ""


def _format_list_time(value):
    try:
        month_name, day, time_or_year = value.split()
        month = _MONTHS[month_name]
        day = int(day)
        now = datetime.datetime.now()
        if ":" in time_or_year:
            hour, minute = (int(part) for part in time_or_year.split(":"))
            year = now.year
        else:
            hour = minute = 0
            year = int(time_or_year)
        return datetime.datetime(year, month, day, hour, minute).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
    except (KeyError, ValueError):
        return ""


def parse_list_line(line):
    """Parses one Unix ``LIST`` line into a :class:`RemoteEntry`.

    ``None`` is returned for headers (``total 42``), unsupported formats and
    empty lines. Kept as a module function so the fallback can be tested
    without a server.
    """
    match = _LIST_LINE.match((line or "").strip())
    if not match:
        return None

    kind, permissions, _owner, _group, size, modified, name = match.groups()
    if kind not in ("d", "l", "-"):
        return None

    # A symlink is listed as "name -> target"; show the link name only.
    name = name.split(" -> ", 1)[0].strip()
    if not name or name in (".", ".."):
        return None

    return RemoteEntry(
        name=name,
        path=name,
        is_dir=kind == "d",
        size=int(size),
        modified=_format_list_time(modified),
        permissions=permissions,
    )


class FtpFileSystem(RemoteFileSystem):
    """A read-only FTP or FTPS connection."""

    def __init__(self, profile, password=""):
        super().__init__(profile, password)
        self._client = None

    def _create_client(self):
        if self.profile.get("protocol") == "ftps":
            return ftplib.FTP_TLS()
        return ftplib.FTP()

    def _ensure_connected(self):
        if self._client is not None:
            return self._client

        host = self.profile.get("host", "")
        port = int(self.profile.get("port") or 21)
        username = self.profile.get("username") or "anonymous"
        password = self._password
        if username == "anonymous" and not password:
            password = "anonymous@"

        client = self._create_client()
        client.encoding = "utf-8"
        try:
            client.connect(host, port, timeout=DEFAULT_TIMEOUT)
            client.login(username, password)
            if self.profile.get("protocol") == "ftps":
                client.prot_p()
            client.set_pasv(True)
        except ftplib.error_perm as error:
            self._safe_close(client)
            if str(error).startswith("530"):
                raise RemoteAuthenticationError(
                    f"Authentication failed for '{host}'."
                ) from error
            raise RemoteFileSystemError(
                f"The FTP server rejected the login: {error}"
            ) from error
        except (OSError,) + ftplib.all_errors as error:
            self._safe_close(client)
            raise RemoteFileSystemError(
                f"Could not connect to '{host}:{port}': {error}"
            ) from error

        self._client = client
        return client

    @staticmethod
    def _safe_close(client):
        try:
            client.close()
        except Exception:
            pass

    def close(self):
        client, self._client = self._client, None
        if client is None:
            return
        try:
            client.quit()
        except Exception:
            pass
        finally:
            self._safe_close(client)

    def _reset_client(self):
        client, self._client = self._client, None
        if client is not None:
            self._safe_close(client)

    def _listdir(self, path):
        client = self._ensure_connected()
        path = path or "/"
        try:
            try:
                return self._list_with_mlsd(client, path)
            except ftplib.error_perm as error:
                if not str(error).startswith(_MLSD_UNSUPPORTED_CODES):
                    raise
                logging.info("FTP server does not support MLSD; falling back to LIST.")
                return self._list_with_list(client, path)
        except RemoteFileSystemError:
            raise
        except ftplib.error_perm as error:
            raise RemoteFileSystemError(
                f"Could not list '{path}': {error}"
            ) from error
        except Exception as error:
            # A timeout or a server restart can leave the socket dead. Drop
            # the client so the next refresh reconnects instead of reusing a
            # broken connection forever.
            self._reset_client()
            raise RemoteFileSystemError(
                f"Could not list '{path}': {error}"
            ) from error

    def _list_with_mlsd(self, client, path):
        entries = []
        for name, facts in client.mlsd(
            path, facts=["type", "size", "modify", "perm"]
        ):
            if name in (".", ".."):
                continue
            entry_type = facts.get("type", "")
            if entry_type in ("cdir", "pdir"):
                continue
            if "/" in name or "\\" in name:
                # A name with a separator cannot be represented in the panel.
                continue

            is_dir = entry_type == "dir"
            try:
                size = 0 if is_dir else int(facts.get("size", 0))
            except (TypeError, ValueError):
                size = 0

            entries.append(
                RemoteEntry(
                    name=name,
                    path=_join(path, name),
                    is_dir=is_dir,
                    size=size,
                    modified=_format_mlsd_time(facts.get("modify", "")),
                    permissions=facts.get("perm", ""),
                )
            )
        return entries

    def _list_with_list(self, client, path):
        lines = []
        client.retrlines(f"LIST {path}", lines.append)

        entries = []
        for line in lines:
            entry = parse_list_line(line)
            if entry is None:
                continue
            entry.path = _join(path, entry.name)
            entries.append(entry)
        return entries
