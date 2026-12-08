"""Observation adjustments (sspi.adjustments) and approved changes on an
indicator definition: what an outlier rule or a replaced imputation does,
and that the baseline the parity tests run is untouched by either."""

import dataclasses
from dataclasses import dataclass

import pytest

from sspi.adjustments import Cap, DropObservations, apply_adjustments
from sspi.errors import IndicatorDefinitionError, InvalidObservationError
from sspi.facade import scores_frame
from sspi.indicators import ReplacedImputation, compute_indicator, registry
from sspi.indicators.strategy import SeriesFillThenScore
from sspi.scoring import Observation


def obs(country, year, value, dataset="WB_PUBACC", **provenance):
    return Observation(dataset, country, year, value, "PERCENT", provenance)


ROWS = (obs("USA", 2020, 120.0, source="x"), obs("FRA", 2020, 50.0, source="x"), obs("BRA", 2020, -5.0))


# --- the rules ---------------------------------------------------------------


def test_cap_clamps_only_values_outside_its_bounds_and_records_the_change():
    out = apply_adjustments([Cap("WB_PUBACC", "PUBACC-9", lower=0, upper=100)], ROWS)
    assert [o.value for o in out] == [100.0, 50.0, 0.0]
    assert dict(out[0].provenance) == {"source": "x", "adjusted_by": ["PUBACC-9"], "original_value": 120.0}
    assert out[1] is ROWS[1]  # unchanged rows are the same objects, provenance untouched
    assert dict(out[2].provenance) == {"adjusted_by": ["PUBACC-9"], "original_value": -5.0}


def test_drop_observations_leaves_out_the_named_rows_only():
    out = apply_adjustments([DropObservations("WB_PUBACC", "PUBACC-9", rows=(("USA", 2020), ("USA", 2019)))], ROWS)
    assert [(o.country_code, o.year) for o in out] == [("FRA", 2020), ("BRA", 2020)]


def test_rules_apply_in_order_and_the_original_value_is_the_source_value():
    out = apply_adjustments([Cap("WB_PUBACC", "A-1", upper=110), Cap("WB_PUBACC", "B-1", upper=100)], ROWS[:1])
    assert out[0].value == 100.0
    assert dict(out[0].provenance) == {"source": "x", "adjusted_by": ["A-1", "B-1"], "original_value": 120.0}


def test_a_rule_touches_only_its_own_dataset_and_keeps_row_order():
    rows = (obs("USA", 2020, 150.0, dataset="OTHER"), *ROWS)
    out = apply_adjustments([Cap("WB_PUBACC", "PUBACC-9", upper=100)], rows)
    assert out[0] is rows[0] and [o.dataset_code for o in out] == ["OTHER", "WB_PUBACC", "WB_PUBACC", "WB_PUBACC"]


@dataclass(frozen=True)
class Misbehaving:
    dataset_code: str
    decision: str
    extra: Observation

    def adjust(self, rows):
        return (*rows, self.extra)


@pytest.mark.parametrize(
    "extra, message",
    [
        (obs("DEU", 2020, 1.0), "returned a row it was not given: WB_PUBACC DEU 2020"),
        (obs("USA", 2020, 1.0), "returned WB_PUBACC USA 2020 twice"),
        (obs("USA", 2020, 1.0, dataset="OTHER"), "returned a row it was not given: OTHER USA 2020"),
    ],
)
def test_a_rule_may_not_add_a_row_return_one_twice_or_return_another_dataset(extra, message):
    with pytest.raises(InvalidObservationError, match=message):
        apply_adjustments([Misbehaving("WB_PUBACC", "PUBACC-9", extra)], ROWS)


@pytest.mark.parametrize(
    "make, message",
    [
        (lambda: Cap("WB_PUBACC", "PUBACC-9"), "give a lower bound, an upper bound or both"),
        (lambda: Cap("WB_PUBACC", "PUBACC-9", lower=5, upper=1), "lower bound 5 is above upper bound 1"),
        (lambda: Cap("WB_PUBACC", "", upper=1), "decision must be a non-empty string"),
        (lambda: DropObservations("WB_PUBACC", "PUBACC-9", rows=()), "non-empty tuple of \\(country_code, year\\) pairs"),
    ],
)
def test_malformed_rules_are_refused(make, message):
    with pytest.raises(IndicatorDefinitionError, match=message):
        make()


