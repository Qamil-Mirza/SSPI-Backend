"""Observation adjustments: approved rules that change a dataset's values
before an indicator scores them, such as outlier caps.

An indicator lists its adjustments on its definition, in its own module::

    DEFINITION = IndicatorDefinition(
        code="PUPTCH",
        observed_score=score_puptch,
        observation_adjustments=(Cap("WB_PUPTCH", upper=80, decision="PUPTCH-2"),),
        ...
    )

What an adjustment does, and what it never does:

* It runs inside :func:`sspi.indicators.compute_indicator`, on the rows the
  indicator reads from the database, before the observed scores and before
  imputation, in the order listed. The stored observations are never changed:
  ``query(datasets=...)`` still returns the source values.
* It may change a value or drop a row. It may not add a row (that would be
  imputation) and may not touch another dataset.
* Every changed row records the change in its provenance: ``adjusted_by``
  lists the decisions applied, ``original_value`` the source value. Score
  inputs keep that provenance, and ``query(..., include_inputs=True)`` shows
  ``adjusted_by``.
* ``decision`` names the entry in ``docs/methodology-conflicts.md`` that
  approves the rule. The entry must exist and be resolved; the test suite
  checks it.
* Parity with legacy is tested on the definition WITHOUT its adjustments
  (``registry.baseline``), so adding one never breaks a golden test.

A new kind of rule is a small frozen dataclass with ``dataset_code``,
``decision`` and ``adjust(rows) -> rows``, written in this file beside
:class:`Cap` and :class:`DropObservations`. ``rows`` are all of the dataset's
observations (every country and year), so a rule may look across countries,
for example to cap at a percentile. Return the rows with new values; marking
them as adjusted is done for you.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from sspi.errors import IndicatorDefinitionError, InvalidObservationError
from sspi.scoring import Observation


@runtime_checkable
class ObservationAdjustment(Protocol):
    """What :func:`apply_adjustments` needs from a rule."""

    @property
    def dataset_code(self) -> str: ...

    @property
    def decision(self) -> str: ...

    def adjust(self, rows: tuple[Observation, ...]) -> Iterable[Observation]: ...


def _check_fields(rule: object) -> None:
    for name in ("dataset_code", "decision"):
        value = getattr(rule, name, None)
        if not isinstance(value, str) or not value:
            raise IndicatorDefinitionError(f"{type(rule).__name__}: {name} must be a non-empty string, got {value!r}")


@dataclass(frozen=True, slots=True)
class Cap:
    """Clamp a dataset's values to [``lower``, ``upper``]; either bound may be
    ``None`` (no bound). Values inside the bounds are untouched."""

    dataset_code: str
    decision: str
    lower: float | None = None
    upper: float | None = None

    def __post_init__(self) -> None:
        _check_fields(self)
        if self.lower is None and self.upper is None:
            raise IndicatorDefinitionError(f"Cap({self.dataset_code}): give a lower bound, an upper bound or both")
        if self.lower is not None and self.upper is not None and self.lower > self.upper:
            raise IndicatorDefinitionError(f"Cap({self.dataset_code}): lower bound {self.lower} is above upper bound {self.upper}")

    def adjust(self, rows: tuple[Observation, ...]) -> tuple[Observation, ...]:
        return tuple(_with_value(o, self._clamp(o.value)) for o in rows)

    def _clamp(self, value: float) -> float:
        if self.lower is not None and value < self.lower:
            return float(self.lower)
        if self.upper is not None and value > self.upper:
            return float(self.upper)
        return value


@dataclass(frozen=True, slots=True)
class DropObservations:
    """Leave out named (country, year) rows of a dataset, for example values
    the source has confirmed are errors. The row is not scored; imputation may
    fill it as it fills any other missing row."""

    dataset_code: str
    decision: str
    rows: tuple[tuple[str, int], ...]

    def __post_init__(self) -> None:
        _check_fields(self)
        if not self.rows or any(len(r) != 2 or not isinstance(r[0], str) or isinstance(r[1], bool) or not isinstance(r[1], int) for r in self.rows):
            raise IndicatorDefinitionError(f"DropObservations({self.dataset_code}): rows must be a non-empty tuple of (country_code, year) pairs")

    def adjust(self, rows: tuple[Observation, ...]) -> tuple[Observation, ...]:
        dropped = set(self.rows)
        return tuple(o for o in rows if (o.country_code, o.year) not in dropped)


def _with_value(o: Observation, value: float) -> Observation:
    if value == o.value:
        return o
    return Observation(o.dataset_code, o.country_code, o.year, value, o.unit, o.provenance)


def check_adjustment(rule: object, datasets: Iterable[str], owner: str) -> None:
    """Raise ``IndicatorDefinitionError`` unless ``rule`` is a usable
    adjustment of one of ``datasets``."""
    if not isinstance(rule, ObservationAdjustment):
        raise IndicatorDefinitionError(f"{owner}: an observation adjustment needs dataset_code, decision and adjust(rows), got {type(rule).__name__}")
    _check_fields(rule)
    allowed = tuple(datasets)
    if rule.dataset_code not in allowed:
        raise IndicatorDefinitionError(f"{owner}: {type(rule).__name__} adjusts {rule.dataset_code}, which the indicator does not read; it reads {list(allowed)}")


def apply_adjustments(adjustments: Iterable[ObservationAdjustment], rows: Iterable[Observation]) -> tuple[Observation, ...]:
    """``rows`` after each adjustment in turn, in their original order.

    A changed row gets ``adjusted_by`` (the decisions applied, in order) and
    ``original_value`` (the value before the first adjustment) in its
    provenance. Raises ``InvalidObservationError`` if a rule adds a row,
    returns a row twice or returns another dataset's row.
    """
    current = tuple(rows)
    for rule in adjustments:
        mine = tuple(o for o in current if o.dataset_code == rule.dataset_code)
        before = {(o.country_code, o.year): o for o in mine}
        after: dict[tuple[str, int], Observation] = {}
        for o in rule.adjust(mine):
            key = (o.country_code, o.year)
            if o.dataset_code != rule.dataset_code or key not in before:
                raise InvalidObservationError(f"{rule.decision}: adjustment returned a row it was not given: {o.dataset_code} {key[0]} {key[1]}")
            if key in after:
                raise InvalidObservationError(f"{rule.decision}: adjustment returned {o.dataset_code} {key[0]} {key[1]} twice")
            original = before[key]
            if o.value != original.value:
                provenance = dict(original.provenance)
                provenance["adjusted_by"] = [*provenance.get("adjusted_by", []), rule.decision]
                provenance.setdefault("original_value", original.value)
                o = Observation(o.dataset_code, o.country_code, o.year, o.value, original.unit, provenance)
            after[key] = o
        current = tuple(
            after[(o.country_code, o.year)] if o.dataset_code == rule.dataset_code else o
            for o in current
            if o.dataset_code != rule.dataset_code or (o.country_code, o.year) in after
        )
    return current
