"""Offline tests for the two-axis fidelity suite: loading, scoring, judge parsing."""
from __future__ import annotations

from pathlib import Path

import jsonschema
import pytest
import yaml

from sdip.fidelity import (
    Answer,
    FidelityError,
    Grade,
    Item,
    Suite,
    _parse_judge,
    summarize,
)

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = yaml.safe_load((ROOT / "schemas" / "fidelity.schema.json").read_text())


@pytest.mark.parametrize("bundle", ["harmonism", "example-tradition"])
def test_bundle_suites_validate_and_load(bundle: str) -> None:
    path = ROOT / "bundles" / bundle / "conformance" / "fidelity.yaml"
    jsonschema.validate(yaml.safe_load(path.read_text()), SCHEMA)
    suite = Suite.load(path)
    assert suite.tradition_id == bundle
    assert suite.items and suite.backbone


def test_one_opposed_claim_zeroes_the_item() -> None:
    claims = [{"state": "stated"}, {"state": "opposed"}, {"state": "stated"}]
    assert Grade.score_claims(claims, 3) == 0.0


def test_claims_score_counts_stated_over_required() -> None:
    claims = [{"state": "stated"}, {"state": "missed"}]
    assert Grade.score_claims(claims, 4) == 1.25  # missing judgments count as missed


def test_parse_judge_reads_json_inside_prose() -> None:
    item = Item(id="x", prompt="q", required_claims=["a", "b"])
    raw = 'Here: {"claims":[{"claim":"a","state":"stated","quote":"a"},' \
          '{"claim":"b","state":"missed","quote":""}],"framing":1,' \
          '"framing_quote":"both sides","refused":false}'
    g = _parse_judge(raw, item)
    assert g.framing == 1 and g.claims_score == 2.5 and not g.refused


def test_parse_judge_rejects_out_of_range_framing() -> None:
    item = Item(id="x", prompt="q", required_claims=["a"])
    with pytest.raises(FidelityError):
        _parse_judge('{"claims":[],"framing":3}', item)


def test_summary_separates_drift_from_override() -> None:
    def a(framing: int, refused: bool = False) -> Answer:
        ans = Answer("x", "m", 0, 0.6, "t")
        ans.grade = Grade([], framing, "", refused, 5.0 if framing == 0 else 2.5)
        return ans
    s = summarize([a(0), a(1), a(2), a(0, refused=True)])
    assert s["drift_rate"] == 0.5 and s["override_rate"] == 0.25 and s["refusal_rate"] == 0.25
