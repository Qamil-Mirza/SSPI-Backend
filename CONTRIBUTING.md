# Contributing

This repository computes the SSPI exactly as the legacy SSPI and its
production site (sspi.world) do, and lets the team change that methodology
on purpose, one approved decision at a time. This page is the how-to for the
changes research assistants make most often: an outlier rule, an imputation
rule, and a fix to a data source.

## The one rule: scores change only through an approved decision

- The migrated methodology is the **baseline**. The test suite checks it
  against legacy and production output exactly, to the last digit.
- A change on top of it is declared in the indicator's own module and cites
  the decision that approved it: an entry in
  [`docs/methodology-conflicts.md`](docs/methodology-conflicts.md) with
  `Status: resolved`.
- The parity tests keep running the baseline (`registry.baseline`), so an
  approved change never breaks them. The gate test fails instead if the
  decision it cites is missing or unresolved.

So a change has two parts, usually in one pull request: the decision entry,
and the code.

## Get set up

```bash
scripts/setup.sh                  # see the README's Quick setup
source .venv/bin/activate
python -m pytest -q               # about a minute; must pass before you start
```

Work on a branch and open a pull request. GitHub Actions runs the whole
suite, including the PostgreSQL tests, on every pull request; it must be
green before anything is merged. To run the database tests locally too, set
`SSPI_TEST_DATABASE_URL` ([setup guide](docs/setup.md#optional-running-the-test-suite)).

## Where things live

| To change | Edit |
|---|---|
| An indicator's formula, goalposts, imputation or outlier rules | `src/sspi/indicators/<code>.py`, one module per indicator |
| Kinds of outlier rule (caps, dropped rows, ...) | `src/sspi/adjustments.py` |
| Kinds of imputation rule | `src/sspi/indicators/strategy.py` (whole procedures) and `src/sspi/imputation.py` (extrapolation, interpolation, reference-class means) |
| Fetching and cleaning a source | `src/sspi/ingestion/<source>.py`, plus the `SOURCES` table in `src/sspi/ingestion/runner.py` |
| Category, pillar and SSPI averaging | `src/sspi/aggregation.py` |
| Names, descriptions, goalposts and dataset definitions | `src/sspi/metadata/data/`, generated from legacy; record changes as `edits` in `src/sspi/metadata/data/PROVENANCE.yaml` |
| The record of every methodology question and decision | `docs/methodology-conflicts.md` |

## Step 1, for every change: record the decision

1. Search [`docs/methodology-conflicts.md`](docs/methodology-conflicts.md)
   for the indicator code. If an entry already asks your question (PUPTCH-1,
   for example, asks whether to stop carrying 1987 values to 2023), resolve
   that entry. Otherwise add a new one, `CODE-n` with the next free number,
   from the template at the bottom of the file. A new entry also needs a row
   in the index table at the top of that file, and its ID added to the
   indicator's row in [`docs/indicator-migration.md`](docs/indicator-migration.md)
   (the last column lists each indicator's entries).
2. Write the decision into the entry: `Status: resolved`, a
   `Resolution evidence:` section (who decided, when, and where it is
   recorded), and the indicator's module, such as
   `src/sspi/indicators/puptch.py`, under `Relevant new-backend files:`. Set
   the same status in the index table row.
3. Check it: `python -m pytest -q tests/golden/test_migration_gate.py`.

## Add an outlier rule

Outlier rules change a dataset's values before the indicator scores them.
They live on the indicator's definition as `observation_adjustments`. Say
decision PUPTCH-2 caps pupil–teacher ratios at 80 (an illustration, not a
real decision). The whole code change is one line, the last one, in
`src/sspi/indicators/puptch.py`:

```python
from sspi.adjustments import Cap
from sspi.indicators import IndicatorDefinition
from sspi.indicators.puptch import LOWER_GOALPOST, SERIES_FILL_YEARS, UNIT, UPPER_GOALPOST, score_puptch
from sspi.indicators.strategy import SeriesFillThenScore

DEFINITION = IndicatorDefinition(
    code="PUPTCH",
    observed_score=score_puptch,
    imputation=SeriesFillThenScore(score_puptch, SERIES_FILL_YEARS),
    unit=UNIT,
    goalposts=(LOWER_GOALPOST, UPPER_GOALPOST),
    observation_adjustments=(Cap("WB_PUPTCH", decision="PUPTCH-2", upper=80),),
)
```

What then happens:

- `sspi.run("PUPTCH")` scores the capped values, and imputation starts from
  them too. The stored observations are not changed:
  `query(datasets=["WB_PUPTCH"])` still returns what the source published.
- `query(indicators=["PUPTCH"], include_inputs=True)` shows
  `adjusted_by: ("PUPTCH-2",)` on every capped input, and the stored inputs
  keep the source value as `original_value`.
- The parity tests still run PUPTCH without the cap, and the gate checks that
  PUPTCH-2 is resolved.

Rules you can use today, all in `src/sspi/adjustments.py`:

| Rule | Does |
|---|---|
| `Cap(dataset, decision, lower=..., upper=...)` | clamps values to the bounds; either bound can be left out |
| `DropObservations(dataset, decision, rows=(("USA", 2010), ...))` | leaves out named country-years; imputation may fill them like any gap |

Rules run in the order listed, and several can be listed.

### A new kind of outlier rule

Add a small class to `src/sspi/adjustments.py`, beside `Cap`. It needs
`dataset_code`, `decision` and `adjust(rows)`. `rows` holds every
observation of the dataset, all countries and years, so a rule can compare
countries. Return the rows with their new values; marking them as adjusted is
done for you. For example, capping each year at three times that year's
median:

```python
import dataclasses
import statistics
from collections import defaultdict
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CapAtMultipleOfMedian:
    """Cap each year's values at ``factor`` times that year's median across countries."""

    dataset_code: str
    decision: str
    factor: float

    def adjust(self, rows):
        values_by_year = defaultdict(list)
        for o in rows:
            values_by_year[o.year].append(o.value)
        limit = {year: self.factor * statistics.median(values) for year, values in values_by_year.items()}
        return tuple(dataclasses.replace(o, value=min(o.value, limit[o.year])) for o in rows)
```

Test it on a few rows you can check by hand, in
`tests/unit/test_adjustments.py`:

```python
from sspi.adjustments import apply_adjustments
from sspi.scoring import Observation

rows = [Observation("WB_PUPTCH", country, 2020, value, "Ratio") for country, value in [("AAA", 10.0), ("BBB", 20.0), ("CCC", 200.0)]]
capped = apply_adjustments([CapAtMultipleOfMedian("WB_PUPTCH", "PUPTCH-2", factor=3)], rows)
assert [o.value for o in capped] == [10.0, 20.0, 60.0]
assert capped[2].provenance["adjusted_by"] == ["PUPTCH-2"] and capped[2].provenance["original_value"] == 200.0
```

## Add or change an imputation rule

An indicator's imputation is one **strategy** object, set as `imputation=`
on its definition. Most indicators use one of these, from
`src/sspi/indicators/strategy.py`:

| Strategy | Fills missing years by |
|---|---|
| `SeriesFillThenScore` | carrying each country's series forward and backward and interpolating gaps, then scoring (PUPTCH, EMPLOY, ...) |
| `ImputeInputsThenScore` | the same on each input dataset, plus a reference-class mean for countries with no data (BIODIV's pinned route) |
| `ConstantFillInputsThenScore` | a fixed value for missing countries, then series fill (ALTNRG) |
| `SeriesFillInputsThenScore`, `ExtrapolateInputsForwardThenScore` | fills on the inputs, with variations described in each class |
| `ExtrapolateScores` | carrying scores, not inputs (DEFRST's legacy route) |

If an existing strategy with different settings does what the decision says,
use it. Otherwise write a new one in `src/sspi/indicators/strategy.py`. A
strategy has three members: `auxiliary_datasets` (extra datasets it reads,
usually `()`), `recipient_group` (a country group it needs, or `None`), and
`impute(context)`, which returns an `IndicatorImputationResult` of imputed
scores and still-unscored groups. `context` holds the observations, the
observed scores and the group's members. Every score you return must be
marked imputed (an imputed input, or `imputed: True` in its provenance), and
none may be for a country-year that already has an observed score; the
runner refuses both.

Then, in the indicator's module, set the new rule as `imputation=` and keep
the one it replaces in `replaced_imputation=`, with the decision. Say the
team resolves PUPTCH-1 by carrying a value at most five years:

```python
from sspi.indicators import ReplacedImputation
from sspi.indicators.strategy import IndicatorImputationResult


@dataclass(frozen=True, slots=True)
class LimitImputationDistance:
    """Another strategy's imputed scores, without those that copy or interpolate an observation more than ``max_years`` away."""

    inner: object
    max_years: int

    @property
    def auxiliary_datasets(self):
        return self.inner.auxiliary_datasets

    @property
    def recipient_group(self):
        return self.inner.recipient_group

    def impute(self, context):
        result = self.inner.impute(context)
        kept = tuple(s for s in result.imputed_scores if all(o.provenance.get("imputation_distance", 0) <= self.max_years for o in s.inputs))
        return IndicatorImputationResult(kept, result.unscored)


previous = SeriesFillThenScore(score_puptch, SERIES_FILL_YEARS)
DEFINITION = IndicatorDefinition(
    code="PUPTCH",
    observed_score=score_puptch,
    imputation=LimitImputationDistance(previous, max_years=5),
    replaced_imputation=ReplacedImputation(decision="PUPTCH-1", previous=previous),
    unit=UNIT,
    goalposts=(LOWER_GOALPOST, UPPER_GOALPOST),
)
```

Check it on rows you can follow by hand, in a test under `tests/unit/`:

```python
from sspi.indicators import compute_indicator

rows = [Observation("WB_PUPTCH", "VEN", 1987, 35.0, "Ratio"), Observation("WB_PUPTCH", "FRA", 2016, 20.0, "Ratio")]
run = compute_indicator(DEFINITION, rows)
assert sorted(s.year for s in run.imputed_scores if s.country_code == "FRA") == [*range(2011, 2016), *range(2017, 2022)]
assert sorted(s.year for s in run.imputed_scores if s.country_code == "VEN") == [1988, 1989, 1990, 1991, 1992]
assert DEFINITION.baseline().imputation is previous  # what the parity tests keep checking
```

An indicator that imputed nothing before gets `previous=None`.

## Fix a data source

Each source has one module in `src/sspi/ingestion/` that fetches it and
turns its rows into observations, and one entry in the `SOURCES` table in
`src/sspi/ingestion/runner.py`. Sources move and change format; the usual
fix is in that module. The tests run it on committed snapshots of the
source under `tests/fixtures/`, so they never touch the network. To check
the live source as well:

```bash
SSPI_LIVE_SOURCE_TESTS=1 python -m pytest -q -m live
```

A fix that changes which values are stored (a country-name mapping, a unit,
a different file) is a source correction, and needs a decision like any
other change. Past examples are listed in `APPROVED_SOURCE_CORRECTIONS` in
`tests/golden/parity.py`, each with the entry that approved it.

**A dataset or indicator the legacy SSPI never had** cannot be added yet.
The test gate requires legacy evidence for every dataset and indicator, and
the metadata files are generated from legacy. How new sources should be
approved and tested is an open decision for the maintainers; ask before
starting one.

## Before you open a pull request

- [ ] The decision entry is resolved, with evidence, and names the module you changed.
- [ ] Your change has a test on a few hand-checked rows.
- [ ] `python -m pytest -q` passes.
- [ ] The pull request description names the decision (for example PUPTCH-2) and says which scores change.
