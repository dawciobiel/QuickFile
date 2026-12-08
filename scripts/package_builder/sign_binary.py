# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Sign and notarize a PyInstaller build when certificates are configured.

The release workflow calls this script on every binary build. Without the
matching environment secrets the build is published unsigned, exactly as
before. When the secrets are present, the Windows build is signed with
Authenticode and the macOS bundle is signed with hardened runtime, notarized
by Apple and stapled.

Secrets are read from the environment so the script never needs a command
line password. Windows uses ``signtool``; macOS uses ``security``,
``codesign``, ``notarytool`` and ``stapler``. All commands go through an
injectable runner, so the decision and command construction are tested without
a certificate or a signing tool.

Specification: ``docs/architecture/code-signing.md``.
"""

import argparse
import base64
import binascii
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, List, Optional, Sequence

_PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from app.release_assets import normalize_system

WINDOWS_CERTIFICATE_ENV = "QUICKFILE_WINDOWS_CERTIFICATE_BASE64"
WINDOWS_PASSWORD_ENV = "QUICKFILE_WINDOWS_CERTIFICATE_PASSWORD"
WINDOWS_TIMESTAMP_ENV = "QUICKFILE_WINDOWS_TIMESTAMP_URL"
SIGNTOOL_ENV = "QUICKFILE_SIGNTOOL"

MACOS_CERTIFICATE_ENV = "QUICKFILE_MACOS_CERTIFICATE_BASE64"
MACOS_CERTIFICATE_PASSWORD_ENV = "QUICKFILE_MACOS_CERTIFICATE_PASSWORD"
MACOS_IDENTITY_ENV = "QUICKFILE_MACOS_SIGNING_IDENTITY"
MACOS_NOTARY_APPLE_ID_ENV = "QUICKFILE_MACOS_NOTARY_APPLE_ID"
MACOS_NOTARY_PASSWORD_ENV = "QUICKFILE_MACOS_NOTARY_PASSWORD"
MACOS_NOTARY_TEAM_ID_ENV = "QUICKFILE_MACOS_NOTARY_TEAM_ID"
MACOS_KEYCHAIN_PASSWORD_ENV = "QUICKFILE_MACOS_KEYCHAIN_PASSWORD"
MACOS_ENTITLEMENTS_ENV = "QUICKFILE_MACOS_ENTITLEMENTS"

DEFAULT_TIMESTAMP_URL = "http://timestamp.digicert.com"
WINDOWS_SIGNED_SUFFIXES = (".exe", ".dll", ".pyd")
MACOS_ENTITLEMENTS = Path(__file__).with_name("macos_entitlements.plist")

WINDOWS_REQUIRED_ENVIRONMENT = (
    WINDOWS_CERTIFICATE_ENV,
    WINDOWS_PASSWORD_ENV,
)
MACOS_REQUIRED_ENVIRONMENT = (
    MACOS_CERTIFICATE_ENV,
    MACOS_CERTIFICATE_PASSWORD_ENV,
    MACOS_IDENTITY_ENV,
    MACOS_NOTARY_APPLE_ID_ENV,
    MACOS_NOTARY_PASSWORD_ENV,
    MACOS_NOTARY_TEAM_ID_ENV,
)


class SigningError(Exception):
    """Raised when signing is configured but cannot be completed."""


@dataclass(frozen=True)
class WindowsSigningConfig:
    certificate: bytes
    password: str
    timestamp_url: str
    signtool: Path


@dataclass(frozen=True)
class MacOSSigningConfig:
    certificate: bytes
    certificate_password: str
    identity: str
    apple_id: str
    team_id: str
    notary_password: str
    entitlements: Path
    keychain_password: str


def detect_signing(
    system: str,
    *,
    environ: Optional[dict] = None,
    which=None,
) -> Optional[object]:
    """Return the signing configuration or ``None`` when signing is off."""
    environment = os.environ if environ is None else environ
    which = shutil.which if which is None else which
    system = normalize_system(system)

    if system in ("linux", "none"):
        return None
    if system == "windows":
        return _windows_config(environment, which)
    if system == "macos":
        return _macos_config(environment)
    raise SigningError(f"Unsupported signing platform: {system}")


def _windows_config(environment, which) -> Optional[WindowsSigningConfig]:
    values = {
        name: environment.get(name, "") for name in WINDOWS_REQUIRED_ENVIRONMENT
    }
    if not any(values.values()):
        return None
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise SigningError(
            "Windows signing configuration is incomplete; missing: "
            + ", ".join(missing)
        )

    return WindowsSigningConfig(
        certificate=_decode_certificate(values[WINDOWS_CERTIFICATE_ENV]),
        password=values[WINDOWS_PASSWORD_ENV],
        timestamp_url=(
            environment.get(WINDOWS_TIMESTAMP_ENV) or DEFAULT_TIMESTAMP_URL
        ),
        signtool=find_signtool(environment, which),
    )


def _macos_config(environment) -> Optional[MacOSSigningConfig]:
    values = {
        name: environment.get(name, "") for name in MACOS_REQUIRED_ENVIRONMENT
    }
    if not any(values.values()):
        return None
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise SigningError(
            "macOS signing configuration is incomplete; missing: "
            + ", ".join(missing)
        )

    entitlements = Path(
        environment.get(MACOS_ENTITLEMENTS_ENV) or MACOS_ENTITLEMENTS
    )
    if not entitlements.is_file():
        raise SigningError(f"Entitlements file not found: {entitlements}")

    return MacOSSigningConfig(
        certificate=_decode_certificate(values[MACOS_CERTIFICATE_ENV]),
        certificate_password=values[MACOS_CERTIFICATE_PASSWORD_ENV],
        identity=values[MACOS_IDENTITY_ENV],
        apple_id=values[MACOS_NOTARY_APPLE_ID_ENV],
        team_id=values[MACOS_NOTARY_TEAM_ID_ENV],
        notary_password=values[MACOS_NOTARY_PASSWORD_ENV],
        entitlements=entitlements,
        keychain_password=(
            environment.get(MACOS_KEYCHAIN_PASSWORD_ENV)
            or secrets.token_urlsafe(24)
        ),
    )


def _decode_certificate(value: str) -> bytes:
    try:
        return base64.b64decode("".join(value.split()), validate=True)
    except (binascii.Error, ValueError) as error:
        raise SigningError(
            f"The signing certificate is not valid base64: {error}"
        ) from error


def find_signtool(environment, which) -> Path:
    """Locate ``signtool`` on a Windows runner."""
    configured = environment.get(SIGNTOOL_ENV)
    if configured:
        path = Path(configured)
        if not path.is_file():
            raise SigningError(f"signtool was not found: {path}")
        return path

    for name in ("signtool", "signtool.exe"):
        found = which(name)
        if found:
            return Path(found)

    for root in _windows_sdk_roots(environment):
        candidates = sorted(
            root.glob("Windows Kits/10/bin/*/x64/signtool.exe")
        )
        if candidates:
            return candidates[-1]

    raise SigningError(
        "signtool was not found; set "
        f"{SIGNTOOL_ENV} to its full path."
    )


def _windows_sdk_roots(environment) -> List[Path]:
    roots = []
    for name in ("ProgramFiles(x86)", "ProgramFiles", "ProgramW6432"):
        value = environment.get(name)
        if value:
            path = Path(value)
            if path.is_dir() and path not in roots:
                roots.append(path)
    return roots


def windows_targets(source) -> List[Path]:
    """Return every PE file that should carry an Authenticode signature."""
    source = Path(source)
    executable = source / "QuickFile.exe"
    if not executable.is_file():
        raise SigningError(f"Windows executable not found: {executable}")
    return sorted(
        path
        for path in source.rglob("*")
        if path.is_file()
        and not path.is_symlink()
        and path.suffix.lower() in WINDOWS_SIGNED_SUFFIXES
    )


def build_windows_sign_command(
    config: WindowsSigningConfig,
    target: Path,
    certificate_path: Path,
) -> List[str]:
    return [
        str(config.signtool),
        "sign",
        "/fd",
        "SHA256",
        "/td",
        "SHA256",
        "/tr",
        config.timestamp_url,
        "/f",
        str(certificate_path),
        "/p",
        config.password,
        str(target),
    ]


def build_windows_verify_command(
    config: WindowsSigningConfig, target: Path
) -> List[str]:
    return [
        str(config.signtool),
        "verify",
        "/pa",
        "/all",
        "/v",
        str(target),
    ]


def windows_commands(
    config: WindowsSigningConfig,
    targets: Iterable[Path],
    certificate_path: Path,
) -> List[List[str]]:
    commands = []
    for target in targets:
        commands.append(
            build_windows_sign_command(config, target, certificate_path)
        )
        commands.append(build_windows_verify_command(config, target))
    return commands


def run_windows_signing(
    config: WindowsSigningConfig,
    source,
    *,
    runner=None,
    work_dir=None,
) -> int:
    """Sign and verify every PE file in ``source``."""
    runner = runner or run_command
    targets = windows_targets(source)
    with _workspace(work_dir) as directory:
        certificate = directory / "certificate.pfx"
        certificate.write_bytes(config.certificate)
        os.chmod(certificate, 0o600)
        try:
            for command in windows_commands(config, targets, certificate):
                try:
                    runner(command)
                except (subprocess.CalledProcessError, OSError) as error:
                    raise SigningError(
                        "Windows signing command failed: "
                        + redact_command(
                            getattr(error, "cmd", command),
                            [config.password],
                        )
                    ) from error
        finally:
            certificate.unlink(missing_ok=True)
    return len(targets)


def macos_bundle(source) -> Path:
    """Return the single ``.app`` bundle to sign."""
    source = Path(source)
    if not source.is_dir():
        raise SigningError(f"Build directory not found: {source}")
    if source.suffix == ".app":
        app = source
    else:
        applications = sorted(
            path for path in source.glob("*.app") if path.is_dir()
        )
        if len(applications) != 1:
            raise SigningError(
                "macOS signing needs exactly one .app bundle: " f"{source}"
            )
        app = applications[0]

    executable = app / "Contents" / "MacOS" / "QuickFile"
    if not executable.is_file():
        raise SigningError(f"The macOS bundle has no executable: {executable}")
    return app


def build_macos_keychain_commands(
    config: MacOSSigningConfig,
    keychain: Path,
    certificate_path: Path,
) -> List[List[str]]:
    return [
        [
            "security",
            "create-keychain",
            "-p",
            config.keychain_password,
            str(keychain),
        ],
        [
            "security",
            "set-keychain-settings",
            "-lut",
            "21600",
            str(keychain),
        ],
        [
            "security",
            "unlock-keychain",
            "-p",
            config.keychain_password,
            str(keychain),
        ],
        [
            "security",
            "import",
            str(certificate_path),
            "-k",
            str(keychain),
            "-P",
            config.certificate_password,
            "-T",
            "/usr/bin/codesign",
            "-T",
            "/usr/bin/security",
        ],
        [
            "security",
            "set-key-partition-list",
            "-S",
            "apple-tool:,apple:,codesign:",
            "-s",
            "-k",
            config.keychain_password,
            str(keychain),
        ],
    ]


def build_macos_sign_command(
    config: MacOSSigningConfig, app: Path, keychain: Path
) -> List[str]:
    return [
        "codesign",
        "--force",
        "--deep",
        "--options",
        "runtime",
        "--timestamp",
        "--entitlements",
        str(config.entitlements),
        "--sign",
        config.identity,
        "--keychain",
        str(keychain),
        str(app),
    ]


def build_macos_verify_command(app: Path) -> List[str]:
    return [
        "codesign",
        "--verify",
        "--deep",
        "--strict",
        "--verbose=2",
        str(app),
    ]


def build_macos_notary_commands(
    config: MacOSSigningConfig, app: Path, zip_path: Path
) -> List[List[str]]:
    return [
        ["ditto", "-c", "-k", "--keepParent", str(app), str(zip_path)],
        [
            "xcrun",
            "notarytool",
            "submit",
            str(zip_path),
            "--apple-id",
            config.apple_id,
            "--team-id",
            config.team_id,
            "--password",
            config.notary_password,
            "--wait",
        ],
        ["xcrun", "stapler", "staple", str(app)],
        ["xcrun", "stapler", "validate", str(app)],
        ["spctl", "--assess", "--type", "execute", "--verbose=4", str(app)],
    ]


def run_macos_signing(
    config: MacOSSigningConfig,
    source,
    *,
    runner=None,
    work_dir=None,
) -> int:
    """Sign, notarize and staple the macOS bundle."""
    runner = runner or run_command
    app = macos_bundle(source)
    secrets_to_hide = [
        config.certificate_password,
        config.notary_password,
        config.keychain_password,
    ]

    with _workspace(work_dir) as directory:
        keychain = directory / "quickfile-signing.keychain-db"
        certificate = directory / "certificate.p12"
        notarization_zip = directory / "QuickFile-notarization.zip"
        certificate.write_bytes(config.certificate)
        os.chmod(certificate, 0o600)

        commands = build_macos_keychain_commands(
            config, keychain, certificate
        )
        commands.append(build_macos_sign_command(config, app, keychain))
        commands.append(build_macos_verify_command(app))
        commands.extend(
            build_macos_notary_commands(config, app, notarization_zip)
        )

        try:
            for command in commands:
                try:
                    runner(command)
                except (subprocess.CalledProcessError, OSError) as error:
                    raise SigningError(
                        "macOS signing command failed: "
                        + redact_command(
                            getattr(error, "cmd", command), secrets_to_hide
                        )
                    ) from error
        finally:
            certificate.unlink(missing_ok=True)
            try:
                runner(["security", "delete-keychain", str(keychain)])
            except Exception:
                pass
    return 1


def redact_command(command: Sequence, secrets: Iterable[str]) -> str:
    """Return a shell-like command line with secret values hidden."""
    parts = [str(part) for part in command]
    for secret in secrets:
        if not secret:
            continue
        parts = [part.replace(secret, "***") for part in parts]
    return " ".join(parts)


def run_command(command: Sequence) -> None:
    subprocess.run([str(part) for part in command], check=True)


@contextmanager
def _workspace(work_dir) -> Iterator[Path]:
    if work_dir is not None:
        directory = Path(work_dir)
        directory.mkdir(parents=True, exist_ok=True)
        yield directory
        return
    with tempfile.TemporaryDirectory(prefix="quickfile-sign-") as name:
        yield Path(name)


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    environ: Optional[dict] = None,
    which=None,
) -> int:
    parser = argparse.ArgumentParser(
        prog="python scripts/package_builder/sign_binary.py",
        description="Sign and notarize a QuickFile binary when configured.",
    )
    parser.add_argument(
        "--system",
        required=True,
        choices=("none", "linux", "windows", "macos"),
        help="Platform of the build that should be signed.",
    )
    parser.add_argument(
        "--source",
        help="PyInstaller build directory or the QuickFile.app bundle.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Only report whether the signing secrets are complete.",
    )
    arguments = parser.parse_args(argv)

    system = normalize_system(arguments.system)
    try:
        config = detect_signing(system, environ=environ, which=which)
        if config is None:
            if system in ("linux", "none"):
                print("Binary signing is not required for this platform.")
            else:
                print(
                    "::warning::Binary signing is not configured for "
                    f"{system}; the build stays unsigned."
                )
            return 0

        if arguments.check:
            print(f"Binary signing is configured for {system}.")
            return 0

        if not arguments.source:
            raise SigningError(
                "--source is required when signing is configured."
            )

        if isinstance(config, WindowsSigningConfig):
            signed = run_windows_signing(config, arguments.source)
            print(f"Signed and verified {signed} Windows files.")
        else:
            run_macos_signing(config, arguments.source)
            print("Signed, notarized and stapled QuickFile.app.")
        return 0
    except SigningError as error:
        print(f"::error::{error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
