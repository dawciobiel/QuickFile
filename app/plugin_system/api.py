# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

import threading
from abc import ABC, abstractmethod
from typing import Any, Dict, Optional, Callable


class Capability:
    """Closed vocabulary of plugin capabilities.

    ``type`` decides which slot a plugin occupies in ``PluginManager.plugins``;
    a capability says what the plugin can do inside that slot. Archive plugins
    are the first user: ``type: archive`` alone cannot tell a creator from an
    extractor, so ``archive.create`` and ``archive.extract`` are declared in
    ``metadata.json`` and used to filter the UI and route tasks.

    Values are plain strings so they survive JSON and the plugin process
    boundary unchanged. Keep the vocabulary closed: add constants here instead
    of inventing strings in metadata.
    """

    #: Plugin can build an archive from files. Handles ``create_archive``.
    ARCHIVE_CREATE = "archive.create"
    #: Plugin can unpack an archive. Handles ``extract_archive``.
    ARCHIVE_EXTRACT = "archive.extract"
    #: Remote provider can move entries to a recoverable trash.
    REMOTE_TRASH = "remote.trash"
    #: Remote provider can search server-side through ``search()``.
    REMOTE_SEARCH = "remote.search"
    #: Remote provider can return checksums from metadata in ``checksums()``.
    REMOTE_CHECKSUM = "remote.checksum"
    #: Remote provider can describe the account quota in ``account_info()``.
    REMOTE_ACCOUNT_INFO = "remote.account_info"
    #: Remote provider can revoke its stored OAuth authorization.
    REMOTE_REVOKE = "remote.revoke"
    #: Remote provider can persist and resume a resumable upload session.
    REMOTE_RESUMABLE_UPLOAD = "remote.resumable_upload"
    #: Remote provider can list, download and restore file revisions.
    REMOTE_VERSIONS = "remote.versions"
    #: Remote provider can report changes for automatic panel refresh.
    REMOTE_CHANGES = "remote.changes"
    #: Remote provider can create, rename and delete Shared Drives.
    REMOTE_SHARED_DRIVES = "remote.shared_drives"

    ALL = frozenset(
        {
            ARCHIVE_CREATE,
            ARCHIVE_EXTRACT,
            REMOTE_TRASH,
            REMOTE_SEARCH,
            REMOTE_CHECKSUM,
            REMOTE_ACCOUNT_INFO,
            REMOTE_REVOKE,
            REMOTE_RESUMABLE_UPLOAD,
            REMOTE_VERSIONS,
            REMOTE_CHANGES,
            REMOTE_SHARED_DRIVES,
        }
    )


def supports_capability(provider, capability: str) -> bool:
    """Returns whether a remote provider declares ``capability``.

    Providers normally expose ``RemoteFileSystem.capabilities()``. The helper
    accepts legacy providers and test doubles that only implement
    ``supports_trash()`` and ignores mock attributes that are not real
    capability collections.
    """
    checker = getattr(provider, "supports", None)
    if callable(checker):
        try:
            result = checker(capability)
        except Exception:  # noqa: BLE001 - treat a broken provider as legacy
            result = None
        if isinstance(result, bool):
            return result
    capabilities = getattr(provider, "capabilities", None)
    if callable(capabilities):
        try:
            declared = capabilities()
        except Exception:  # noqa: BLE001 - treat a broken provider as legacy
            declared = None
        if isinstance(declared, (set, frozenset, list, tuple)):
            return capability in declared
    if capability == Capability.REMOTE_TRASH:
        supports_trash = getattr(provider, "supports_trash", None)
        if callable(supports_trash):
            try:
                return supports_trash() is True
            except Exception:  # noqa: BLE001 - unsupported capability
                return False
    return False


class TaskCancelled(Exception):
    """Raised by ``TaskContext.check_cancelled()`` when the user cancels.

    The runtime turns it into a ``CANCELLED`` message, not an ``ERROR``; a task
    that raises it is doing exactly what the host asked for.
    """


