#!/usr/bin/env fish
# ==============================================================================
# QuickFile - Build Artifacts Cleanup Script (Fish)
#
# Description:
#   Removes the build, dist and *.egg-info directories from the project root.
#
# Usage:
#   ./scripts/clean-builds.fish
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

# Deleting the build, dist and *.egg-inf directories
rm -rf build dist *.egg-info
