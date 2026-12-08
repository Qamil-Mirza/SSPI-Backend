"""Researcher-facing entry point: ``from sspi import SSPI``.

``SSPI`` sits above the components already built and adds no domain logic:

* :meth:`SSPI.query` reads persisted observations or indicator scores through
  the repository and returns a tidy pandas DataFrame. It is read-only: it
  never runs an indicator, imputes, ingests or writes.
* :meth:`SSPI.ingest` refreshes canonical datasets from their source via
  ``sspi.ingestion.runner.ingest_datasets``. It replaces observation rows
  only and never recomputes scores.
* :meth:`SSPI.run` executes one registered indicator via
  ``sspi.indicators.run_indicator`` and persists its scores. Computation is
  always explicit, so scores may be stale after an ingest until ``run``.
* :meth:`SSPI.aggregate` computes category, pillar and SSPI scores from the
  stored indicator scores via ``sspi.aggregation_runner.run_aggregation``;
  ``query(items=...)`` reads them and warns when they are stale.
* The metadata lookups delegate to ``MetadataCatalog`` and ``CountryCatalog``.

Everything is lazy: constructing ``SSPI()`` opens no connection, reads no
configuration and loads no catalog. The database is resolved on the first
call that needs one, from an injected ``Database``, a URL, or the standard
configuration (``DATABASE_URL``, then the project-root ``.env``), and a
missing configuration raises ``DatabaseConfigurationError`` at that call.

Ownership is explicit: a database the facade created (from nothing or from a
URL) is disposed by :meth:`SSPI.close`; an injected ``Database`` is the
caller's and is never disposed. No session outlives a single call.

pandas lives here and only here; scoring, imputation and the repository keep
working on domain objects.
"""

from __future__ import annotations

import re
import warnings
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from sspi.config import USE_DEFAULT_ENV_FILE
from sspi.db import Database, Repository
from sspi.aggregation import ItemScore
from sspi.aggregation_runner import AggregationRun, run_aggregation
from sspi.errors import InvalidQueryError, StaleAggregationWarning
from sspi.imputation import is_imputed
from sspi.indicators import IndicatorRun, registry, run_indicator
from sspi.ingestion.runner import IngestionRun, ingest_datasets, resolve_datasets
from sspi.metadata import Country, CountryCatalog, CountryGroup, DatasetMetadata, IndicatorMetadata, ItemMetadata, MetadataCatalog, UnresolvedDataset
from sspi.scoring import IndicatorScore, Observation

__all__ = ["DATASET_DTYPES", "INDICATOR_DTYPES", "ITEM_DTYPES", "QuerySpec", "SSPI", "item_scores_frame", "observations_frame", "scores_frame", "validate_query"]

# Stable schemas. Empty and populated frames share them exactly.
DATASET_DTYPES: dict[str, str] = {"dataset_code": "string", "country_code": "string", "year": "int64", "value": "float64", "unit": "string"}
INDICATOR_DTYPES: dict[str, str] = {"indicator_code": "string", "country_code": "string", "year": "int64", "score": "float64", "unit": "string", "imputed": "bool"}
ITEM_DTYPES: dict[str, str] = {"item_code": "string", "item_type": "string", "country_code": "string", "year": "int64", "score": "float64", "imputed": "bool"}
PROVENANCE_COLUMN = "provenance"
INPUTS_COLUMN = "inputs"

_ISO3 = re.compile(r"^[A-Z]{3}$")
YearRange = tuple[int, int]


# --------------------------------------------------------------------------- #
# DataFrame builders (pure)
# --------------------------------------------------------------------------- #


def _frame(columns: dict[str, str], records: dict[str, list[Any]], *extras: tuple[str, list[Any]] | None) -> pd.DataFrame:
    data = {name: pd.array(records[name], dtype=dtype) for name, dtype in columns.items()}
    present = [e for e in extras if e is not None]
    for name, values in present:
        data[name] = pd.Series(values, dtype="object")
    return pd.DataFrame(data, columns=[*columns, *(name for name, _ in present)])


def observations_frame(observations: Iterable[Observation], include_provenance: bool = False) -> pd.DataFrame:
    """Tidy frame of observations in the order given. ``include_provenance``
    adds one object column holding each observation's provenance as a dict."""
    rows = list(observations)
    records = {
        "dataset_code": [o.dataset_code for o in rows],
        "country_code": [o.country_code for o in rows],
        "year": [o.year for o in rows],
        "value": [o.value for o in rows],
        "unit": [o.unit for o in rows],
    }
    extra = (PROVENANCE_COLUMN, [dict(o.provenance) for o in rows]) if include_provenance else None
    return _frame(DATASET_DTYPES, records, extra)