class TaskContext:
    """
    What a task may do with the task it is running.

    The runtime supplies the implementation; plugins only read it. Legacy tasks
    receive the same object through ``AbstractTask._initialize``, so every
    method here works for both styles.
    """

    #: Identifier assigned by the host; stable for the lifetime of the task.
    task_id: str

    def is_cancelled(self) -> bool:
        """Checks if the task has been cancelled."""
        raise NotImplementedError

    def is_paused(self) -> bool:
        """Checks if the task is currently paused."""
        raise NotImplementedError

    def wait_if_paused(self):
        """Blocks execution if the task is paused until it is resumed."""
        raise NotImplementedError

    def check_cancelled(self):
        """Raises ``TaskCancelled`` if the task has been cancelled.

        Preferred over ``is_cancelled()`` in the explicit API: it cannot be
        forgotten as a bare ``if`` without a ``raise``.
        """
        if self.is_cancelled():
            raise TaskCancelled("Task was cancelled")

    def progress(self, percentage: int):
        """Reports progress (0-100) to the main application."""
        raise NotImplementedError

    def event(self, name: str, payload: Optional[Dict[str, Any]] = None):
        """Sends a domain event to the main application."""
        raise NotImplementedError

    def request_input(
        self, name: str, payload: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Asks the main application for input and waits for the answer."""
        raise NotImplementedError

    def log(self, level: str, message: str):
        """Logs in the plugin process; warnings and errors reach the host too."""
        raise NotImplementedError


class AbstractTask(ABC):
    """
    Base class for all long-running tasks executed by plugins.
    This class runs in a separate Worker Thread within the plugin process.
    """
    def __init__(self):
        self._context: Optional[TaskContext] = None
        self._progress_callback: Optional[Callable[[int], None]] = None
        self._event_callback: Optional[Callable[[str, Dict[str, Any]], None]] = None
        self._input_request_callback: Optional[Callable[[str, Dict[str, Any]], Dict[str, Any]]] = None

    def _initialize(self, context: TaskContext, 
                    progress_callback: Callable[[int], None],
                    event_callback: Callable[[str, Dict[str, Any]], None],
                    input_request_callback: Callable[[str, Dict[str, Any]], Dict[str, Any]]):
        """Internal initialization method called by the worker."""
        self._context = context
        self._progress_callback = progress_callback
        self._event_callback = event_callback
        self._input_request_callback = input_request_callback

    @abstractmethod
    def run(self):
        """
        The main logic of the task.
        This method must be implemented by the plugin developer.
        It should periodically check self._context.is_cancelled().
        """
        pass

    def emit_progress(self, percentage: int):
        """Reports progress (0-100) to the main application."""
        if self._progress_callback:
            self._progress_callback(percentage)

    def emit_event(self, event_name: str, payload: Dict[str, Any] = None):
        """
        Sends a custom data event to the main application.
        Example: emit_event("item_found", {"path": "/tmp/file.txt"})
        """
        if self._event_callback:
            self._event_callback(event_name, payload or {})

    def request_user_input(self, event_name: str, payload: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        Sends a request for user input and WAITS for the response.
        Example: response = request_user_input("password_required", {"archive": "secret.zip"})
        """
        if self._input_request_callback:
            return self._input_request_callback(event_name, payload or {})
        return {}

    @property
    def context(self) -> TaskContext:
        """Access to the task context (cancellation/pause status)."""
        return self._context


class RemoteFileSystemError(Exception):
    """Base error raised by a remote file system provider."""


class RemoteAuthenticationError(RemoteFileSystemError):
    """The server rejected the credentials or the host key."""


class RemoteTransferCancelled(RemoteFileSystemError):
    """The user cancelled a transfer between a panel and a remote server."""


class RemoteOperationCancelled(RemoteFileSystemError):
    """The user cancelled a remote mutation requested by a panel."""


class RemoteEntry:
    """One directory entry returned by a remote file system.

    Fields are plain JSON-friendly values so a future sandboxed provider can
    send them across the process boundary unchanged. ``modified`` is already
    formatted for display (``YYYY-MM-DD HH:MM:SS``) or empty when unknown.
    ``modified_epoch`` is the same modification time as an epoch timestamp
    (``0`` when unknown), so timestamps can be preserved without re-parsing
    the display string. ``is_symlink`` tells the host not to follow symbolic
    links recursively during transfers and deletion; ``link_target`` is the
    raw target reported by the server (empty when the protocol does not
    expose it). ``is_broken_symlink`` marks a link whose target could not be
    resolved (or points outside the provider root). ``owner`` and ``group``
    are display names or numeric IDs reported by the server (empty when
    unknown), and ``mode`` is the numeric permission bits (``0`` when
    unknown).
    """

    __slots__ = (
        "name",
        "path",
        "is_dir",
        "size",
        "modified",
        "modified_epoch",
        "permissions",
        "is_symlink",
        "link_target",
        "is_broken_symlink",
        "owner",
        "group",
        "mode",
    )

    def __init__(
        self,
        name: str,
        path: str,
        is_dir: bool,
        size: int = 0,
        modified: str = "",
        permissions: str = "",
        modified_epoch: float = 0.0,
        is_symlink: bool = False,
        link_target: str = "",
        is_broken_symlink: bool = False,
        owner: str = "",
        group: str = "",
        mode: int = 0,
    ):
        self.name = name
        self.path = path
        self.is_dir = bool(is_dir)
        self.size = int(size or 0)
        self.modified = modified or ""
        self.permissions = permissions or ""
        try:
            self.modified_epoch = max(0.0, float(modified_epoch or 0.0))
        except (TypeError, ValueError):
            self.modified_epoch = 0.0
        self.is_symlink = bool(is_symlink)
        self.link_target = str(link_target or "")
        self.is_broken_symlink = bool(is_broken_symlink)
        self.owner = str(owner or "")
        self.group = str(group or "")
        try:
            self.mode = max(0, int(mode or 0)) & 0o7777
        except (TypeError, ValueError):
            self.mode = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "path": self.path,
            "is_dir": self.is_dir,
            "size": self.size,
            "modified": self.modified,
            "modified_epoch": self.modified_epoch,
            "permissions": self.permissions,
            "is_symlink": self.is_symlink,
            "link_target": self.link_target,
            "is_broken_symlink": self.is_broken_symlink,
            "owner": self.owner,
            "group": self.group,
            "mode": self.mode,
        }

    def __repr__(self) -> str:
        return (
            f"RemoteEntry(name={self.name!r}, path={self.path!r}, "
            f"is_dir={self.is_dir!r}, size={self.size!r}, "
            f"is_symlink={self.is_symlink!r}, "
            f"is_broken_symlink={self.is_broken_symlink!r})"
        )


