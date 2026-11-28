"""Constants shared by engine/ and evaluation/. Define them here only."""

from __future__ import annotations

VIOLATION_CODES: tuple[str, ...] = (
    "customer-overlap",  # intra-plan overlap between two services in the same plan
    "travel-buffer",
    "budget",
    "distance",
)
