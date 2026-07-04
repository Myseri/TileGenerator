#!/usr/bin/env python3
"""Backward-compatible entry point. Prefer the installed `tilegen` command.

    python generate.py --seed 1234 --tile-size 128 --out output
"""
from tilegen.cli import main

if __name__ == "__main__":
    main()