class RemotePermission:
    """One sharing permission returned by a remote file system.

    Fields mirror the Google Drive permission resource in a protocol-neutral
    snake_case shape so providers and the sharing dialog do not depend on the
    wire format. ``type`` is one of ``"user"``, ``"group"``, ``"domain"`` or
    ``"anyone"``; ``role`` is one of ``"reader"``, ``"commenter"``,
    ``"writer"``, ``"owner"``, ``"organizer"`` or ``"fileorganizer"`` (the
    last two apply to Shared Drives). ``email_address`` applies to users and
    groups, ``domain`` to domain permissions, and ``allow_file_discovery``
    tells whether a domain or link permission is discoverable in search.
    ``expiration_time`` holds an RFC 3339 timestamp (empty when the permission
    does not expire); ``inherited`` and ``inherited_from`` describe
    permissions inherited from a Shared Drive or parent item.
    """

    __slots__ = (
        "id",
        "type",
        "role",
        "email_address",
        "display_name",
        "domain",
        "deleted",
        "pending_owner",
        "allow_file_discovery",
        "expiration_time",
        "inherited",
        "inherited_from",
    )

    def __init__(
        self,
        id: str = "",
        permission_type: str = "",
        role: str = "",
        email_address: str = "",
        display_name: str = "",
        domain: str = "",
        deleted: bool = False,
        pending_owner: bool = False,
        allow_file_discovery: bool = False,
        expiration_time: str = "",
        inherited: bool = False,
        inherited_from: str = "",
    ):
        self.id = str(id or "")
        self.type = str(permission_type or "")
        self.role = str(role or "")
        self.email_address = str(email_address or "")
        self.display_name = str(display_name or "")
        self.domain = str(domain or "")
        self.deleted = bool(deleted)
        self.pending_owner = bool(pending_owner)
        self.allow_file_discovery = bool(allow_file_discovery)
        self.expiration_time = str(expiration_time or "")
        self.inherited = bool(inherited)
        self.inherited_from = str(inherited_from or "")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "role": self.role,
            "email_address": self.email_address,
            "display_name": self.display_name,
            "domain": self.domain,
            "deleted": self.deleted,
            "pending_owner": self.pending_owner,
            "allow_file_discovery": self.allow_file_discovery,
            "expiration_time": self.expiration_time,
            "inherited": self.inherited,
            "inherited_from": self.inherited_from,
        }

    def __repr__(self) -> str:
        return (
            f"RemotePermission(id={self.id!r}, type={self.type!r}, "
            f"role={self.role!r}, email_address={self.email_address!r}, "
            f"domain={self.domain!r})"
        )


class RemoteTrashEntry:
    """One entry returned by a remote file system trash listing.

    The fields mirror :class:`RemoteEntry` where it makes sense so the host
    can display a provider-neutral trash table. ``id`` is the provider-native
    identifier accepted by ``restore_from_trash()`` and
    ``delete_from_trash()``; ``name`` is already formatted for display.
    """

    __slots__ = (
        "id",
        "name",
        "is_dir",
        "size",
        "modified",
        "modified_epoch",
    )

    def __init__(
        self,
        id: str = "",
        name: str = "",
        is_dir: bool = False,
        size: int = 0,
        modified: str = "",
        modified_epoch: float = 0.0,
    ):
        self.id = str(id or "")
        self.name = str(name or "")
        self.is_dir = bool(is_dir)
        self.size = int(size or 0)
        self.modified = modified or ""
        try:
            self.modified_epoch = max(0.0, float(modified_epoch or 0.0))
        except (TypeError, ValueError):
            self.modified_epoch = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "is_dir": self.is_dir,
            "size": self.size,
            "modified": self.modified,
            "modified_epoch": self.modified_epoch,
        }

    def __repr__(self) -> str:
        return (
            f"RemoteTrashEntry(id={self.id!r}, name={self.name!r}, "
            f"is_dir={self.is_dir!r}, size={self.size!r})"
        )


