# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

from ftp_provider import FtpFileSystem
from sftp_provider import SftpFileSystem
from plugins.base import RemoteFileSystemPlugin


class FtpFileSystemPlugin(RemoteFileSystemPlugin):
    def get_name(self):
        return "FTP/SFTP Client"

    def get_description(self):
        return "Browses, transfers and manages files on FTP, FTPS and SFTP servers in QuickFile panels."

    def get_schemes(self):
        return ["ftp", "ftps", "sftp"]

    def create_filesystem(self, profile, password):
        if profile.get("protocol") == "sftp":
            return SftpFileSystem(profile, password)
        return FtpFileSystem(profile, password)