def _input_summary(o: Observation) -> dict[str, Any]:
    return {
        "dataset_code": o.dataset_code,
        "value": o.value,
        "unit": o.unit,
        "imputed": bool(o.provenance.get("imputed", False)),
        "imputation_method": o.provenance.get("imputation_method"),
        "adjusted_by": tuple(o.provenance.get("adjusted_by") or ()),
    }


def scores_frame(scores: Iterable[IndicatorScore], include_inputs: bool = False, include_provenance: bool = False) -> pd.DataFrame:
    """Tidy frame of indicator scores in the order given. ``imputed`` is the
    derived classification (score-level provenance or any imputed input). A
    ``None`` score is NaN. ``include_inputs`` adds one object column holding
    a tuple of small dicts describing each score's inputs;
    ``include_provenance`` adds one object column holding each score's own
    derivation record as a dict (``{}`` for a directly computed score)."""
    rows = list(scores)
    records = {
        "indicator_code": [s.indicator_code for s in rows],
        "country_code": [s.country_code for s in rows],
        "year": [s.year for s in rows],
        "score": [float("nan") if s.score is None else s.score for s in rows],
        "unit": [s.unit for s in rows],
        "imputed": [is_imputed(s) for s in rows],
    }
    inputs = (INPUTS_COLUMN, [tuple(_input_summary(o) for o in s.inputs) for s in rows]) if include_inputs else None
    provenance = (PROVENANCE_COLUMN, [dict(s.provenance) for s in rows]) if include_provenance else None
    return _frame(INDICATOR_DTYPES, records, inputs, provenance)


def item_scores_frame(scores: Iterable[ItemScore], imputed_cells: set[tuple[str, str, int]], include_inputs: bool = False) -> pd.DataFrame:
    """Tidy frame of category, pillar and SSPI scores in the order given.
    ``imputed`` is true when any indicator score underneath, for that country
    and year, is imputed (``imputed_cells`` holds the imputed
    ``(indicator, country, year)``). ``include_inputs`` adds one object column
    holding the codes averaged (``children``) and the imputed indicators
    underneath (``imputed_indicators``)."""
    rows = list(scores)
    imputed_under = [tuple(i for i in s.indicators if (i, s.country_code, s.year) in imputed_cells) for s in rows]
    records = {
        "item_code": [s.item_code for s in rows],
        "item_type": [s.item_type for s in rows],
        "country_code": [s.country_code for s in rows],
        "year": [s.year for s in rows],
        "score": [s.score for s in rows],
        "imputed": [bool(i) for i in imputed_under],
    }
    inputs = (INPUTS_COLUMN, [{"children": s.children, "imputed_indicators": i} for s, i in zip(rows, imputed_under)]) if include_inputs else None
    return _frame(ITEM_DTYPES, records, inputs)


# --------------------------------------------------------------------------- #
# Query validation (pure)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class QuerySpec:
    """A validated query: exactly one of ``datasets`` / ``indicators`` / ``items`` is set."""

    datasets: tuple[str, ...] | None
    indicators: tuple[str, ...] | None
    countries: tuple[str, ...] | None
    years: YearRange | None
    include_provenance: bool = False
    include_inputs: bool = False
    items: tuple[str, ...] | None = None


def _code_list(name: str, value: Any) -> tuple[str, ...] | None:
    if value is None:
        return None
    if isinstance(value, str):
        raise InvalidQueryError(f"{name} must be a list of codes, not the string {value!r}")
    try:
        codes = tuple(value)
    except TypeError:
        raise InvalidQueryError(f"{name} must be a list of codes, got {value!r}") from None
    if not codes:
        raise InvalidQueryError(f"{name}=[] selects nothing; pass None for no restriction or at least one code")
    for code in codes:
        if not isinstance(code, str):
            raise InvalidQueryError(f"{name} entries must be strings, got {code!r}")
    return codes


def _years(value: Any) -> YearRange | None:
    if value is None:
        return None
    try:
        start, end = value
    except (TypeError, ValueError):
        raise InvalidQueryError(f"years must be an inclusive (start, end) pair, got {value!r}") from None
    for bound in (start, end):
        if isinstance(bound, bool) or not isinstance(bound, int):
            raise InvalidQueryError(f"years must be integers, got {value!r}")
    if start > end:
        raise InvalidQueryError(f"years start must not exceed end, got {value!r}")
    return (start, end)


