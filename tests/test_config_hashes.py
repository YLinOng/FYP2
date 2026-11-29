"""Every condition's config hash can be computed (the runner writes them all before any case runs)."""

import re

import pytest

from engine.pipeline import StatelessIARSEngine
from evaluation.adapter import A1Adapter, A2Adapter, A3I0Adapter, A4Adapter, AttemptJournal

HEX64 = re.compile(r"^[0-9a-f]{64}$")


@pytest.fixture
def adapters(tmp_path):
    engine = StatelessIARSEngine()
    journal = AttemptJournal(tmp_path / "model_attempts.jsonl")
    return {
        "A1": A1Adapter(engine),
        "A2": A2Adapter(engine),
        "A3I-0": A3I0Adapter(journal=journal),
        "A4": A4Adapter(engine, journal=journal),
    }


def test_every_condition_has_a_config_hash(adapters):
    hashes = {name: adapter.config_hash() for name, adapter in adapters.items()}
    assert all(HEX64.match(h) for h in hashes.values()), hashes
    assert len(set(hashes.values())) == len(hashes)


@pytest.mark.parametrize("make", [A1Adapter, A2Adapter])
def test_engine_driven_hashes_follow_the_engine(make):
    # A1 binds candidates with the engine and A2 runs it, so a different engine must give a different hash
    assert make(StatelessIARSEngine()).config_hash() != make(StatelessIARSEngine(engine_tag="other")).config_hash()
