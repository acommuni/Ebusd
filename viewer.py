#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Viewer for the dump_registres.sqlite database (localhost only).

Thin entry point: the implementation lives in the ebusd_lib package
(logutil, config, csvconfig, decoding, ebusd, dbstore, filters, views,
webserver). Usage: python viewer.py   (or viewer.bat), Ctrl+C to stop.
"""
from ebusd_lib.webserver import main

if __name__ == "__main__":
    main()