def validate_query(
    metadata: MetadataCatalog,
    *,
    datasets: Iterable[str] | None = None,
    indicators: Iterable[str] | None = None,
    countries: Iterable[str] | None = None,
    years: Any = None,
    include_provenance: bool = False,
    include_inputs: bool = False,
    items: Iterable[str] | None = None,
) -> QuerySpec:
    """Check and normalize query arguments before any database access.

    Dataset and indicator codes are validated against the catalog (unknown
    codes raise ``UnknownCodeError``). Country codes are validated for ISO3
    format only: the canonical persistence universe is wider than the
    country catalog (legacy sources emit e.g. ``XKX`` for Kosovo), so a
    well-formed code with no rows yields an empty frame rather than an error.
    Empty lists fail fast; ``None`` means unrestricted. ``items`` are SSPI,
    pillar and category codes.
    """
    if [datasets is None, indicators is None, items is None].count(False) != 1:
        raise InvalidQueryError("pass exactly one of datasets=[...], indicators=[...] or items=[...]")
    dataset_codes = _code_list("datasets", datasets)
    indicator_codes = _code_list("indicators", indicators)
    item_codes = _code_list("items", items)
    country_codes = _code_list("countries", countries)
    for code in dataset_codes or ():
        metadata.dataset(code)
    for code in indicator_codes or ():
        metadata.indicator(code)
    for code in item_codes or ():
        metadata.item(code)
    for code in country_codes or ():
        if not _ISO3.match(code):
            raise InvalidQueryError(f"countries entries must be ISO 3166-1 alpha-3 codes (three uppercase letters), got {code!r}")
    if dataset_codes is not None and include_inputs:
        raise InvalidQueryError("include_inputs applies to indicator and item queries only")
    if item_codes is not None and include_provenance:
        raise InvalidQueryError("include_provenance applies to dataset and indicator queries only")
    return QuerySpec(dataset_codes, indicator_codes, country_codes, _years(years), include_provenance, include_inputs, item_codes)


# --------------------------------------------------------------------------- #
# The facade
# --------------------------------------------------------------------------- #


