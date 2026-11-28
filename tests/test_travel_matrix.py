"""Stored TomTom matrix loader and its attachment to case inputs."""

import json

import pytest

from common.travel_matrix import EXPECTED_PROFILE, load_travel_matrix
from evaluation.runner import load_benchmark_pack


def _write(tmp_path, **overrides):
    data = {"profile": EXPECTED_PROFILE, "snapshot_version": "snap-1",
            "pairs": {"v_01>v_02": {"meters": 2345, "seconds": 301, "minutes": 6}}}
    data.update(overrides)
    path = tmp_path / "tomtom_matrix.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_converts_to_scheduler_format(tmp_path):
    matrix, provenance = load_travel_matrix(_write(tmp_path), snapshot_version="snap-1")
    assert matrix == {"v_01": {"v_02": {"travel_minutes": 6.0, "distance_km": 2.345}}}
    assert provenance["pairs"] == 1 and len(provenance["sha256"]) == 64


def test_rejects_other_profile(tmp_path):
    with pytest.raises(ValueError, match="profile"):
        load_travel_matrix(_write(tmp_path, profile="with-traffic"))


def test_rejects_other_snapshot(tmp_path):
    with pytest.raises(ValueError, match="snapshot"):
        load_travel_matrix(_write(tmp_path), snapshot_version="snap-2")


def test_missing_file_explains_how_to_build(tmp_path):
    with pytest.raises(FileNotFoundError, match="--fetch"):
        load_travel_matrix(tmp_path / "absent.json")


def test_pack_attaches_matrix_to_every_case(tmp_path):
    reference = {"canonical_intent": {}, "plan_violations": {}, "feasible_utilities": {}}
    cases = [{"case_id": cid, "request_text": "x", "reference": reference, "gold_status": "gold"}
             for cid in ("a", "b")]
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    matrix = {"v_01": {"v_02": {"travel_minutes": 6.0, "distance_km": 2.345}}}
    inputs, _, _ = load_benchmark_pack(path, travel_matrix=matrix)
    assert [case.travel_matrix for case in inputs] == [matrix, matrix]
