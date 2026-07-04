"""Load a generation config from JSON or TOML.

The config is plain data — generation params plus an optional inline biome
definition — so new biomes/looks are authored without touching code.
See `configs/` for examples and `tilegen/cli.py` for how keys are applied.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict


def load_config(path: str) -> Dict:
    p = Path(path)
    text = p.read_text()
    if p.suffix.lower() == ".toml":
        try:
            import tomllib  # Python 3.11+
        except ModuleNotFoundError:  # pragma: no cover
            try:
                import tomli as tomllib  # type: ignore
            except ModuleNotFoundError:
                raise SystemExit("TOML config requires Python 3.11+ or `pip install tomli`")
        return tomllib.loads(text)
    return json.loads(text)
