"""A3I-0's intent.time can carry a window, and a correct window scores as a time match."""

from google.genai import types

from evaluation.LLM_only_config import A3I0_RESPONSE_SCHEMA
from evaluation.scoring import score_intent

TIME = A3I0_RESPONSE_SCHEMA["properties"]["intent"]["properties"]["time"]


def test_time_schema_has_start_and_end():
    # An object with no properties can only be filled with {} under forced function calling
    assert set(TIME["properties"]) == {"start", "end"}
    assert TIME["required"] == ["start", "end"]
    assert TIME["nullable"] is True


def test_schema_is_accepted_by_the_sdk():
    decl = types.FunctionDeclaration(name="t", description="t", parameters=A3I0_RESPONSE_SCHEMA)
    time_schema = decl.parameters.properties["intent"].properties["time"]
    assert set(time_schema.properties) == {"start", "end"}


def _ref(start_min, end_min, offset=0):
    return {"services": ["Gym"], "date": "2025-07-17",
            "time_window": {"label": "x", "start_min": start_min, "end_min": end_min, "end_day_offset": offset}}


def _pred(time):
    return {"services": ["Gym"], "date": "2025-07-17", "time": time, "order": None, "budget": None, "distance": None}


def test_same_day_window_matches():
    _, fields = score_intent(_pred({"start": "13:30", "end": "17:00"}), _ref(810, 1020))
    assert fields["time"] == {"tp": 1, "fp": 0, "fn": 0}


def test_overnight_window_matches():
    _, fields = score_intent(_pred({"start": "21:00", "end": "01:30"}), _ref(1260, 1530, 1))
    assert fields["time"] == {"tp": 1, "fp": 0, "fn": 0}


def test_empty_time_object_is_a_miss():
    _, fields = score_intent(_pred({}), _ref(810, 1020))
    assert fields["time"]["tp"] == 0
