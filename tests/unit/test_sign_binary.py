# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Code signing is optional and driven by environment secrets.

The release workflow must keep publishing unsigned builds when no
certificates are configured. When the secrets are present, the same script
must sign Windows executables and sign, notarize and staple the macOS bundle.
The commands and the skip/error decisions are tested here with an injected
runner, so no certificate or signing tool is needed.
"""

import base64
import subprocess
from pathlib import Path

import pytest

from scripts.package_builder import sign_binary


def encoded(value=b"certificate"):
    return base64.b64encode(value).decode("ascii")


def windows_environment(**overrides):
    environment = {
        sign_binary.WINDOWS_CERTIFICATE_ENV: encoded(),
        sign_binary.WINDOWS_PASSWORD_ENV: "pfx-password",
    }
    environment.update(overrides)
    return environment


def macos_environment(**overrides):
    environment = {
        sign_binary.MACOS_CERTIFICATE_ENV: encoded(),
        sign_binary.MACOS_CERTIFICATE_PASSWORD_ENV: "p12-password",
        sign_binary.MACOS_IDENTITY_ENV: "Developer ID Application: Example",
        sign_binary.MACOS_NOTARY_APPLE_ID_ENV: "developer@example.com",
        sign_binary.MACOS_NOTARY_PASSWORD_ENV: "app-password",
        sign_binary.MACOS_NOTARY_TEAM_ID_ENV: "TEAM123456",
    }
    environment.update(overrides)
    return environment


def make_windows_source(tmp_path):
    source = tmp_path / "QuickFile"
    internal = source / "_internal"
    internal.mkdir(parents=True)
    (source / "QuickFile.exe").write_bytes(b"exe")
    (internal / "python312.dll").write_bytes(b"dll")
    (internal / "module.pyd").write_bytes(b"pyd")
    (internal / "readme.txt").write_text("not signed", encoding="utf-8")
    (internal / "nested").mkdir()
    (internal / "nested" / "helper.dll").write_bytes(b"dll")
    return source


def make_macos_source(tmp_path):
    app = tmp_path / "QuickFile.app"
    executable = app / "Contents" / "MacOS" / "QuickFile"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"exe")
    return app


def make_signtool(tmp_path):
    signtool = tmp_path / "signtool"
    signtool.write_bytes(b"tool")
    signtool.chmod(0o755)
    return signtool


def flatten(commands):
    return [" ".join(str(part) for part in command) for command in commands]


def test_windows_signing_is_skipped_when_no_secret_is_set():
    assert sign_binary.detect_signing("windows", environ={}) is None


def test_macos_signing_is_skipped_when_no_secret_is_set():
    assert sign_binary.detect_signing("macos", environ={}) is None


def test_linux_never_needs_signing():
    assert sign_binary.detect_signing("linux", environ={}) is None
    assert sign_binary.detect_signing("none", environ={}) is None


def test_a_partial_windows_configuration_is_an_error():
    environment = {
        sign_binary.WINDOWS_CERTIFICATE_ENV: encoded(),
    }

    with pytest.raises(sign_binary.SigningError, match="WINDOWS_CERTIFICATE"):
        sign_binary.detect_signing("windows", environ=environment)


def test_a_partial_macos_configuration_is_an_error():
    environment = {
        sign_binary.MACOS_CERTIFICATE_ENV: encoded(),
        sign_binary.MACOS_IDENTITY_ENV: "Developer ID Application: Example",
    }

    with pytest.raises(sign_binary.SigningError, match="missing"):
        sign_binary.detect_signing("macos", environ=environment)


def test_an_invalid_base64_certificate_is_rejected():
    environment = windows_environment(
        **{sign_binary.WINDOWS_CERTIFICATE_ENV: "not base64!"}
    )

    with pytest.raises(sign_binary.SigningError, match="base64"):
        sign_binary.detect_signing(
            "windows", environ=environment, which=lambda name: "/usr/bin/true"
        )


def test_a_windows_configuration_decodes_the_certificate(tmp_path):
    signtool = make_signtool(tmp_path)
    environment = windows_environment(
        **{sign_binary.SIGNTOOL_ENV: str(signtool)}
    )

    config = sign_binary.detect_signing(
        "windows", environ=environment, which=lambda name: None
    )

    assert config.certificate == b"certificate"
    assert config.password == "pfx-password"
    assert config.signtool == signtool
    assert config.timestamp_url == sign_binary.DEFAULT_TIMESTAMP_URL


def test_a_macos_configuration_generates_a_keychain_password(tmp_path):
    config = sign_binary.detect_signing(
        "macos", environ=macos_environment(), which=lambda name: None
    )

    assert config.certificate == b"certificate"
    assert config.identity == "Developer ID Application: Example"
    assert config.team_id == "TEAM123456"
    assert config.entitlements == sign_binary.MACOS_ENTITLEMENTS
    assert len(config.keychain_password) >= 16
    assert config.keychain_password != macos_environment()[
        sign_binary.MACOS_NOTARY_PASSWORD_ENV
    ]


def test_windows_targets_include_executables_and_extensions(tmp_path):
    source = make_windows_source(tmp_path)

    targets = sign_binary.windows_targets(source)

    assert sorted(path.name for path in targets) == [
        "QuickFile.exe",
        "helper.dll",
        "module.pyd",
        "python312.dll",
    ]
    assert all(path.suffix.lower() != ".txt" for path in targets)


def test_a_windows_build_without_the_executable_is_rejected(tmp_path):
    source = tmp_path / "QuickFile"
    source.mkdir()

    with pytest.raises(sign_binary.SigningError, match="QuickFile.exe"):
        sign_binary.windows_targets(source)


def test_windows_commands_sign_and_verify_every_target(tmp_path):
    signtool = make_signtool(tmp_path)
    config = sign_binary.WindowsSigningConfig(
        certificate=b"certificate",
        password="pfx-password",
        timestamp_url="http://timestamp.example",
        signtool=signtool,
    )
    target = tmp_path / "QuickFile.exe"

    commands = sign_binary.windows_commands(
        config, [target], certificate_path=tmp_path / "certificate.pfx"
    )

    assert len(commands) == 2
    sign, verify = flatten(commands)
    assert sign.startswith(f"{signtool} sign")
    assert "/fd SHA256" in sign
    assert "/td SHA256" in sign
    assert "/tr http://timestamp.example" in sign
    assert str(tmp_path / "certificate.pfx") in sign
    assert "pfx-password" in sign
    assert str(target) in sign
    assert verify.startswith(f"{signtool} verify")
    assert "/pa" in verify
    assert "/all" in verify


def test_windows_signing_removes_the_private_key(tmp_path):
    signtool = make_signtool(tmp_path)
    config = sign_binary.WindowsSigningConfig(
        certificate=b"certificate",
        password="pfx-password",
        timestamp_url="http://timestamp.example",
        signtool=signtool,
    )
    source = make_windows_source(tmp_path)
    calls = []
    work = tmp_path / "work"
    work.mkdir()

    signed = sign_binary.run_windows_signing(
        config, source, runner=calls.append, work_dir=work
    )

    assert signed == 4
    assert len(calls) == 8
    assert not (work / "certificate.pfx").exists()
    assert any(" sign " in f" {command} " for command in flatten(calls))
    assert any(" verify " in f" {command} " for command in flatten(calls))


def test_a_macos_bundle_is_found(tmp_path):
    app = make_macos_source(tmp_path)
    parent = tmp_path / "dist"
    parent.mkdir()
    moved = parent / app.name
    app.rename(moved)

    assert sign_binary.macos_bundle(parent) == moved


def test_a_macos_build_without_a_bundle_is_rejected(tmp_path):
    with pytest.raises(sign_binary.SigningError, match=".app"):
        sign_binary.macos_bundle(tmp_path)


def test_macos_signing_notarizes_and_staples_the_bundle(tmp_path):
    config = sign_binary.MacOSSigningConfig(
        certificate=b"certificate",
        certificate_password="p12-password",
        identity="Developer ID Application: Example",
        apple_id="developer@example.com",
        team_id="TEAM123456",
        notary_password="app-password",
        entitlements=sign_binary.MACOS_ENTITLEMENTS,
        keychain_password="keychain-password",
    )
    app = make_macos_source(tmp_path)
    calls = []
    work = tmp_path / "work"
    work.mkdir()

    signed = sign_binary.run_macos_signing(
        config, app, runner=calls.append, work_dir=work
    )

    assert signed == 1
    commands = flatten(calls)
    assert any("security create-keychain" in command for command in commands)
    assert any("security import" in command for command in commands)
    assert any(
        "codesign --force --deep --options runtime" in command
        and "--entitlements" in command
        and "Developer ID Application: Example" in command
        for command in commands
    )
    assert any("notarytool submit" in command and "--wait" in command for command in commands)
    assert any("stapler staple" in command for command in commands)
    assert any("stapler validate" in command for command in commands)
    assert any("spctl --assess" in command for command in commands)
    assert commands[-1].startswith("security delete-keychain")
    assert not (work / "certificate.p12").exists()


def test_secret_values_are_hidden_in_errors():
    command = ["signtool", "/p", "pfx-password", "/f", "certificate.pfx"]

    redacted = sign_binary.redact_command(command, ["pfx-password"])

    assert "pfx-password" not in redacted
    assert "***" in redacted


def test_a_failing_signing_command_hides_the_password(tmp_path):
    signtool = make_signtool(tmp_path)
    config = sign_binary.WindowsSigningConfig(
        certificate=b"certificate",
        password="pfx-password",
        timestamp_url="http://timestamp.example",
        signtool=signtool,
    )
    source = make_windows_source(tmp_path)
    work = tmp_path / "work"
    work.mkdir()

    def failing(command):
        raise subprocess.CalledProcessError(1, command)

    with pytest.raises(sign_binary.SigningError) as error:
        sign_binary.run_windows_signing(
            config, source, runner=failing, work_dir=work
        )

    assert "pfx-password" not in str(error.value)
    assert not (work / "certificate.pfx").exists()


def test_check_mode_reports_a_missing_configuration(capsys):
    exit_code = sign_binary.main(
        ["--system", "windows", "--check"], environ={}
    )

    assert exit_code == 0
    assert "not configured" in capsys.readouterr().out.lower()


def test_check_mode_reports_a_configured_build(tmp_path, capsys):
    signtool = make_signtool(tmp_path)
    environment = windows_environment(
        **{sign_binary.SIGNTOOL_ENV: str(signtool)}
    )

    exit_code = sign_binary.main(
        ["--system", "windows", "--check"],
        environ=environment,
        which=lambda name: None,
    )

    assert exit_code == 0
    assert "configured" in capsys.readouterr().out.lower()


def test_linux_check_mode_says_signing_is_not_required(capsys):
    exit_code = sign_binary.main(
        ["--system", "none", "--check"], environ={}
    )

    assert exit_code == 0
    assert "not required" in capsys.readouterr().out.lower()


def test_the_macos_entitlements_keep_python_working():
    content = sign_binary.MACOS_ENTITLEMENTS.read_text(encoding="utf-8")

    assert "com.apple.security.cs.allow-unsigned-executable-memory" in content
    assert "com.apple.security.cs.disable-library-validation" in content


def test_the_release_workflow_signs_before_archiving():
    workflow = (
        Path(__file__).resolve().parents[2]
        / ".github"
        / "workflows"
        / "plugin-release.yml"
    ).read_text(encoding="utf-8")

    assert "scripts/package_builder/sign_binary.py" in workflow
    assert "signing: windows" in workflow
    assert "signing: macos" in workflow
    assert "signing: none" in workflow
    assert workflow.index("scripts/package_builder/sign_binary.py") < workflow.index(
        "scripts/package_builder/archive_binary.py"
    )
    for name in (
        "QUICKFILE_WINDOWS_CERTIFICATE_BASE64",
        "QUICKFILE_WINDOWS_CERTIFICATE_PASSWORD",
        "QUICKFILE_MACOS_CERTIFICATE_BASE64",
        "QUICKFILE_MACOS_CERTIFICATE_PASSWORD",
        "QUICKFILE_MACOS_SIGNING_IDENTITY",
        "QUICKFILE_MACOS_NOTARY_APPLE_ID",
        "QUICKFILE_MACOS_NOTARY_PASSWORD",
        "QUICKFILE_MACOS_NOTARY_TEAM_ID",
    ):
        assert f"secrets.{name}" in workflow

