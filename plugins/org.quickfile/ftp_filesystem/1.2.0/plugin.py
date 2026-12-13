# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

from ftp_provider import FtpFileSystem
from plugins.base import RemoteFileSystemPlugin


class FtpFileSystemPlugin(RemoteFileSystemPlugin):
    def get_name(self):
        return "FTP/FTPS Client"

    def get_description(self):
        return "Browses, transfers and manages files on FTP and FTPS servers in QuickFile panels."

    def get_schemes(self):
        return ["ftp", "ftps"]

    def create_filesystem(self, profile, password):
        return FtpFileSystem(profile, password)