class SSPI:
    """Notebook entry point to persisted SSPI data and explicit computation.

    ``database`` may be omitted (resolved from configuration on first use,
    owned by the facade), a URL string (owned by the facade), or an existing
    ``Database`` (owned by the caller, never disposed here). ``env_file``
    is forwarded to configuration loading; ``None`` disables the dotenv
    fallback.
    """

    def __init__(self, database: Database | str | None = None, *, env_file: str | Path | None | object = USE_DEFAULT_ENV_FILE) -> None:
        if database is None:
            self._database: Database | None = None
            self._owns_database = True
        elif isinstance(database, str):
            self._database = Database(database)
            self._owns_database = True
        elif isinstance(database, Database):
            self._database = database
            self._owns_database = False
        else:
            raise TypeError(f"database must be a Database, a URL string or None, got {type(database).__name__}")
        self._env_file = env_file
        self._metadata: MetadataCatalog | None = None
        self._countries: CountryCatalog | None = None
        self._closed = False

    # --- resources ------------------------------------------------------------

    @property
    def database(self) -> Database:
        """The underlying database, resolved from configuration on first access."""
        if self._closed:
            raise RuntimeError("this SSPI instance is closed")
        if self._database is None:
            self._database = Database.from_settings(env_file=self._env_file)
        return self._database

    @property
    def owns_database(self) -> bool:
        return self._owns_database

    @property
    def metadata(self) -> MetadataCatalog:
        if self._metadata is None:
            self._metadata = MetadataCatalog.load()
        return self._metadata

    @property
    def countries(self) -> CountryCatalog:
        if self._countries is None:
            self._countries = CountryCatalog.load()
        return self._countries

    def close(self) -> None:
        """Dispose the database if this facade created it. Idempotent."""
        if self._closed:
            return
        self._closed = True
        if self._owns_database and self._database is not None:
            self._database.dispose()

    def __enter__(self) -> SSPI:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # --- querying (read-only) -------------------------------------------------

    def query(
        self,
        *,
        datasets: Iterable[str] | None = None,
        indicators: Iterable[str] | None = None,
        countries: Iterable[str] | None = None,
        years: YearRange | None = None,
        include_provenance: bool = False,
        include_inputs: bool = False,
        items: Iterable[str] | None = None,
    ) -> pd.DataFrame:
        """Persisted observations (``datasets=``), indicator scores
        (``indicators=``) or category, pillar and SSPI scores (``items=``, e.g.
        ``["SSPI", "SUS", "ECO"]``) as a tidy DataFrame; exactly one of the three.
        An item query warns (``StaleAggregationWarning``) when indicator scores
        were written after the last :meth:`aggregate`.

        Read-only: nothing is computed, imputed, ingested or written. Rows are
        ordered by code, country and year. A valid query with no rows returns
        an empty frame with the same columns and dtypes.
        """
        spec = validate_query(
            self.metadata,
            datasets=datasets,
            indicators=indicators,
            countries=countries,
            years=years,
            include_provenance=include_provenance,
            include_inputs=include_inputs,
            items=items,
        )
        with self.database.transaction() as session:
            repo = Repository(session)
            if spec.items is not None:
                return self._item_frame(repo, spec)
            if spec.datasets is not None:
                rows = repo.get_observations(dataset_codes=spec.datasets, countries=spec.countries, years=spec.years)
                return observations_frame(rows, include_provenance=spec.include_provenance)
            scores = repo.get_scores(indicator_codes=spec.indicators, countries=spec.countries, years=spec.years)
            return scores_frame(scores, include_inputs=spec.include_inputs, include_provenance=spec.include_provenance)

    @staticmethod
    def _item_frame(repo: Repository, spec: QuerySpec) -> pd.DataFrame:
        scores = repo.get_item_scores(item_codes=spec.items, countries=spec.countries, years=spec.years)
        indicators = sorted({i for s in scores for i in s.indicators})
        imputed = {
            (c.indicator_code, c.country_code, c.year)
            for c in repo.get_score_cells(indicator_codes=indicators, countries=spec.countries, years=spec.years)
            if c.imputed
        }
        written, latest = repo.item_scores_written_at(), repo.latest_score_write(indicators)
        if written is not None and latest is not None and latest > written:
            warnings.warn(
                f"indicator scores were written at {latest:%Y-%m-%d %H:%M:%S}, after the category, pillar and SSPI scores "
                f"({written:%Y-%m-%d %H:%M:%S}); run SSPI().aggregate() to bring them up to date",
                StaleAggregationWarning,
                stacklevel=3,
            )
        return item_scores_frame(scores, imputed, include_inputs=spec.include_inputs)

    # --- ingestion (explicit) -----------------------------------------------------

    def ingest(self, datasets: str | list[str] | tuple[str, ...], *, client: Any | None = None) -> IngestionRun:
        """Refresh one or more canonical datasets from their source into
        PostgreSQL, replacing each dataset's stored series in one transaction.

        Validation (unknown code, dataset without an ingestion path, bad
        request form) happens before any database or network use. Nothing
        downstream is recomputed: persisted indicator scores that depend on
        these datasets stay as they are until :meth:`run`. ``client`` is for
        tests and programmatic use; by default a source client is created for
        the call and closed afterwards.
        """
        resolve_datasets(datasets, self.metadata)  # fail before resolving a database
        return ingest_datasets(datasets, self.database, metadata=self.metadata, client=client)

    # --- computation (explicit) -------------------------------------------------

    def run(self, indicator_code: str) -> IndicatorRun:
        """Execute one registered indicator on the observations currently in
        PostgreSQL and persist its observed and imputed scores. Delegates to
        ``sspi.indicators.run_indicator``; raises ``UnknownCodeError`` for an
        indicator with no executable definition. An indicator whose
        imputation reads another indicator's scores (GINIPT reads ISHRAT)
        never runs that indicator: if it has no scores this raises
        ``ScoreDependencyError`` and writes nothing."""
        registry.get(indicator_code)  # fail before touching the database
        return run_indicator(indicator_code, self.database, metadata=self.metadata, countries=self.countries)

    def aggregate(self) -> AggregationRun:
        """Compute category, pillar and SSPI scores from the indicator scores
        currently stored and replace the stored ones (2000-2023, SSPI67, the
        legacy methodology; see ``sspi.aggregation``). Never runs an indicator.
        ``.report()`` on the result lists the indicators included and why each
        other one was left out."""
        return run_aggregation(self.database, metadata=self.metadata, countries=self.countries)

    def executable_indicators(self) -> tuple[str, ...]:
        """Indicator codes that :meth:`run` can execute today."""
        return registry.codes()

    # --- metadata conveniences ---------------------------------------------------

    def indicator(self, code: str) -> IndicatorMetadata:
        return self.metadata.indicator(code)

    def dataset(self, code: str) -> DatasetMetadata | UnresolvedDataset:
        return self.metadata.dataset(code)

    def item(self, code: str) -> ItemMetadata:
        """The SSPI root, a pillar or a category."""
        return self.metadata.item(code)

    def country(self, code: str) -> Country:
        return self.countries.country(code)

    def country_group(self, code: str) -> CountryGroup:
        return self.countries.group(code)
