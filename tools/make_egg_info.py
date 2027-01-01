#!/usr/bin/env python3
"""Generate star_reader.egg-info in the root of this checkout.

Run it once in a new git worktree, and again after the entry points in
``pyproject.toml`` change, before running the test suite there::

    python tools/make_egg_info.py

star finds its engines, formats and exporters through installed entry points.
The development environment and the Linux image carry those of the checkout they
were installed from, which may be another version of star.  Python started from
this checkout's root reads the entry points written here first, natively and in
the container, so ``tests/test_plugins.py`` checks this checkout's own.

It writes only ``star_reader.egg-info`` in the checkout root, which git
ignores, and it installs nothing.  It needs setuptools.
"""
import os
import sys
from pathlib import Path

import setuptools

os.chdir(Path(__file__).resolve().parent.parent)
sys.argv = ["setup.py", "--quiet", "egg_info"]
setuptools.setup()