class RemoteAccountInfo:
    """Account identity and storage quota reported by a remote provider.

    Fields are plain JSON-friendly values so a future sandboxed provider can
    send them across the process boundary unchanged. ``storage_limit`` is
    ``None`` when the provider does not report a limit (for example an
    unlimited Google Drive account); sizes are bytes.
    """

    __slots__ = (
        "display_name",
        "email",
        "permission_id",
        "storage_limit",
        "storage_usage",
        "storage_usage_in_drive",
        "storage_usage_in_drive_trash",
    )

    def __init__(
        self,
        display_name: str = "",
        email: str = "",
        permission_id: str = "",
        storage_limit: Optional[int] = None,
        storage_usage: int = 0,
        storage_usage_in_drive: int = 0,
        storage_usage_in_drive_trash: int = 0,
    ):
        self.display_name = str(display_name or "")
        self.email = str(email or "")
        self.permission_id = str(permission_id or "")
        self.storage_limit = (
            None if storage_limit is None else max(0, int(storage_limit))
        )
        self.storage_usage = max(0, int(storage_usage or 0))
        self.storage_usage_in_drive = max(
            0, int(storage_usage_in_drive or 0)
        )
        self.storage_usage_in_drive_trash = max(
            0, int(storage_usage_in_drive_trash or 0)
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "display_name": self.display_name,
            "email": self.email,
            "permission_id": self.permission_id,
            "storage_limit": self.storage_limit,
            "storage_usage": self.storage_usage,
            "storage_usage_in_drive": self.storage_usage_in_drive,
            "storage_usage_in_drive_trash": self.storage_usage_in_drive_trash,
        }

    def __repr__(self) -> str:
        return (
            f"RemoteAccountInfo(display_name={self.display_name!r}, "
            f"email={self.email!r}, storage_limit={self.storage_limit!r}, "
            f"storage_usage={self.storage_usage!r})"
        )


class RemoteUploadSession:
    """State of one provider-side resumable upload session.

    Providers declaring :attr:`Capability.REMOTE_RESUMABLE_UPLOAD` accept an
    optional ``session`` object in :meth:`RemoteFileSystem.upload_file` and
    :meth:`RemoteFileSystem.upload_stream`. They fill ``uri`` when the server
    creates a resumable session and update ``offset`` after every chunk the
    server confirmed. ``metadata`` is a provider-specific JSON-friendly mapping
    (for example the total size used to query the session status); the host
    persists it alongside the URI and offset, never any credentials.
    """

    __slots__ = ("uri", "offset", "metadata")

    def __init__(self, uri: str = "", offset: int = 0, metadata=None):
        self.uri = str(uri or "")
        try:
            self.offset = max(0, int(offset or 0))
        except (TypeError, ValueError):
            self.offset = 0
        self.metadata = dict(metadata) if isinstance(metadata, dict) else {}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "uri": self.uri,
            "offset": self.offset,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, payload) -> "RemoteUploadSession":
        if not isinstance(payload, dict):
            return cls()
        return cls(
            uri=str(payload.get("uri") or ""),
            offset=payload.get("offset", 0),
            metadata=payload.get("metadata"),
        )

    def __repr__(self) -> str:
        return (
            f"RemoteUploadSession(uri={self.uri!r}, "
            f"offset={self.offset!r})"
        )


class RemoteRevision:
    """One historical revision returned by a remote file system.

    ``id`` is the provider-native identifier accepted by
    ``download_revision()`` and ``restore_revision()``. ``modified`` is already
    formatted for display and ``modified_epoch`` is the same instant as an
    epoch timestamp (``0`` when unknown). ``author`` is the display name or
    e-mail address of the last editor, and ``size`` is the revision content
    size in bytes (``0`` when the provider does not report one).
    """

    __slots__ = (
        "id",
        "modified",
        "modified_epoch",
        "size",
        "author",
        "mime_type",
        "keep_forever",
    )

    def __init__(
        self,
        id: str = "",
        modified: str = "",
        modified_epoch: float = 0.0,
        size: int = 0,
        author: str = "",
        mime_type: str = "",
        keep_forever: bool = False,
    ):
        self.id = str(id or "")
        self.modified = modified or ""
        try:
            self.modified_epoch = max(0.0, float(modified_epoch or 0.0))
        except (TypeError, ValueError):
            self.modified_epoch = 0.0
        self.size = max(0, int(size or 0))
        self.author = str(author or "")
        self.mime_type = str(mime_type or "")
        self.keep_forever = bool(keep_forever)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "modified": self.modified,
            "modified_epoch": self.modified_epoch,
            "size": self.size,
            "author": self.author,
            "mime_type": self.mime_type,
            "keep_forever": self.keep_forever,
        }

    def __repr__(self) -> str:
        return (
            f"RemoteRevision(id={self.id!r}, "
            f"modified={self.modified!r}, size={self.size!r})"
        )


