# `SSPI` reference

Everything a researcher does with this package goes through one object:

```python
from sspi import SSPI

sspi = SSPI()
```

This page lists every method and property of that object: what it does, its
arguments, what it returns, what it raises, and an example. For the ideas
behind the calls (the four stages of data, what each indicator measures,
what can be run today) read the [researcher guide](researcher-guide.md)
first. For a worked analysis see the
[sensitivity analysis notebook](../notebooks/sensitivity_analysis.ipynb).

**On this page:**
[At a glance](#at-a-glance) ·
[Creating and closing](#creating-and-closing) ·
[Reading data](#reading-data) ·
[Changing what is stored](#changing-what-is-stored) ·
[Looking things up](#looking-things-up) ·
[What the methods return](#what-the-methods-return) ·
[Errors and warnings](#errors-and-warnings) ·
[Recipes](#recipes) ·
[Beyond the `SSPI` class](#beyond-the-sspi-class)

---

## At a glance

| Method or property | What it does | Needs the database | Changes stored data |
|---|---|---|---|
| [`SSPI(...)`](#sspidatabasenone--env_file) | creates the entry point | no | no |
| [`close()`](#close) | releases the database connection | no | no |
| [`database`](#database-and-owns_database) | the underlying database | yes | no |
| [`owns_database`](#database-and-owns_database) | whether `close()` disposes it | no | no |
| [`query(...)`](#query) | observations, indicator scores or category/pillar/SSPI scores as a DataFrame | yes | no |
| [`ingest(...)`](#ingest) | refreshes datasets from their sources | yes | observations |
| [`run(...)`](#run) | recomputes one indicator's scores | yes | that indicator's scores |
| [`aggregate()`](#aggregate) | recomputes every category, pillar and SSPI score | yes | all category, pillar and SSPI scores |
| [`indicator(code)`](#indicator) | an indicator's definition | no | no |
| [`dataset(code)`](#dataset) | a dataset's definition and source | no | no |
| [`item(code)`](#item) | the SSPI root, a pillar or a category | no | no |
| [`country(code)`](#country) | a country's name and groups | no | no |
| [`country_group(code)`](#country_group) | a group's members | no | no |
| [`executable_indicators()`](#executable_indicators) | the indicators `run()` can compute | no | no |
| [`metadata`](#metadata) | the full methodology catalog | no | no |
| [`countries`](#countries) | the full country catalog | no | no |

The rule behind the table: **`query()` only reads.** Stored data changes
only when you call `ingest()`, `run()` or `aggregate()`, and none of them
calls another for you.

---

## Creating and closing

### `SSPI(database=None, *, env_file=...)`

Creates the entry point. It is cheap: it opens no connection and reads no
configuration until the first call that needs the database, so the lookup
methods work with no database at all.

| Argument | Meaning |
|---|---|
| `database=None` | use `DATABASE_URL` from the environment, then from the project's `.env` file |
| `database="postgresql+psycopg://user:pass@host:5432/db"` | use this URL |
| `database=Database(...)` | use an existing `sspi.db.Database`; yours to dispose, never closed by `SSPI` |
| `env_file=None` | do not read `.env` at all (only the environment) |
| `env_file="path/.env"` | read this file instead of the project's `.env` |

```python
sspi = SSPI()
sspi = SSPI(database="postgresql+psycopg://user:pass@localhost:5432/sspi")
```

Raises `DatabaseConfigurationError` at the first call that needs a database
if none is configured, not when the object is created.

### `close()`

Releases the connection pool if this object created it. Safe to call twice.
In a notebook you can skip it; the connection goes when the kernel stops. In
a script, prefer the `with` form, which closes on exit:

```python
with SSPI() as sspi:
    df = sspi.query(indicators=["BIODIV"])
```

After `close()`, any call that needs the database raises `RuntimeError`.

### `database` and `owns_database`

`sspi.database` is the `sspi.db.Database` behind the object, resolved from
configuration on first access. `sspi.owns_database` is `True` when the object
created it (and `close()` will dispose it), `False` when you passed one in.
You rarely need either; they exist for tests and scripts that share one
connection pool.

---

## Reading data

### `query()`

```python
sspi.query(*, datasets=None, indicators=None, items=None,
           countries=None, years=None,
           include_provenance=False, include_inputs=False) -> pandas.DataFrame
```

Reads what is stored and returns a tidy DataFrame: one row per code, country
and year, sorted by code, then country, then year. It never fetches, imputes
or computes.

| Argument | Meaning |
|---|---|
| `datasets=[...]` | canonical observations of these datasets |
| `indicators=[...]` | indicator scores |
| `items=[...]` | category, pillar and SSPI scores (codes such as `"SSPI"`, `"SUS"`, `"ECO"`) |
| `countries=[...]` | ISO3 codes; `None` means every country |
| `years=(2000, 2023)` | inclusive range; `None` means every year |
| `include_provenance=True` | datasets and indicators: adds a `provenance` column (a dict per row) |
| `include_inputs=True` | indicators and items: adds an `inputs` column (see below) |

Pass **exactly one** of `datasets`, `indicators` or `items`.

**Columns.** The column names and types are the same whether or not any row
matches, so an empty result still has them.

| Query | Columns |
|---|---|
| `datasets=` | `dataset_code`, `country_code`, `year`, `value`, `unit` |
| `indicators=` | `indicator_code`, `country_code`, `year`, `score`, `unit`, `imputed` |
| `items=` | `item_code`, `item_type`, `country_code`, `year`, `score`, `imputed` |

- `imputed` on an indicator row is true when the score itself was imputed or
  any value it was computed from was. On an item row it is true when any
  indicator score underneath, for that country and year, is imputed.
- `inputs` on an indicator row is a tuple of small dicts, one per value the
  score was computed from: `dataset_code`, `value`, `unit`, `imputed`,
  `imputation_method`, `adjusted_by`. `adjusted_by` names the approved
  decisions (outlier rules) that changed the value before scoring, and is
  `()` for an unchanged value; see [CONTRIBUTING](../CONTRIBUTING.md#add-an-outlier-rule).
- `inputs` on an item row is a dict: `children` (the codes actually averaged)
  and `imputed_indicators` (the imputed indicators underneath).
- `provenance` on an observation records where the value came from (source
  identifiers, flags); on an indicator score it records how the score itself
  was derived (`{}` for a score computed directly by the formula).

```python
sspi.query(indicators=["BIODIV", "REDLST"], countries=["MYS", "AUT"], years=(2000, 2023))
sspi.query(datasets=["UNSDG_MARINE"], include_provenance=True)
sspi.query(items=["SSPI", "SUS", "MS", "PG"], countries=["USA"], years=(2023, 2023))
sspi.query(indicators=["BIODIV"], countries=sspi.country_group("SSPI67").members)
```

**Raises**, always before reading anything:

- `InvalidQueryError` for both or none of `datasets`/`indicators`/`items`,
  an empty list (an empty list is an error, not "everything"), a bare string
  where a list is expected, a malformed country code or year range, or an
  option that does not apply to the query kind;
- `UnknownCodeError` for a code that is not in the catalog. Any catalog code
  can be queried, even one never computed: you get an empty frame.

**Warns** `StaleAggregationWarning` on an `items=` query when indicator scores
were written after the last `aggregate()`.

---

## Changing what is stored

The three calls run in this order, and each one only does its own step:

```python
sspi.ingest(["UNSDG_MARINE", "UNSDG_TERRST", "UNSDG_FRSHWT"])   # 1. fresh observations
sspi.run("BIODIV")                                               # 2. BIODIV scores from them
sspi.aggregate()                                                 # 3. category, pillar and SSPI scores
```

After `ingest()` the indicator scores reflect the old observations until you
`run()`; after `run()` the category, pillar and SSPI scores reflect the old
indicator scores until you `aggregate()` (an `items=` query warns you).

### `ingest()`

```python
sspi.ingest(datasets, *, client=None) -> IngestionRun
```

Fetches each dataset from its source, converts it to canonical observations
(one value per dataset, country and year) and replaces the stored series.
Needs internet access.

| Argument | Meaning |
|---|---|
| `datasets` | one code, or a list or tuple of codes; order is kept |
| `client` | for tests: a source client to use instead of the network |

- After it succeeds, each stored series equals the newly fetched one exactly;
  rows the source no longer reports are gone.
- Datasets that share a source request are fetched once.
- Everything is fetched and converted before anything is written; if one
  dataset fails, none is written.
- Scores are not recomputed. Call `run()` next.

```python
result = sspi.ingest(["UNSDG_TERRST", "UNSDG_FRSHWT"])
result.counts            # {'UNSDG_TERRST': 104, 'UNSDG_FRSHWT': 104}
result.source_fetches    # ('15.1.2',)  one request served both
```

**Raises** `UnknownCodeError` (no such dataset), `NotIngestibleError` (known,
no ingestion path yet), `SourceUnavailableError` (its source can no longer be
fetched) or `IngestionRequestError` (empty, duplicated or not strings) before
any network or database use; `SourceRequestError`, `SourceResponseError`,
`NormalizationError` or `DuplicateObservationError` if the source fails or
answers with something unusable.

Returns an [`IngestionRun`](#ingestionrun).

### `run()`

```python
sspi.run(indicator_code) -> IndicatorRun
```

Reads the observations stored for the indicator's datasets, imputes where
its legacy rules impute, scores every country and year it can, and replaces
the indicator's whole score set in one step. Imputed observations live only
inside the stored scores (`include_inputs=True` shows them); they are never
written as observations.

```python
result = sspi.run("BIODIV")
len(result.observed_scores), len(result.imputed_scores), result.written
result.unscored[:3]      # country-years that could not be scored, with the reason
```

- A country-year missing one of the indicator's datasets (after imputation)
  is not scored and not stored; it is listed in `result.unscored`.
- An indicator whose imputation reads another indicator's scores (GINIPT
  reads ISHRAT) never runs that indicator for you.
- If anything fails, the previous scores stay as they were.

**Raises** `UnknownCodeError` (no executable definition: see
[`executable_indicators()`](#executable_indicators)),
`ScoreDependencyError` (run the indicator it depends on first),
`ImputationError` (a legacy imputation rule conflicts with today's source
data; the message names the methodology question) or
`IndicatorDefinitionError` (the definition and the metadata disagree).

Returns an [`IndicatorRun`](#indicatorrun).

### `aggregate()`

```python
sspi.aggregate() -> AggregationRun
```

Computes every category, pillar and SSPI score from the indicator scores
currently stored, and replaces all stored category, pillar and SSPI scores in
one step. It follows the legacy methodology exactly:

- an indicator counts only if **every** SSPI67 country has a score, observed
  or imputed, for **every** year 2000–2023; one gap leaves it out for every
  country ([AGG-1](methodology-conflicts.md));
- a category is the unweighted mean of its counting indicators, a pillar the
  mean of its categories, the SSPI the mean of its pillars; a category with
  no counting indicator is dropped and its pillar averages the rest;
- only SSPI67 and 2000–2023 are aggregated ([AGG-2](methodology-conflicts.md)).

```python
run = sspi.aggregate()
print(run.report())
# 30096 scores written (1584 SSPI, 4752 Pillar, 23760 Category) for 66 countries, 2000-2023
# 33 indicators included: BIODIV, REDLST, NITROG, ...
# 24 indicators excluded:
#   CHMPOL: 1540 country-years without a score, first ARE 2000
#   ...
```

Read `run.report()` after changing an indicator or its imputation: it is the
quickest way to see whether the change made an indicator count, or stop
counting.

**Raises** `AggregationError` if a counting indicator has a missing (NULL)
score; nothing is written and the previous scores stay.

Returns an [`AggregationRun`](#aggregationrun).

---

## Looking things up

None of these needs a database.

### `indicator()`

```python
sspi.indicator("BIODIV")
# IndicatorMetadata(code='BIODIV', name='Biodiversity Protection', pillar_code='SUS', category_code='ECO',
#                   dataset_codes=('UNSDG_MARINE', 'UNSDG_TERRST', 'UNSDG_FRSHWT'), ...)
```

Any of the 57 indicators in the methodology, executable or not. Raises
`UnknownCodeError` for any other code. Fields:
[`IndicatorMetadata`](#metadata-records).

### `dataset()`

```python
d = sspi.dataset("UNSDG_MARINE")
d.name, d.unit                 # ('Marine Areas Protected', 'PERCENT')
d.source.organization_code     # 'UNSDG'
d.source.query_code            # '14.5.1'
```

A `DatasetMetadata`, or an `UnresolvedDataset` for the two datasets an
indicator lists but nobody ever defined (`IMF_FSTABL`, `WB_RAILNT`). Raises
`UnknownCodeError` for any other code.

### `item()`

```python
sspi.item("ECO")
# ItemMetadata(code='ECO', item_type='Category', name='Ecosystem', children=('BIODIV', 'REDLST'), ...)
sspi.item("SSPI").children     # ('SUS', 'MS', 'PG')
```

The SSPI root, a pillar or a category. `children` are in methodology order,
which is the order the aggregation adds scores in. Raises `UnknownCodeError`
for an indicator code or anything else.

### `country()`

```python
sspi.country("MYS")            # Country(code='MYS', name='Malaysia', groups=('SSPIExtended', 'SSPI67'))
```

### `country_group()`

```python
sspi.country_group("SSPI67").members    # 66 ISO3 codes: ('ARG', 'AUS', 'AUT', 'BEL', 'BRA', ...)
```

Groups: `SSPI49`, `SSPIExtended`, `SSPI67`, `G20`, `OECD`, `BRICS`, `EU28`,
`NonSSPI`. `SSPI67` has 66 members, as in the legacy SSPI.

### `executable_indicators()`

```python
sspi.executable_indicators()   # ('BIODIV', 'REDLST', 'CHMPOL', 'WATMAN', 'NITROG', 'DEFRST', ...)  45 codes
```

The codes `run()` accepts, in registration order. The
[researcher guide](researcher-guide.md#v1-support) says which of them can run
on today's sources and which stop on a methodology question.

### `metadata`

The whole methodology catalog (`sspi.metadata.MetadataCatalog`), loaded once
on first use. Beyond the shortcuts above:

| Method | Returns |
|---|---|
| `indicators()` | all 57 `IndicatorMetadata`, sorted by code |
| `datasets()` | every defined `DatasetMetadata`, sorted by code |
| `unresolved_datasets()` | the `UnresolvedDataset` entries |
| `dataset_dependencies(indicator_code)` | the datasets an indicator reads, in declared order |
| `indicators_using(dataset_code)` | the indicators that read a dataset |
| `hierarchy()` | the root, pillars and categories as `ItemMetadata`, in methodology order |

```python
[i.code for i in sspi.metadata.indicators_using("WB_POPULN")]      # ['BEEFMK', 'FORAID', 'GTRANS']
[d.code for d in sspi.metadata.dataset_dependencies("GTRANS")]    # ['IEA_TCO2EM', 'WB_POPULN']
```

### `countries`

The whole country catalog (`sspi.metadata.CountryCatalog`):

| Method | Returns |
|---|---|
| `group(code)` | one `CountryGroup` |
| `groups()` | all eight groups, in legacy order |
| `country(code)` | one `Country` |
| `countries()` | every country in any group |
| `groups_for(country_code)` | the codes of the groups a country belongs to |

---

## What the methods return

### `IngestionRun`

Returned by `ingest()`.

| Field | Meaning |
|---|---|
| `datasets` | the codes requested, in order |
| `per_dataset` | one `DatasetIngestion` per code: `dataset_code`, `source_query`, `observations_written`, `skipped_areas` (source areas with no ISO3 code, such as regional aggregates), `missing_values` (empty source values dropped) |
| `source_fetches` | the distinct source requests made |
| `observations_written` | total rows written |
| `counts` | `{dataset_code: rows written}` |

### `IndicatorRun`

Returned by `run()`.

| Field | Meaning |
|---|---|
| `indicator_code` | the indicator |
| `observed_scores` | scores computed from source observations only |
| `imputed_scores` | scores that rest on imputation |
| `scores` | both, observed first |
| `unscored` | `UnscoredGroup`s: `country_code`, `year`, `reason` (`missing_datasets` or `non_numeric_computed_value`), `details` (the dataset codes involved) |
| `written` | rows stored |

Each score is an `IndicatorScore`: `indicator_code`, `country_code`, `year`,
`score`, `unit`, `inputs` (the observations it was computed from, imputed ones
flagged in their provenance), `computed` (derived values), `provenance` (how
the score itself was derived).

### `AggregationRun`

Returned by `aggregate()`.

| Field | Meaning |
|---|---|
| `included` | the indicators that counted, in methodology order |
| `excluded` | an `Exclusion` per other indicator: `indicator_code`, `missing_cells` (country-years without a score), `first_missing` (`(country, year)`), `reason` (a sentence) |
| `scores_written` | rows stored |
| `by_type` | `{"SSPI": n, "Pillar": n, "Category": n}` |
| `countries`, `years` | what was aggregated (SSPI67, `(2000, 2023)`) |
| `report()` | all of the above as readable text |

### Metadata records

All are read-only.

| Record | Fields |
|---|---|
| `IndicatorMetadata` | `code`, `name`, `pillar_code`, `category_code`, `description`, `dataset_codes`, `policy`, `footnote`, `lower_goalpost`, `upper_goalpost`, `score_function` (the methodology's formula text; descriptive, never executed) |
| `DatasetMetadata` | `code`, `name`, `dataset_type`, `source`, `description`, `unit`, `organization_code` |
| `SourceMetadata` | `organization_code`, `query_code`, `organization_series_code`, `dimensions`, `organization_name`, `base_url`, `format`, `note`, `published_unit`, `value_multiplier` |
| `UnresolvedDataset` | `code`, `note` |
| `ItemMetadata` | `code`, `item_type` (`SSPI`, `Pillar` or `Category`), `name`, `children`, `description`, `short_description` |
| `Country` | `code`, `name`, `groups` |
| `CountryGroup` | `code`, `members` |

---

## Errors and warnings

Every error comes from `sspi.errors` and derives from `SSPIError`, so
`except SSPIError` catches them all; `except IngestionError` catches every
failure of `ingest()`.

| Error | Raised by | When | What to do |
|---|---|---|---|
| `InvalidQueryError` | `query()` | malformed arguments | fix the call; the message says what is wrong |
| `UnknownCodeError` | lookups, `query()`, `ingest()`, `run()` | a code the catalog (or the runnable list) does not have | check the spelling; `executable_indicators()` for `run()` |
| `DatabaseConfigurationError` | the first call that needs the database | no `DATABASE_URL` | see [setup](setup.md) |
| `IngestionRequestError` | `ingest()` | empty, duplicated or non-string codes | fix the request |
| `NotIngestibleError` | `ingest()` | the dataset has no ingestion path yet | see the researcher guide's V1 support |
| `SourceUnavailableError` | `ingest()` | the source can no longer be fetched | none today; the data cannot be refreshed |
| `SourceRequestError` | `ingest()` | the source could not be reached or returned an error | retry later; check the network |
| `SourceResponseError` | `ingest()` | the source answered with something unusable | the source changed; report it |
| `NormalizationError` | `ingest()` | a source row cannot become an observation | the source changed; report it |
| `DuplicateObservationError` | `ingest()` | two source rows for one dataset, country and year | the source changed; report it |
| `InvalidObservationError` | `run()` | an observation breaks a scoring invariant | stored data was altered outside the package |
| `ImputationError` | `run()` | a legacy imputation rule conflicts with the data | read the methodology question the message names |
| `ScoreDependencyError` | `run()` | the indicator needs another indicator's scores | `run()` that indicator first |
| `IndicatorDefinitionError` | `run()` | the executable definition and the metadata disagree | a code or metadata edit is incomplete |
| `InvalidScoreError` | `run()` | a score cannot be stored (not a number in [0, 1]) | the score function is wrong |
| `ScoreIntegrityError` | `query(indicators=...)` | a stored score's imputed flag contradicts its inputs | the row was altered outside the package |
| `AggregationError` | `aggregate()` | a counting indicator has a NULL score | rerun that indicator |
| `MetadataError` | any metadata lookup | the YAML metadata is malformed (all problems listed) | fix the files it names |

| Warning | When | What to do |
|---|---|---|
| `StaleAggregationWarning` | `query(items=...)` after indicator scores changed | `sspi.aggregate()` |

---

## Recipes

**One indicator as a country-by-year table:**

```python
df = sspi.query(indicators=["BIODIV"], countries=sspi.country_group("SSPI67").members, years=(2000, 2023))
wide = df.pivot(index="country_code", columns="year", values="score")
```

**The three pillars and the SSPI side by side for one year:**

```python
df = sspi.query(items=["SSPI", "SUS", "MS", "PG"], years=(2023, 2023))
df.pivot(index="country_code", columns="item_code", values="score").sort_values("SSPI", ascending=False)
```

**Only observed scores:**

```python
df = sspi.query(indicators=["BIODIV"])
observed = df[~df["imputed"]]
```

**What was a score computed from:**

```python
df = sspi.query(indicators=["BIODIV"], countries=["AUT"], years=(2020, 2020), include_inputs=True)
df.loc[0, "inputs"]   # one dict per dataset value, imputed ones flagged
```

**Refresh one indicator end to end:**

```python
codes = sspi.indicator("BIODIV").dataset_codes
sspi.ingest(list(codes))
sspi.run("BIODIV")
print(sspi.aggregate().report())
```

**Everything a dataset feeds:**

```python
[i.code for i in sspi.metadata.indicators_using("WB_POPULN")]
```

**Why an indicator is missing from its category:**

```python
run = sspi.aggregate()
[e.reason for e in run.excluded if e.indicator_code == "CHMPOL"]
```

---

## Beyond the `SSPI` class

For methodology work (trying another goalpost, rule or weighting without
changing anything stored) two pure functions are useful directly; the
[sensitivity analysis notebook](../notebooks/sensitivity_analysis.ipynb)
uses both:

| Function | What it does |
|---|---|
| `sspi.scoring.goalpost(value, lower, upper)` | an indicator score: the value's position between the goalposts, clamped to [0, 1]; `lower > upper` means less is better |
| `sspi.aggregation.aggregate(hierarchy, cells, countries=...)` | the official category, pillar and SSPI scores for a list of `sspi.aggregation.ScoreCell`, without the database |

Open methodology questions, and the legacy behaviour each part of the code
preserves, are in [methodology conflicts](methodology-conflicts.md).