# --- on an indicator definition ------------------------------------------------

PUBACC = registry.get("PUBACC")
PUPTCH = registry.get("PUPTCH")


def test_a_definition_refuses_a_rule_for_a_dataset_it_does_not_read():
    with pytest.raises(IndicatorDefinitionError, match="Cap adjusts WB_PUPTCH, which the indicator does not read"):
        dataclasses.replace(PUBACC, observation_adjustments=(Cap("WB_PUPTCH", "PUBACC-9", upper=1),))
    with pytest.raises(IndicatorDefinitionError, match="needs dataset_code, decision and adjust"):
        dataclasses.replace(PUBACC, observation_adjustments=("cap at 100",))


def test_adjusted_values_are_scored_and_shown_and_the_baseline_scores_the_source_values():
    capped = dataclasses.replace(PUBACC, observation_adjustments=(Cap("WB_PUBACC", "PUBACC-9", upper=90),))
    run = compute_indicator(capped, ROWS[:2])
    by_country = {s.country_code: s for s in run.scores}
    assert by_country["USA"].score == 0.9 and by_country["FRA"].score == 0.5
    inputs = scores_frame(run.scores, include_inputs=True).set_index("country_code")["inputs"]
    assert inputs["USA"][0]["value"] == 90.0 and inputs["USA"][0]["adjusted_by"] == ("PUBACC-9",)
    assert inputs["FRA"][0]["adjusted_by"] == ()
    assert capped.approved_changes == ("PUBACC-9",)
    assert capped.baseline() == PUBACC
    assert {s.country_code: s.score for s in compute_indicator(capped.baseline(), ROWS[:2]).scores}["USA"] == 1.0


def test_imputation_reads_the_adjusted_values_and_does_not_copy_the_original_value():
    rows = (obs("USA", 2010, 60.0, dataset="WB_PUPTCH"), obs("USA", 2012, 20.0, dataset="WB_PUPTCH"))
    capped = dataclasses.replace(PUPTCH, observation_adjustments=(Cap("WB_PUPTCH", "PUPTCH-9", upper=40),))
    run = compute_indicator(capped, rows)
    interpolated = next(s for s in run.imputed_scores if s.year == 2011)
    (anchor,) = interpolated.inputs
    assert anchor.value == 30.0  # midway between the capped 40 and 20, not the source 60
    assert anchor.provenance["adjusted_by"] == ["PUPTCH-9"] and "original_value" not in anchor.provenance


def test_a_replaced_imputation_is_listed_and_the_baseline_restores_the_previous_rule():
    new_rule = SeriesFillThenScore(PUBACC.observed_score, (2000, 2023))
    changed = dataclasses.replace(PUBACC, imputation=new_rule, replaced_imputation=ReplacedImputation("PUBACC-9", previous=None))
    assert changed.imputes and changed.approved_changes == ("PUBACC-9",)
    assert changed.baseline() == PUBACC and not changed.baseline().imputes
    assert len(compute_indicator(changed, (obs("USA", 2014, 50.0), obs("USA", 2017, 80.0))).imputed_scores) == 22


def test_a_replaced_imputation_must_record_a_real_change():
    with pytest.raises(IndicatorDefinitionError, match="neither the new nor the previous rule imputes anything"):
        dataclasses.replace(PUBACC, replaced_imputation=ReplacedImputation("PUBACC-9", previous=None))
    with pytest.raises(IndicatorDefinitionError, match="previous must be an ImputationStrategy or None"):
        ReplacedImputation("PUBACC-9", previous="series fill")


def test_no_registered_indicator_has_approved_changes_yet():
    """Remove this test when the first change is approved; the gate then checks its decision."""
    assert [code for code in registry.codes() if registry.get(code).approved_changes] == []