class RemoteFileSystem(ABC):
    """A connection to one remote server.

    The host creates one instance per open profile and shares it between
    panels. ``listdir`` and the transfer/mutation methods serialise with the
    same lock, so a background listing from one panel cannot interleave
    commands with another call on the same connection. Implementations only
    override :meth:`_listdir`; everything else is the contract the host relies
    on.
    """

    def __init__(self, profile: Dict[str, Any], password: str = ""):
        self.profile = dict(profile)
        # Kept in memory only. Never expose it through ``profile`` or __repr__.
        self._password = password or ""
        self._lock = threading.RLock()
        self._host_key_prompt: Optional[
            Callable[[Dict[str, Any]], bool]
        ] = None
        self._certificate_prompt: Optional[
            Callable[[Dict[str, Any]], bool]
        ] = None

    def set_host_key_prompt(
        self, prompt: Optional[Callable[[Dict[str, Any]], bool]]
    ) -> None:
        """Installs the host callback used to confirm unknown SSH host keys.

        Providers with host-key verification call ``prompt`` before trusting
        a key that is not present in the system or QuickFile known-hosts
        files. The callback receives a plain dictionary with ``host`` (the
        OpenSSH known-hosts name, ``host`` or ``[host]:port``), ``hostname``,
        ``port``, ``key_type``, ``key_data`` (base64 key blob) and
        ``fingerprint`` (``SHA256:...``). Returning ``True`` trusts the key for
        this connection and records it after a successful login; ``False``
        rejects the connection before any credentials are sent. Protocols
        without host keys ignore the callback.
        """
        self._host_key_prompt = prompt

    def set_certificate_prompt(
        self, prompt: Optional[Callable[[Dict[str, Any]], bool]]
    ) -> None:
        """Installs the callback used to confirm untrusted FTPS certificates.

        Providers with TLS verification call ``prompt`` when the system trust
        store cannot validate the server certificate. The callback receives a
        plain dictionary with ``host`` (``host`` or ``host:port``),
        ``hostname``, ``port``, ``subject``, ``issuer`` and ``fingerprint``
        (``SHA256:...``). Returning ``True`` trusts the certificate for this
        connection and records its fingerprint after a successful login;
        ``False`` rejects the connection before any credentials are sent.
        Protocols without TLS certificates ignore the callback.
        """
        self._certificate_prompt = prompt

    def listdir(self, path: str) -> list[RemoteEntry]:
        with self._lock:
            return list(self._listdir(path))

    def download_file(
        self,
        remote_path: str,
        local_path: str,
        progress: Optional[Callable[[int], None]] = None,
        checkpoint: Optional[Callable[[], None]] = None,
        offset: int = 0,
    ) -> int:
        """Downloads one file, reporting each written chunk.

        ``checkpoint`` is called before every chunk so the host can pause or
        cancel the transfer. When ``offset`` is greater than zero, the
        existing ``local_path`` is appended to starting at that byte offset,
        which resumes an interrupted download. The default implementation
        reports that transfers are not supported, which keeps older providers
        loadable.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support downloads."
        )

    def upload_file(
        self,
        local_path: str,
        remote_path: str,
        progress: Optional[Callable[[int], None]] = None,
        checkpoint: Optional[Callable[[], None]] = None,
        offset: int = 0,
        session: Optional[RemoteUploadSession] = None,
    ) -> int:
        """Uploads one file, reporting each sent chunk.

        When ``offset`` is greater than zero, the existing ``remote_path`` is
        written to starting at that byte offset instead of being truncated,
        which resumes an interrupted upload. Providers declaring
        :attr:`Capability.REMOTE_RESUMABLE_UPLOAD` also accept ``session``:
        they reuse ``session.uri`` when it is set, update the URI when a new
        resumable session is created and keep ``session.offset`` in sync with
        every chunk the server confirmed so the host can persist it.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support uploads."
        )

    def download_stream(
        self,
        remote_path: str,
        writable,
        progress: Optional[Callable[[int], None]] = None,
        checkpoint: Optional[Callable[[], None]] = None,
        offset: int = 0,
    ) -> int:
        """Streams one remote file into a writable object.

        ``writable`` is a file-like object with ``write(bytes)``. The provider
        reports each chunk to ``progress`` and calls ``checkpoint`` before
        handling the next chunk so the host can pause or cancel. ``offset``
        starts reading at that byte offset so a remote-to-remote copy can
        resume an interrupted destination partial file.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support streamed downloads."
        )

    def upload_stream(
        self,
        readable,
        remote_path: str,
        progress: Optional[Callable[[int], None]] = None,
        checkpoint: Optional[Callable[[], None]] = None,
        offset: int = 0,
        session: Optional[RemoteUploadSession] = None,
    ) -> int:
        """Uploads data from a readable object to one remote file.

        ``readable`` is a file-like object with ``read(size)`` returning
        ``b""`` at end of file. When ``offset`` is greater than zero, the
        existing ``remote_path`` is written to starting at that byte offset;
        ``readable`` itself must already start at the first byte to write.
        Providers declaring :attr:`Capability.REMOTE_RESUMABLE_UPLOAD` accept
        ``session`` with the same semantics as :meth:`upload_file`.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support streamed uploads."
        )

    def copy_file(
        self,
        source_path: str,
        destination_path: str,
        progress: Optional[Callable[[int], None]] = None,
        checkpoint: Optional[Callable[[], None]] = None,
        offset: int = 0,
    ) -> int:
        """Copies one file within this remote file system.

        Used when both panels use the same provider instance, where a single
        control connection cannot run a download and an upload at the same
        time. ``offset`` applies to both the source read and the destination
        write so an interrupted copy can resume from its partial file.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support remote copies."
        )

    def set_modified_time(self, path: str, timestamp: float) -> None:
        """Best-effort update of a remote entry's modification time.

        ``timestamp`` is an epoch value (seconds since 1970-01-01 UTC). The
        default does nothing, so providers that cannot set timestamps remain
        compatible and transfers still complete.
        """

    def mkdir(self, path: str) -> None:
        """Creates a remote directory."""
        raise RemoteFileSystemError(
            "This remote file system does not support directories."
        )

    def remove(self, path: str, is_dir: bool = False) -> None:
        """Removes one remote file or empty directory."""
        raise RemoteFileSystemError(
            "This remote file system does not support deletion."
        )

    def capabilities(self) -> frozenset[str]:
        """Returns the remote capabilities this provider declares.

        Providers advertise optional server-side behaviour with constants from
        :class:`Capability` instead of adding one ``supports_*`` method per
        feature. A legacy provider that only overrides :meth:`supports_trash`
        still reports :attr:`Capability.REMOTE_TRASH` here, so older plugins
        keep working without changes.
        """
        capabilities = set()
        if type(self).supports_trash is not RemoteFileSystem.supports_trash:
            try:
                if self.supports_trash() is True:
                    capabilities.add(Capability.REMOTE_TRASH)
            except Exception:  # noqa: BLE001 - legacy check must not crash
                pass
        return frozenset(capabilities)

    def supports(self, capability: str) -> bool:
        """Returns whether this provider declares one capability."""
        return capability in self.capabilities()

    def search(self, path: str, options: Optional[Dict[str, Any]] = None,
               checkpoint: Optional[Callable[[], None]] = None
               ) -> list[RemoteEntry]:
        """Searches below ``path`` using provider-side indexes when possible.

        ``options`` carries the normalized search filters: ``file_name`` (an
        fnmatch pattern), ``case_sensitive``, ``extensions``,
        ``extension_case_sensitive``, ``include_hidden`` and ``exclude_paths``
        (normalized absolute remote paths). Providers declaring
        :attr:`Capability.REMOTE_SEARCH` return matching file entries; the
        host still rechecks every filter. Providers without the capability
        keep the default error and the host falls back to scanning the tree
        with :meth:`listdir`.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support search."
        )

    def changes_token(self) -> str:
        """Returns an opaque token marking the provider's current changes.

        Providers declaring :attr:`Capability.REMOTE_CHANGES` return a token
        accepted by :meth:`list_changes`. The host stores the token when a
        connection opens so polling reports only changes after that point.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support change tracking."
        )

    def list_changes(
        self,
        token: str,
        checkpoint: Optional[Callable[[], None]] = None,
    ) -> tuple[str, list[str]]:
        """Polls changes after ``token`` and returns ``(next_token, paths)``.

        ``paths`` are normalized absolute remote paths affected by the
        changes, or ``["/"]`` when the exact path is unknown. A non-empty list
        tells the host to refresh panels for the connection. ``checkpoint`` is
        called before each page or change so a long poll can be cancelled.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support change tracking."
        )

    def checksums(self, path: str,
                  algorithms: Optional[list[str]] = None
                  ) -> Dict[str, str]:
        """Returns checksum hex digests available in provider metadata.

        ``algorithms`` is the list requested by the host (``crc32``, ``md5``,
        ``sha1`` and ``sha256``); ``None`` asks for every algorithm the
        provider can expose. Providers declaring
        :attr:`Capability.REMOTE_CHECKSUM` return a mapping that may contain
        only the available algorithms, for example when a native document has
        no provider checksum. The host streams the file for missing
        algorithms.
        """
        raise RemoteFileSystemError(
            "This remote file system does not provide checksum metadata."
        )

    def supports_trash(self) -> bool:
        """Returns whether the provider exposes a recoverable trash.

        Deprecated: new code checks :attr:`Capability.REMOTE_TRASH` through
        :meth:`capabilities` or :func:`supports_capability`. Providers with a
        trash implement :meth:`trash`, :meth:`list_trash`,
        :meth:`restore_from_trash`, :meth:`delete_from_trash` and
        :meth:`empty_trash`; older providers keep the default ``False`` and
        continue to use permanent :meth:`remove`.
        """
        if type(self).capabilities is not RemoteFileSystem.capabilities:
            try:
                return Capability.REMOTE_TRASH in self.capabilities()
            except Exception:  # noqa: BLE001 - keep older callers safe
                return False
        return False

    def trash(self, path: str, is_dir: bool = False) -> None:
        """Moves one remote file or folder into the provider trash."""
        raise RemoteFileSystemError(
            "This remote file system does not support a trash."
        )

    def list_trash(self) -> list[RemoteTrashEntry]:
        """Lists entries currently held in the provider trash."""
        raise RemoteFileSystemError(
            "This remote file system does not support a trash."
        )

    def restore_from_trash(self, entry_id: str) -> None:
        """Restores one trash entry selected by its provider identifier."""
        raise RemoteFileSystemError(
            "This remote file system does not support a trash."
        )

    def delete_from_trash(self, entry_id: str) -> None:
        """Permanently deletes one trash entry selected by its identifier."""
        raise RemoteFileSystemError(
            "This remote file system does not support a trash."
        )

    def empty_trash(self) -> None:
        """Permanently deletes every entry in the provider trash."""
        raise RemoteFileSystemError(
            "This remote file system does not support a trash."
        )

    def rename(self, old_path: str, new_path: str) -> None:
        """Renames or moves one remote entry."""
        raise RemoteFileSystemError(
            "This remote file system does not support renaming."
        )

    def create_file(self, path: str) -> None:
        """Creates an empty file at ``path``.

        The caller is responsible for rejecting the remote root and existing
        entries before calling the provider. Providers that cannot create a
        file raise :class:`RemoteFileSystemError`.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support creating files."
        )

    def create_symlink(self, link_path: str, target_path: str) -> None:
        """Creates a symbolic link at ``link_path`` pointing to ``target_path``.

        ``target_path`` is stored verbatim in the link, so it may be relative
        to the link's directory or an absolute path on the server. Providers
        that do not support symbolic links raise
        :class:`RemoteFileSystemError`.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support symbolic links."
        )

    def set_permissions(self, path: str, mode: int) -> None:
        """Changes the numeric permission bits of one remote entry.

        ``mode`` contains Unix permission bits (up to ``0o7777``); the
        provider must not consult the local passwd/group databases. Providers
        that cannot change permissions raise :class:`RemoteFileSystemError`.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support permissions."
        )

    def set_ownership(
        self, path: str, owner: str = "", group: str = ""
    ) -> None:
        """Changes the owner and/or group of one remote entry.

        Non-empty ``owner``/``group`` values are passed to the server; an
        empty value leaves that side unchanged. SFTP expects numeric UIDs and
        GIDs, while FTP/FTPS servers may accept names or IDs in their
        ``SITE CHOWN``/``SITE CHGRP`` commands. The provider must never
        resolve names through the local passwd/group databases. Providers
        that cannot change ownership raise :class:`RemoteFileSystemError`.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support changing ownership."
        )

    def list_permissions(self, path: str) -> list[RemotePermission]:
        """Lists sharing permissions on one remote entry.

        Providers that can expose their sharing model return a list of
        :class:`RemotePermission` objects. Providers without sharing support
        raise :class:`RemoteFileSystemError`.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support sharing."
        )

    def create_permission(
        self,
        path: str,
        permission_type: str,
        role: str,
        email_address: str = "",
        domain: str = "",
        allow_file_discovery: bool = False,
        send_notification_email: bool = True,
        expiration_time: str = "",
    ) -> RemotePermission:
        """Grants a new sharing permission on one remote entry.

        ``permission_type`` is ``"user"``, ``"group"``, ``"domain"`` or
        ``"anyone"`` (link sharing). Users and groups need ``email_address``;
        domains need ``domain``. ``allow_file_discovery`` applies to domain
        and anyone permissions. ``expiration_time`` is an optional RFC 3339
        timestamp for user and group permissions. The provider returns the
        permission created by the server.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support sharing."
        )

    def update_permission(
        self,
        path: str,
        permission_id: str,
        role: str,
        expiration_time: Optional[str] = None,
        remove_expiration: bool = False,
    ) -> RemotePermission:
        """Changes the role and/or expiration of an existing permission."""
        raise RemoteFileSystemError(
            "This remote file system does not support sharing."
        )

    def delete_permission(self, path: str, permission_id: str) -> None:
        """Revokes an existing sharing permission."""
        raise RemoteFileSystemError(
            "This remote file system does not support sharing."
        )

    def transfer_ownership(
        self,
        path: str,
        email_address: str,
        move_to_new_owners_root: bool = False,
        send_notification_email: bool = True,
    ) -> RemotePermission:
        """Transfers ownership of one remote entry to a user.

        Providers that can transfer ownership return the updated owner
        permission. Providers without support keep the default error.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support transferring ownership."
        )

    def list_shared_drives(self) -> list[dict]:
        """Lists Shared Drives available to the account.

        Each entry is a mapping with ``id`` and ``name``. Providers declaring
        :attr:`Capability.REMOTE_SHARED_DRIVES` implement this method together
        with the member and lifecycle operations below.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support Shared Drives."
        )

    def create_shared_drive(self, name: str) -> dict:
        """Creates a Shared Drive and returns its ``id`` and ``name``."""
        raise RemoteFileSystemError(
            "This remote file system does not support Shared Drives."
        )

    def rename_shared_drive(self, drive_id: str, name: str) -> dict:
        """Renames a Shared Drive and returns its ``id`` and ``name``."""
        raise RemoteFileSystemError(
            "This remote file system does not support Shared Drives."
        )

    def delete_shared_drive(self, drive_id: str) -> None:
        """Permanently deletes a Shared Drive."""
        raise RemoteFileSystemError(
            "This remote file system does not support Shared Drives."
        )

    def list_shared_drive_permissions(
        self, drive_id: str
    ) -> list[RemotePermission]:
        """Lists the members and permissions of one Shared Drive."""
        raise RemoteFileSystemError(
            "This remote file system does not support Shared Drive permissions."
        )

    def create_shared_drive_permission(
        self,
        drive_id: str,
        permission_type: str,
        role: str,
        email_address: str = "",
        domain: str = "",
        allow_file_discovery: bool = False,
        send_notification_email: bool = True,
        expiration_time: str = "",
    ) -> RemotePermission:
        """Grants membership in one Shared Drive."""
        raise RemoteFileSystemError(
            "This remote file system does not support Shared Drive permissions."
        )

    def update_shared_drive_permission(
        self,
        drive_id: str,
        permission_id: str,
        role: str,
        expiration_time: Optional[str] = None,
        remove_expiration: bool = False,
    ) -> RemotePermission:
        """Changes the role or expiration of one Shared Drive member."""
        raise RemoteFileSystemError(
            "This remote file system does not support Shared Drive permissions."
        )

    def delete_shared_drive_permission(
        self, drive_id: str, permission_id: str
    ) -> None:
        """Removes one member or permission from a Shared Drive."""
        raise RemoteFileSystemError(
            "This remote file system does not support Shared Drive permissions."
        )

    def get_share_link(self, path: str) -> str:
        """Returns the provider's browser sharing link for one entry.

        The link is intended to be copied and shared by the user. Providers
        without sharing links raise :class:`RemoteFileSystemError`.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support sharing links."
        )

    def account_info(self) -> RemoteAccountInfo:
        """Returns the account identity and storage quota.

        Providers declaring :attr:`Capability.REMOTE_ACCOUNT_INFO` report the
        signed-in e-mail address and account usage. Providers without the
        capability keep the default error.
        """
        raise RemoteFileSystemError(
            "This remote file system does not provide account information."
        )

    def revoke_authorization(self) -> None:
        """Revokes the provider's stored OAuth authorization.

        Providers declaring :attr:`Capability.REMOTE_REVOKE` revoke the token
        server-side so a copy of the credential stored in the encrypted vault
        can no longer be used. Providers without the capability keep the
        default error.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support revoking authorization."
        )

    def list_revisions(self, path: str) -> list[RemoteRevision]:
        """Lists the stored revisions of one remote file, newest first.

        Providers declaring :attr:`Capability.REMOTE_VERSIONS` return one
        :class:`RemoteRevision` per historical version. Providers without the
        capability keep the default error.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support revision history."
        )

    def download_revision(
        self,
        path: str,
        revision_id: str,
        writable,
        progress: Optional[Callable[[int], None]] = None,
        checkpoint: Optional[Callable[[], None]] = None,
    ) -> int:
        """Streams one historical revision into a writable object.

        ``writable`` is a file-like object with ``write(bytes)``. The provider
        reports each chunk to ``progress`` and calls ``checkpoint`` before
        each chunk so the host can cancel or pause. The return value is the
        number of bytes written.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support downloading revisions."
        )

    def restore_revision(
        self,
        path: str,
        revision_id: str,
        progress: Optional[Callable[[int], None]] = None,
        checkpoint: Optional[Callable[[], None]] = None,
    ) -> None:
        """Restores an earlier revision as a new version of ``path``.

        Providers that cannot restore revisions keep the default error.
        """
        raise RemoteFileSystemError(
            "This remote file system does not support restoring revisions."
        )

    def home(self) -> str:
        """The directory a panel opens for this profile."""
        return self.profile.get("start_path") or "/"

    def close(self) -> None:
        """Releases the connection. Must not raise on an already closed link."""

    @abstractmethod
    def _listdir(self, path: str) -> list[RemoteEntry]:
        """Lists ``path`` without acquiring the lock."""


