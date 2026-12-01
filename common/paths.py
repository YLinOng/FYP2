"""Repo-anchored paths so scripts work from any working directory."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

ENV_FILE = ROOT / ".env"

DATA = ROOT / "data"
SNAPSHOT_DIR = DATA / "snapshot"
SNAPSHOT = SNAPSHOT_DIR / "world_2025_07_15.json"
SNAPSHOT_14D = SNAPSHOT_DIR / "world_2025_07_15_real14d.json"  # 16-29 July; used by the real-user pack
OPTION_A = DATA / "option_a"
REAL_USER = DATA / "real_user"
TRAVEL_MATRIX_DIR = DATA / "travel_matrix"
TRAVEL_MATRIX = TRAVEL_MATRIX_DIR / "tomtom_matrix.json"

RESULTS = ROOT / "results"
DOCS = ROOT / "docs"
