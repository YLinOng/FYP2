"""Load the stored TomTom matrix (builder.tomtom_matrix) in the scheduler's lookup format.

Stored:  {"profile", "snapshot_version", "pairs": {"v_01>v_02": {"meters", "seconds", "minutes", ...}}}
Returned: {"v_01": {"v_02": {"travel_minutes": <whole minutes, rounded up>, "distance_km": <road km>}}}

Same-vendor pairs are not stored; the scheduler treats them as 0 minutes and 0 km.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from common.paths import TRAVEL_MATRIX

EXPECTED_PROFILE = "tomtom-v1-car-no-traffic-v1"


def load_travel_matrix(
    path: str | Path = TRAVEL_MATRIX,
    *,
    snapshot_version: str | None = None,
) -> tuple[dict[str, dict[str, dict[str, float]]], dict[str, Any]]:
    """Return (matrix, provenance). Raises if the file is missing, of another profile or snapshot."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"{path} not found; build it with: python -m builder.tomtom_matrix --fetch")
    raw_bytes = path.read_bytes()
    data = json.loads(raw_bytes)
    if data.get("profile") != EXPECTED_PROFILE:
        raise ValueError(f"Unexpected travel matrix profile {data.get('profile')!r}")
    if snapshot_version is not None and data.get("snapshot_version") != snapshot_version:
        raise ValueError(
            f"Travel matrix built for snapshot {data.get('snapshot_version')!r}, not {snapshot_version!r}")

    matrix: dict[str, dict[str, dict[str, float]]] = {}
    for key, entry in data["pairs"].items():
        origin, _, destination = key.partition(">")
        if not origin or not destination:
            raise ValueError(f"Malformed travel matrix key {key!r}")
        matrix.setdefault(origin, {})[destination] = {
            "travel_minutes": float(entry["minutes"]),
            "distance_km": round(float(entry["meters"]) / 1000.0, 3),
        }

    provenance = {
        "path": str(path),
        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "profile": data["profile"],
        "snapshot_version": data.get("snapshot_version"),
        "pairs": len(data["pairs"]),
    }
    return matrix, provenance