class PluginBase(ABC):
    """
    Base class for all QuickFile plugins.
    Defines metadata and factory methods for tasks.
    """
    
    @abstractmethod
    def get_name(self) -> str:
        """Display name of the plugin."""
        pass

    @abstractmethod
    def get_description(self) -> str:
        """Short description of the plugin."""
        pass

    def get_menu_actions(self) -> list[dict]:
        """
        Returns a list of menu actions provided by this plugin.
        Each action should define 'action_id' which maps to a factory method.
        """
        return []

    def create_task(self, action_id: str, **kwargs) -> AbstractTask:
        """
        Factory method to create a task instance based on action_id.
        Must be implemented if the plugin provides background tasks.
        """
        raise NotImplementedError(f"Plugin {self.get_name()} does not support task creation for {action_id}")

    def handle_event(self, event_name: str, payload: Dict[str, Any], task_id: str):
        """
        Optional handler for custom events emitted by tasks.
        This runs in the MAIN application process (UI thread).
        """
        pass


class PluginTask(ABC):
    """
    One unit of background work in the explicit task API.

    ``run`` receives its context as an argument: there is no ``self.context``,
    no ``_initialize`` and no hidden state set by the runtime. The return value
    becomes the task result and must be serializable (str, int, float, bool,
    list, dict, tuple, None). Raise ``TaskCancelled`` to report a cancellation.

    Not to be confused with ``app.task_queue_manager.Task``, which is the
    queue entry on the UI side.
    """

    @abstractmethod
    def run(self, context: TaskContext):
        """Do the work and return a serializable result."""
        pass


class TaskPlugin(PluginBase):
    """
    Plugin whose tasks use the explicit task API (``PluginTask``).

    The marker is what ``adapter_for`` looks at: a subclass gets
    ``TaskPluginAdapter``, every other ``PluginBase`` keeps the legacy adapter.
    Do not mix both styles in one class -- create two plugins instead.
    """

    def create_task(self, action_id: str, **kwargs) -> PluginTask:
        """
        Factory method returning a ``PluginTask`` for ``action_id``.

        Arguments come from ``EXECUTE_TASK.kwargs`` and are passed through
        unchanged, so the factory is the only place that validates them.
        """
        raise NotImplementedError(
            f"Plugin {self.get_name()} does not support task creation for {action_id}"
        )
