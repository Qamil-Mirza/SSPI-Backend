"""The parity comparison itself: exact, and specific about what differs."""

import math

import pytest

from tests.golden.parity import REGRESSION_FIT_MAX_ULPS, assert_parity, fit_noise_ulps, within_fit_noise


def record(country, year, score, unit="Index"):
    return {"country_code": country, "year": year, "score": score, "unit": unit}


LEGACY = [record("AUT", 2020, 0.5), record("MYS", 2020, 0.25)]


def test_identical_records_pass():
    assert_parity("x", [dict(r) for r in LEGACY], LEGACY)
    assert_parity("empty", [], [])


def test_missing_and_extra_identities_are_named():
    with pytest.raises(AssertionError) as info:
        assert_parity("X scores", [record("AUT", 2020, 0.5), record("USA", 2020, 0.1)], LEGACY)
    message = str(info.value)
    assert "X scores" in message and "in legacy but not produced: [('MYS', 2020)]" in message and "produced but not in legacy: [('USA', 2020)]" in message


def test_a_one_ulp_difference_fails_and_names_the_field():
    drifted = [record("AUT", 2020, math.nextafter(0.5, 1.0)), record("MYS", 2020, 0.25)]
    with pytest.raises(AssertionError, match=r"\('AUT', 2020\) differs in \['score'\]"):
        assert_parity("x", drifted, LEGACY)


def test_unit_difference_fails():
    with pytest.raises(AssertionError, match=r"differs in \['unit'\]"):
        assert_parity("x", [record("AUT", 2020, 0.5, "INDEX"), record("MYS", 2020, 0.25)], LEGACY)


def test_order_and_duplicates_fail():
    with pytest.raises(AssertionError, match="different order"):
        assert_parity("x", list(reversed(LEGACY)), LEGACY)
    with pytest.raises(AssertionError, match="duplicate"):
        assert_parity("x", LEGACY + [LEGACY[0]], LEGACY)


# --- regression fits: the one place a tolerance applies (parity.py) ---------------------------


def steps(value, n):
    for _ in range(abs(n)):
        value = math.nextafter(value, math.inf if n > 0 else -math.inf)
    return value


def predicted(score, value, lower=70, upper=20):
    return {"country_code": "SGP", "year": 2024, "score": score, "value": value, "unit": "Coefficient", "lower_goalpost": lower, "upper_goalpost": upper}


def test_fit_noise_is_counted_in_units_in_the_last_place():
    assert fit_noise_ulps(0.5, 0.5) == 0 and fit_noise_ulps(steps(0.5, 2), 0.5) == 2
    assert fit_noise_ulps(steps(0.6, -3), 0.6) == 3 and REGRESSION_FIT_MAX_ULPS == 4


def test_fit_noise_passes_and_anything_larger_fails():
    assert within_fit_noise(steps(0.6319038133391379, 4), 0.6319038133391379)
    assert not within_fit_noise(steps(0.6319038133391379, 5), 0.6319038133391379)
    assert not within_fit_noise(0.6319038133391379 * (1 + 1e-12), 0.6319038133391379)  # far below any change of goalpost or feature


def test_fit_noise_parity_tolerates_only_score_and_implied_value():
    score = 0.4
    legacy = [predicted(score, (20 - 70) * score + 70)]
    noisy = steps(score, 2)
    assert_parity("x", [predicted(noisy, (20 - 70) * noisy + 70)], legacy, fit_noise=True)
    with pytest.raises(AssertionError, match="legacy parity broken"):
        assert_parity("x", [predicted(noisy, (20 - 70) * noisy + 70)], legacy)  # off by default
    with pytest.raises(AssertionError, match="differs in"):
        assert_parity("x", [predicted(noisy, (20 - 70) * noisy + 70, lower=60)], legacy, fit_noise=True)  # a goalpost is exact
    with pytest.raises(AssertionError, match="differs in"):
        assert_parity("x", [dict(predicted(noisy, (20 - 70) * noisy + 70), unit="%")], legacy, fit_noise=True)
    with pytest.raises(AssertionError, match="differs in"):
        assert_parity("x", [predicted(steps(score, 5), (20 - 70) * steps(score, 5) + 70)], legacy, fit_noise=True)
