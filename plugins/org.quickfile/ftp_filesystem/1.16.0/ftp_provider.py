# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""FTP/FTPS provider for the remote file system plugin API.

Browsing has its own lock; transfers and mutations reuse it so a background
listing cannot interleave commands with a download or upload on the shared
control connection. Cancelling a transfer drops the connection, because the
server may still be sending the final reply to the interrupted command.
"""

import calendar
import datetime
import ftplib
import io
import logging
import posixpath
import re
import ssl
import stat
import threading
import time

from cryptography import x509

from app.plugin_system.api import (
    RemoteAuthenticationError,
    RemoteEntry,
    RemoteFileSystem,
    RemoteFileSystemError,
    RemoteTransferCancelled,
)
from app.remote.known_certificates import (
    KnownCertificatesError,
    certificate_fingerprint,
    certificate_host_name,
    quickfile_known_certificates_path,
    save_trusted_certificate,
    trusted_certificate,
)
from app.remote.revocation import check_certificate_revocation
from app.remote.streaming import StreamPipe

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


class _ProgressReader:
    """File wrapper that lets an upload pause, cancel and report chunks."""

    def __init__(self, handle, progress=None, checkpoint=None):
        self._handle = handle
        self._progress = progress
        self._checkpoint = checkpoint
        self.total = 0

    def read(self, size=-1):
        if self._checkpoint is not None:
            self._checkpoint()
        chunk = self._handle.read(size)
        if chunk:
            self.total += len(chunk)
            if self._progress is not None:
                self._progress(len(chunk))
        return chunk


def _join(path, name):
    return posixpath.join(path or "/", name)


def _permissions_to_mode(permissions):
    """Converts nine Unix ``rwx`` characters into permission bits."""
    permissions = str(permissions or "")
    if len(permissions) != 9:
        return 0
    mode = 0
    if permissions[0] == "r":
        mode |= 0o400
    if permissions[1] == "w":
        mode |= 0o200
    if permissions[2] in ("x", "s"):
        mode |= 0o100
    if permissions[2] in ("s", "S"):
        mode |= 0o4000
    if permissions[3] == "r":
        mode |= 0o040
    if permissions[4] == "w":
        mode |= 0o020
    if permissions[5] in ("x", "s"):
        mode |= 0o010
    if permissions[5] in ("s", "S"):
        mode |= 0o2000
    if permissions[6] == "r":
        mode |= 0o004
    if permissions[7] == "w":
        mode |= 0o002
    if permissions[8] in ("x", "t"):
        mode |= 0o001
    if permissions[8] in ("t", "T"):
        mode |= 0o1000
    return mode


def _permissions_from_mode(mode):
    try:
        mode = int(mode) & 0o7777
    except (TypeError, ValueError):
        return ""
    if not mode:
        return ""
    return stat.filemode(stat.S_IFREG | mode)[1:]


def _parse_mlsd_mode(value):
    if value is None:
        return 0
    if isinstance(value, bool):
        return 0
    try:
        if isinstance(value, int):
            parsed = value
        else:
            text = str(value).strip()
            if not text:
                return 0
            parsed = int(text, 8)
    except (TypeError, ValueError):
        return 0
    if parsed < 0:
        return 0
    return stat.S_IMODE(parsed)


def _first_fact(facts, *keys):
    for key in keys:
        value = facts.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _validated_mode(mode):
    if isinstance(mode, bool):
        raise RemoteFileSystemError(f"Invalid permission mode: {mode!r}")
    try:
        parsed = int(mode)
    except (TypeError, ValueError) as error:
        raise RemoteFileSystemError(
            f"Invalid permission mode: {mode!r}"
        ) from error
    if parsed < 0 or parsed > 0o7777:
        raise RemoteFileSystemError(f"Invalid permission mode: {mode!r}")
    return parsed


def _validated_identity(value, label):
    """Validates one owner/group token for an FTP SITE command."""
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise RemoteFileSystemError(f"Invalid {label}: {value!r}")
    text = value.strip()
    if not text:
        return ""
    if len(text) > 255 or any(
        character.isspace() or not character.isprintable()
        for character in text
    ):
        raise RemoteFileSystemError(f"Invalid {label}: {value!r}")
    return text


def _parse_mlsd_time(value):
    value = str(value or "")
    for pattern in ("%Y%m%d%H%M%S", "%Y%m%d%H%M%S.%f"):
        try:
            parsed = datetime.datetime.strptime(value, pattern)
        except ValueError:
            continue
        # RFC 3659 defines the MLSD ``modify`` fact in UTC.
        epoch = calendar.timegm(parsed.timetuple()) + parsed.microsecond / 1e6
        return parsed.strftime("%Y-%m-%d %H:%M:%S"), float(epoch)
    return "", 0.0


def _parse_list_time(value):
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
        return datetime.datetime(year, month, day, hour, minute)
    except (KeyError, ValueError):
        return None


def parse_list_line(line):
    """Parses one Unix ``LIST`` line into a :class:`RemoteEntry`.

    ``None`` is returned for headers (``total 42``), unsupported formats and
    empty lines. Kept as a module function so the fallback can be tested
    without a server.
    """
    match = _LIST_LINE.match((line or "").strip())
    if not match:
        return None

    kind, permissions, owner, group, size, modified, name = match.groups()
    if kind not in ("d", "l", "-"):
        return None

    is_symlink = kind == "l"
    link_target = ""
    if is_symlink:
        # Symlinks are listed as "name -> target"; keep both values.
        if " -> " in name:
            name, link_target = name.split(" -> ", 1)
        name = name.strip()
        link_target = link_target.strip()
    else:
        name = name.strip()
    if not name or name in (".", ".."):
        return None
    if "/" in name or "\\" in name:
        # A name cannot address a different directory on the client.
        return None

    modified_time = _parse_list_time(modified)
    if modified_time is None:
        modified = ""
        modified_epoch = 0.0
    else:
        modified_epoch = float(time.mktime(modified_time.timetuple()))
        modified = modified_time.strftime("%Y-%m-%d %H:%M:%S")

    return RemoteEntry(
        name=name,
        path=name,
        is_dir=kind == "d",
        size=int(size),
        modified=modified,
        permissions=permissions,
        modified_epoch=modified_epoch,
        is_symlink=is_symlink,
        link_target=link_target,
        owner=owner,
        group=group,
        mode=_permissions_to_mode(permissions),
    )


class _PinnedFTP_TLS(ftplib.FTP_TLS):
    """FTP_TLS whose data connections pin the accepted leaf certificate."""

    def __init__(self, *args, expected_fingerprint=None, **kwargs):
        self._expected_fingerprint = expected_fingerprint
        super().__init__(*args, **kwargs)

    def pin(self, fingerprint):
        """Pins data connections to an accepted certificate fingerprint."""
        self._expected_fingerprint = fingerprint

    def ntransfercmd(self, cmd, rest=None):
        conn, size = super().ntransfercmd(cmd, rest)
        if self._expected_fingerprint is not None:
            try:
                certificate = conn.getpeercert(binary_form=True)
            except Exception as error:
                conn.close()
                raise RemoteAuthenticationError(
                    "The FTPS data connection certificate could not be "
                    "verified."
                ) from error
            actual = certificate_fingerprint(certificate)
            if actual != self._expected_fingerprint:
                conn.close()
                raise RemoteAuthenticationError(
                    "The FTPS data connection certificate changed."
                )
        return conn, size


class FtpFileSystem(RemoteFileSystem):
    """An FTP or FTPS connection with shared browsing and transfer calls."""

    def __init__(self, profile, password=""):
        super().__init__(profile, password)
        self._client = None

    def _create_client(self, context=None, expected_fingerprint=None):
        if self.profile.get("protocol") == "ftps":
            if context is None:
                context = ssl.create_default_context()
            return _PinnedFTP_TLS(
                context=context,
                expected_fingerprint=expected_fingerprint,
            )
        return ftplib.FTP()

    @staticmethod
    def _permissive_context():
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context

    def _open_client(self):
        host = self.profile.get("host", "")
        port = int(self.profile.get("port") or 21)
        username = self.profile.get("username") or "anonymous"
        password = self._password
        if username == "anonymous" and not password:
            password = "anonymous@"

        try:
            if self.profile.get("protocol") == "ftps":
                return self._connect_ftps(host, port, username, password)
            return self._connect_ftp(host, port, username, password)
        except RemoteFileSystemError:
            raise
        except ftplib.error_perm as error:
            if str(error).startswith("530"):
                raise RemoteAuthenticationError(
                    f"Authentication failed for '{host}'."
                ) from error
            raise RemoteFileSystemError(
                f"The FTP server rejected the login: {error}"
            ) from error
        except (OSError,) + ftplib.all_errors as error:
            raise RemoteFileSystemError(
                f"Could not connect to '{host}:{port}': {error}"
            ) from error
        except Exception as error:
            raise RemoteFileSystemError(
                f"Could not connect to '{host}:{port}': {error}"
            ) from error

    def _ensure_connected(self):
        if self._client is not None:
            return self._client
        self._client = self._open_client()
        return self._client

    def _connect_ftp(self, host, port, username, password):
        client = self._create_client()
        client.encoding = "utf-8"
        try:
            client.connect(host, port, timeout=DEFAULT_TIMEOUT)
            client.login(username, password)
            client.set_pasv(True)
        except Exception:
            self._safe_close(client)
            raise
        return client

    def _open_ftps_control(self, host, port, context, expected_fingerprint):
        client = self._create_client(
            context=context,
            expected_fingerprint=expected_fingerprint,
        )
        client.encoding = "utf-8"
        try:
            client.connect(host, port, timeout=DEFAULT_TIMEOUT)
            client.auth()
            if expected_fingerprint is not None:
                certificate = client.sock.getpeercert(binary_form=True)
                if (
                    certificate_fingerprint(certificate)
                    != expected_fingerprint
                ):
                    raise RemoteAuthenticationError(
                        f"The FTPS certificate for '{host}' changed."
                    )
        except Exception:
            self._safe_close(client)
            raise
        return client

    @staticmethod
    def _finish_ftps_login(client, username, password):
        client.login(username, password)
        client.prot_p()
        client.set_pasv(True)

    @staticmethod
    def _certificate_info(host, port, certificate):
        try:
            parsed = x509.load_der_x509_certificate(certificate)
        except Exception as error:
            raise RemoteFileSystemError(
                f"Could not read the FTPS certificate for '{host}'."
            ) from error
        return {
            "host": certificate_host_name(host, port),
            "hostname": str(host),
            "port": int(port),
            "subject": parsed.subject.rfc4514_string(),
            "issuer": parsed.issuer.rfc4514_string(),
            "fingerprint": certificate_fingerprint(certificate),
        }

    @staticmethod
    def _ensure_not_revoked(client, host):
        try:
            certificate = client.sock.getpeercert(binary_form=True)
        except Exception as error:
            logging.warning(
                "Could not inspect the FTPS certificate for '%s': %s",
                host,
                error,
            )
            return
        try:
            result = check_certificate_revocation(certificate)
        except Exception as error:
            logging.warning(
                "Could not check FTPS certificate revocation for '%s': %s",
                host,
                error,
            )
            return
        if result.status == "revoked":
            raise RemoteAuthenticationError(
                f"The FTPS certificate for '{host}' has been revoked "
                f"({result.source})."
            )
        if result.status != "good":
            if result.reason == "no revocation endpoints":
                logging.debug(
                    "No FTPS certificate revocation endpoints for '%s'.",
                    host,
                )
            else:
                logging.warning(
                    "Could not check FTPS certificate revocation for '%s': %s",
                    host,
                    result.reason,
                )

    def _connect_ftps(self, host, port, username, password):
        trust_name = certificate_host_name(host, port)
        try:
            stored = trusted_certificate(trust_name)
        except KnownCertificatesError as error:
            raise RemoteFileSystemError(str(error)) from error

        if stored:
            client = self._open_ftps_control(
                host, port, self._permissive_context(), stored
            )
            try:
                self._ensure_not_revoked(client, host)
                self._finish_ftps_login(client, username, password)
            except Exception:
                self._safe_close(client)
                raise
            return client

        try:
            client = self._open_ftps_control(
                host, port, ssl.create_default_context(), None
            )
        except ssl.SSLCertVerificationError:
            client = None

        if client is not None:
            try:
                self._ensure_not_revoked(client, host)
                self._finish_ftps_login(client, username, password)
            except Exception:
                self._safe_close(client)
                raise
            return client

        client = self._open_ftps_control(
            host, port, self._permissive_context(), None
        )
        try:
            certificate = client.sock.getpeercert(binary_form=True)
            info = self._certificate_info(host, port, certificate)
            if self._certificate_prompt is None:
                raise RemoteAuthenticationError(
                    f"Certificate verification failed for '{host}'."
                )
            if not self._certificate_prompt(info):
                raise RemoteAuthenticationError(
                    f"Certificate verification was cancelled for '{host}'."
                )
            self._ensure_not_revoked(client, host)
            client.pin(info["fingerprint"])
            self._finish_ftps_login(client, username, password)
        except Exception:
            self._safe_close(client)
            raise

        try:
            save_trusted_certificate(trust_name, info["fingerprint"])
        except KnownCertificatesError as error:
            logging.warning(
                "Could not save the FTPS certificate to %s: %s",
                quickfile_known_certificates_path(),
                error,
            )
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
            path,
            facts=[
                "type",
                "size",
                "modify",
                "perm",
                "unix.mode",
                "unix.uid",
                "unix.gid",
            ],
        ):
            if name in (".", ".."):
                continue
            entry_type = facts.get("type", "")
            if entry_type in ("cdir", "pdir"):
                continue
            if "/" in name or "\\" in name:
                # A name with a separator cannot be represented in the panel.
                continue

            is_symlink = entry_type.startswith("OS.unix=slink") or entry_type in (
                "OS.unix=symlink",
                "link",
            )
            link_target = ""
            if is_symlink and ":" in entry_type:
                link_target = entry_type.split(":", 1)[1]
            is_dir = entry_type == "dir"
            try:
                size = 0 if is_dir else int(facts.get("size", 0))
            except (TypeError, ValueError):
                size = 0
            modified, modified_epoch = _parse_mlsd_time(
                facts.get("modify", "")
            )
            mode = _parse_mlsd_mode(
                facts.get("unix.mode", facts.get("UNIX.mode"))
            )
            permissions = (
                _permissions_from_mode(mode)
                or str(facts.get("perm", "") or "")
            )
            owner = _first_fact(facts, "unix.owner", "UNIX.owner", "unix.uid", "UNIX.uid")
            group = _first_fact(facts, "unix.group", "UNIX.group", "unix.gid", "UNIX.gid")

            entries.append(
                RemoteEntry(
                    name=name,
                    path=_join(path, name),
                    is_dir=is_dir,
                    size=size,
                    modified=modified,
                    permissions=permissions,
                    modified_epoch=modified_epoch,
                    is_symlink=is_symlink,
                    link_target=link_target,
                    owner=owner,
                    group=group,
                    mode=mode,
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

    def _transfer(self, action, operation):
        with self._lock:
            client = self._ensure_connected()
            try:
                return operation(client)
            except RemoteTransferCancelled:
                # The final reply of the interrupted command may still be on
                # the control channel; reconnect instead of guessing.
                self._reset_client()
                raise
            except RemoteFileSystemError:
                raise
            except ftplib.error_perm as error:
                raise RemoteFileSystemError(f"{action}: {error}") from error
            except Exception as error:
                # A dropped data connection must not poison the control channel.
                self._reset_client()
                raise RemoteFileSystemError(f"{action}: {error}") from error

    def download_file(
        self, remote_path, local_path, progress=None, checkpoint=None, offset=0
    ):
        offset = max(0, int(offset or 0))

        def operation(client):
            written = 0
            mode = "ab" if offset else "wb"
            with open(local_path, mode) as handle:
                def write(chunk):
                    nonlocal written
                    if checkpoint is not None:
                        checkpoint()
                    handle.write(chunk)
                    written += len(chunk)
                    if progress is not None:
                        progress(len(chunk))

                client.retrbinary(
                    f"RETR {remote_path}", write, rest=offset or None
                )
            return written

        return self._transfer(
            f"Could not download '{remote_path}'", operation
        )

    def upload_file(
        self, local_path, remote_path, progress=None, checkpoint=None, offset=0
    ):
        offset = max(0, int(offset or 0))

        def operation(client):
            with open(local_path, "rb") as handle:
                if offset:
                    handle.seek(offset)
                reader = _ProgressReader(handle, progress, checkpoint)
                client.storbinary(
                    f"STOR {remote_path}", reader, rest=offset or None
                )
                return reader.total

        return self._transfer(f"Could not upload '{remote_path}'", operation)

    def download_stream(
        self, remote_path, writable, progress=None, checkpoint=None, offset=0
    ):
        offset = max(0, int(offset or 0))

        def operation(client):
            written = 0

            def write(chunk):
                nonlocal written
                if checkpoint is not None:
                    checkpoint()
                writable.write(chunk)
                written += len(chunk)
                if progress is not None:
                    progress(len(chunk))

            client.retrbinary(
                f"RETR {remote_path}", write, rest=offset or None
            )
            return written

        return self._transfer(
            f"Could not download '{remote_path}'", operation
        )

    def upload_stream(
        self, readable, remote_path, progress=None, checkpoint=None, offset=0
    ):
        offset = max(0, int(offset or 0))

        def operation(client):
            reader = _ProgressReader(readable, progress, checkpoint)
            client.storbinary(
                f"STOR {remote_path}", reader, rest=offset or None
            )
            return reader.total

        return self._transfer(f"Could not upload '{remote_path}'", operation)

    def copy_file(
        self, source_path, destination_path, progress=None, checkpoint=None,
        offset=0,
    ):
        offset = max(0, int(offset or 0))

        def operation(client):
            secondary = self._open_client()
            pipe = StreamPipe()
            errors = []
            completed = False

            def pump():
                try:
                    def write(chunk):
                        if checkpoint is not None:
                            checkpoint()
                        pipe.write(chunk)

                    secondary.retrbinary(
                        f"RETR {source_path}", write, rest=offset or None
                    )
                except RemoteTransferCancelled as error:
                    errors.append(error)
                    pipe.fail(error)
                except RemoteAuthenticationError as error:
                    errors.append(error)
                    pipe.fail(error)
                except RemoteFileSystemError as error:
                    errors.append(error)
                    pipe.fail(error)
                except Exception as error:
                    wrapped = RemoteFileSystemError(
                        f"Could not read '{source_path}' for copying: {error}"
                    )
                    errors.append(wrapped)
                    pipe.fail(wrapped)
                else:
                    pipe.finish()
                finally:
                    self._safe_close(secondary)

            worker = threading.Thread(
                target=pump,
                name="quickfile-ftp-copy",
                daemon=True,
            )
            worker.start()
            try:
                reader = _ProgressReader(pipe, progress, checkpoint)
                try:
                    client.storbinary(
                        f"STOR {destination_path}",
                        reader,
                        rest=offset or None,
                    )
                except Exception:
                    # The shared control connection may still be waiting for
                    # the final reply of an interrupted STOR.
                    self._reset_client()
                    raise
                copied = reader.total
                completed = True
            finally:
                if not completed:
                    pipe.abort()
                    self._safe_close(secondary)
                worker.join(timeout=5)
                self._safe_close(secondary)
            if errors:
                raise errors[0]
            return copied

        return self._transfer(
            f"Could not copy '{source_path}' to '{destination_path}'",
            operation,
        )

    def set_modified_time(self, path, timestamp):
        try:
            epoch = float(timestamp)
        except (TypeError, ValueError):
            return
        if epoch <= 0:
            return
        try:
            stamp = time.strftime("%Y%m%d%H%M%S", time.gmtime(epoch))
        except (OSError, OverflowError, ValueError):
            return

        with self._lock:
            client = None
            try:
                client = self._ensure_connected()
                client.sendcmd(f"MFMT {stamp} {path}")
            except ftplib.error_perm as error:
                # Many servers do not implement MFMT; a timestamp is optional.
                logging.debug(
                    "FTP server refused MFMT for %s: %s", path, error
                )
            except RemoteFileSystemError:
                raise
            except Exception as error:
                logging.debug(
                    "Could not set the modification time of %s: %s", path, error
                )
                if client is not None:
                    self._reset_client()

    def set_permissions(self, path, mode):
        if not path:
            raise RemoteFileSystemError(
                "Could not change permissions without a path."
            )
        if "\r" in path or "\n" in path:
            raise RemoteFileSystemError(
                "Could not change permissions for a path with a line break."
            )
        mode = _validated_mode(mode)
        octal = format(mode, "04o")

        def operation(client):
            try:
                client.sendcmd(f"SITE CHMOD {octal} {path}")
            except ftplib.error_perm as error:
                if str(error)[:3] in ("500", "502", "504"):
                    raise RemoteFileSystemError(
                        "The FTP server does not support changing permissions (SITE CHMOD)."
                    ) from error
                raise

        self._transfer(
            f"Could not change permissions of '{path}'", operation
        )

    def set_ownership(self, path, owner="", group=""):
        if not path:
            raise RemoteFileSystemError(
                "Could not change ownership without a path."
            )
        if "\r" in path or "\n" in path:
            raise RemoteFileSystemError(
                "Could not change ownership for a path with a line break."
            )
        owner = _validated_identity(owner, "owner")
        group = _validated_identity(group, "group")
        if not owner and not group:
            raise RemoteFileSystemError(
                "Could not change ownership without an owner or group."
            )

        def operation(client):
            if owner:
                try:
                    client.sendcmd(f"SITE CHOWN {owner} {path}")
                except ftplib.error_perm as error:
                    if str(error)[:3] in ("500", "502", "504"):
                        raise RemoteFileSystemError(
                            "The FTP server does not support changing ownership (SITE CHOWN)."
                        ) from error
                    raise
            if group:
                try:
                    client.sendcmd(f"SITE CHGRP {group} {path}")
                except ftplib.error_perm as error:
                    if str(error)[:3] in ("500", "502", "504"):
                        raise RemoteFileSystemError(
                            "The FTP server does not support changing ownership (SITE CHGRP)."
                        ) from error
                    raise

        self._transfer(
            f"Could not change ownership of '{path}'", operation
        )

    def create_file(self, path):
        if not path:
            raise RemoteFileSystemError(
                "Could not create a file without a path."
            )
        if "\r" in path or "\n" in path:
            raise RemoteFileSystemError(
                "Could not create a file for a path with a line break."
            )

        def operation(client):
            client.storbinary(f"STOR {path}", io.BytesIO(b""))

        self._transfer(f"Could not create the file '{path}'", operation)

    def mkdir(self, path):
        self._transfer(
            f"Could not create the directory '{path}'",
            lambda client: client.mkd(path),
        )

    def remove(self, path, is_dir=False):
        def operation(client):
            if is_dir:
                client.rmd(path)
            else:
                client.delete(path)

        self._transfer(f"Could not remove '{path}'", operation)

    def rename(self, old_path, new_path):
        self._transfer(
            f"Could not rename '{old_path}' to '{new_path}'",
            lambda client: client.rename(old_path, new_path),
        )

    def create_symlink(self, link_path, target_path):
        if not link_path or not target_path:
            raise RemoteFileSystemError(
                "Could not create a symbolic link without a path and target."
            )
        for value in (link_path, target_path):
            if "\r" in value or "\n" in value:
                raise RemoteFileSystemError(
                    "Could not create a symbolic link with a line break in a path."
                )

        def operation(client):
            try:
                # ProFTPD mod_site_misc syntax: target first, then the link.
                client.sendcmd(f"SITE SYMLINK {target_path} {link_path}")
            except ftplib.error_perm as error:
                if str(error)[:3] in ("500", "502", "504"):
                    raise RemoteFileSystemError(
                        "The FTP server does not support symbolic links (SITE SYMLINK)."
                    ) from error
                raise

        self._transfer(
            f"Could not create the symbolic link '{link_path}'", operation
        )
