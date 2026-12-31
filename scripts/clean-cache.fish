#!/usr/bin/env fish
# ==============================================================================
# QuickFile - Cache Cleanup Script (Fish)
#
# Description:
#   Removes compiled Python code, test caches and linter caches from the entire
#   project and all subdirectories.
#
# Usage:
#   ./scripts/clean-cache.fish
#
# Project: QuickFile
# Author:  Dawid Bielecki "dawciobiel"
# Date:    2026-12-31
# Version: 1.0.0
# License: GNU General Public License v3.0
# CLA:     Contributers License Agreement (CLA.md)
#
# Copyright (c) 2026 Dawid Bielecki. All rights reserved.
# ==============================================================================

# Go to the main project directory
cd (status dirname)/..

# Removing compiled Python code and test and linter caches from the entire project and all subdirectories
find . -type d \( -name __pycache__ -o -name ".pytest_cache" -o -name ".ruff_cache" \) -exec rm -rf {} +
