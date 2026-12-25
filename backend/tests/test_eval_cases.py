"""The evaluation dataset must always load: valid fields, unique ids, every outcome covered."""

import typing
from pathlib import Path

from evals.schema import Outcome, load_cases

CASES = Path(__file__).resolve().parent.parent / "evals" / "cases.yaml"


def test_cases_load_and_are_valid():
    cases = load_cases(CASES)
    assert len(cases) >= 20


def test_every_outcome_has_at_least_one_case():
    covered = {case.expect.outcome for case in load_cases(CASES)}
    assert covered == set(typing.get_args(Outcome))
