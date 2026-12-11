# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""Remote file systems shown in the browser panels.

The first implementation is the FTP/FTPS provider in
``plugins/org.quickfile/ftp_filesystem``. Remote locations are addressed with
``ftp://profile/path``; credentials never become part of a path.
"""
