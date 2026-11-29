"""The runner saves each prediction when its case finishes and never overwrites predictions.jsonl."""

import json

import pytest

from common.paths import OPTION_A
from evaluation.runner import run_evaluation
from evaluation.scoring import ConditionPrediction

PACK = OPTION_A / "pack" / "option-a-pack-v3" / "dev_40_pack.json"


class _StoppedAfter:
    """Fake condition: answers `n` cases, then the run is stopped (as with Ctrl+C or a task stop)."""

    condition = "A2"
    config_id = "fake-stopped"

    def __init__(self, n):
        self.n, self.seen = n, 0

    def config_hash(self):
        return "0" * 64

    def run_case(self, case_input, *, a1_form_fields=None):
        if self.seen == self.n:
            raise KeyboardInterrupt
        self.seen += 1
        return ConditionPrediction(case_id=case_input.case_id, condition=self.condition, config_id=self.config_id,
                                   status="needs_review", status_reason="fake")


def test_stopped_run_keeps_finished_predictions(tmp_path):
    with pytest.raises(KeyboardInterrupt):
        run_evaluation(cases_path=PACK, output_dir=tmp_path, adapters=[_StoppedAfter(3)], split="dev", n_resamples=10)
    rows = [json.loads(line) for line in (tmp_path / "predictions.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r["case_id"] for r in rows] == ["dev_S1_001", "dev_S1_002", "dev_S1_003"]
    assert not (tmp_path / "case_scores.jsonl").exists()  # nothing scored before inference finished


@pytest.mark.parametrize("existing", ["predictions.jsonl", "run_manifest.json"])
def test_existing_run_files_are_never_overwritten(tmp_path, existing):
    (tmp_path / existing).write_text("kept\n", encoding="utf-8")
    with pytest.raises(FileExistsError):
        run_evaluation(cases_path=PACK, output_dir=tmp_path, adapters=[_StoppedAfter(1)], split="dev", n_resamples=10)
    assert (tmp_path / existing).read_text(encoding="utf-8") == "kept\n"


def _stop_after_three(tmp_path):
    with pytest.raises(KeyboardInterrupt):
        run_evaluation(cases_path=PACK, output_dir=tmp_path, adapters=[_StoppedAfter(3)], split="dev", n_resamples=10)
    return (tmp_path / "predictions.jsonl").read_text(encoding="utf-8")


def test_resume_runs_only_the_missing_cases(tmp_path):
    first = _stop_after_three(tmp_path)
    manifest = (tmp_path / "run_manifest.json").read_text(encoding="utf-8")
    second = _StoppedAfter(10_000)
    run_evaluation(cases_path=PACK, output_dir=tmp_path, adapters=[second], split="dev", n_resamples=10, resume=True)
    text = (tmp_path / "predictions.jsonl").read_text(encoding="utf-8")
    assert text.startswith(first)                       # saved predictions untouched
    assert len(text.splitlines()) == 40 and second.seen == 37
    assert (tmp_path / "run_manifest.json").read_text(encoding="utf-8") == manifest
    log = [json.loads(line) for line in (tmp_path / "resume_log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(r["kept_predictions"], r["remaining"]) for r in log] == [(3, 37)]
    assert (tmp_path / "case_scores.jsonl").exists()


def test_resume_refused_when_the_run_setup_differs(tmp_path):
    _stop_after_three(tmp_path)
    other = _StoppedAfter(10_000)
    other.config_hash = lambda: "1" * 64
    with pytest.raises(ValueError, match="adapters"):
        run_evaluation(cases_path=PACK, output_dir=tmp_path, adapters=[other], split="dev", n_resamples=10, resume=True)
    assert other.seen == 0


def test_resume_refused_on_a_cut_off_line(tmp_path):
    _stop_after_three(tmp_path)
    with (tmp_path / "predictions.jsonl").open("a", encoding="utf-8") as fh:
        fh.write('{"case_id": "dev_S1_00')
    with pytest.raises(ValueError, match="unreadable line"):
        run_evaluation(cases_path=PACK, output_dir=tmp_path, adapters=[_StoppedAfter(10_000)], split="dev",
                       n_resamples=10, resume=True)
