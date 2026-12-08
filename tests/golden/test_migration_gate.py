"""The migration gate: nothing is ingestible or executable without committed
legacy parity evidence from the pinned commit and a row in the register, and
no approved change (an outlier rule, a new imputation rule) is registered
without a resolved decision.

See docs/indicator-migration.md and CONTRIBUTING.md.
"""

import dataclasses
import hashlib
import json
import re
from pathlib import Path

import pytest

from sspi.adjustments import Cap
from sspi.indicators import ReplacedImputation, registry
from sspi.indicators.strategy import SeriesFillThenScore
from sspi.ingestion import SUPPORTED_DATASETS, UNAVAILABLE_SOURCES
from tests.golden.parity import (
    APPROVED_SOURCE_CORRECTIONS,
    APPROVED_STORAGE_CORRECTIONS,
    HERE,
    INDICATOR_CASES,
    INOPERATIVE_IMPUTE_ROUTES,
    INTENTIONAL_DIVERGENCES,
    OBSERVATION_CASES,
    OBSERVED_ONLY_EXECUTIONS,
    PENDING_METHODOLOGY_DECISIONS,
    PRODUCTION_BASE_URL,
    PRODUCTION_PARITY_KINDS,
    PRODUCTION_PRECEDENCE,
    PRODUCTION_PRECEDENCE_DIRECTORY,
    PROPOSED_SOURCE_CORRECTIONS,
    REPO_ROOT,
    RESOLVED_METHODOLOGY_DECISIONS,
    assert_pinned,
    legacy_failure,
    legacy_output_conflict,
    load_cases,
    source_fixtures,
)

DOCS = REPO_ROOT / "docs"
CONFLICTS = (DOCS / "methodology-conflicts.md").read_text()
MIGRATION = (DOCS / "indicator-migration.md").read_text()
ENTRY = re.compile(r"^## ([A-Z0-9_]+-\d+) — (.+)$", re.MULTILINE)
STATUSES = {"unresolved", "reviewed", "resolved"}
REQUIRED_SECTIONS = (
    "Current executable behavior",
    "Conflicting evidence:",
    "Implementation decision in the new backend:",
    "Reason:",
    "Potential impact:",
    "Question for methodology review:",
    "Relevant legacy files:",
    "Relevant new-backend files:",
)


def entries() -> dict[str, str]:
    """Conflict ID -> entry text."""
    found = {}
    for match in ENTRY.finditer(CONFLICTS):
        following = re.search(r"^## ", CONFLICTS[match.end() :], re.MULTILINE)  # next entry, or the template section
        found[match.group(1)] = CONFLICTS[match.start() : match.end() + following.start() if following else len(CONFLICTS)]
    return found


def register_row(code: str) -> list[str]:
    rows = [line for line in MIGRATION.splitlines() if line.startswith(f"| {code} |")]
    assert len(rows) == 1, f"{code}: expected exactly one register row in docs/indicator-migration.md, found {len(rows)}"
    return [cell.strip() for cell in rows[0].strip("|").split("|")]


@pytest.mark.parametrize("path", sorted(HERE.glob("*_cases.json")), ids=lambda p: p.name)
def test_every_golden_file_comes_from_the_pinned_legacy_commit(path):
    assert_pinned(json.loads(path.read_text()), path.name)


def test_every_ingestible_dataset_has_observation_parity():
    """Observation parity evidence exists for exactly the ingestible datasets plus the datasets whose legacy source is
    gone (historical parity only); a dataset is never both."""
    assert not set(SUPPORTED_DATASETS) & set(UNAVAILABLE_SOURCES)
    assert set(SUPPORTED_DATASETS) | set(UNAVAILABLE_SOURCES) == set(OBSERVATION_CASES)


@pytest.mark.parametrize("code", sorted(UNAVAILABLE_SOURCES))
def test_an_unavailable_source_is_declared_in_the_register(code):
    """The register row of a dataset with no live source says so, and so does the section listing such indicators."""
    assert "live source unavailable" in register_row(code)[4]
    readers = sorted(i for i in registry.codes() if code in registry.get(i).dataset_codes)
    section = MIGRATION.split("### Historical parity only: live source unavailable", 1)[1].split("\n## ", 1)[0]
    assert readers and all(f"`{i}`" in section for i in readers) and f"`{code}`" in section


def test_every_executable_indicator_has_score_parity():
    assert set(registry.codes()) == set(INDICATOR_CASES)


@pytest.mark.parametrize("code", sorted(OBSERVATION_CASES))
def test_dataset_evidence_is_committed_and_registered(code):
    case = load_cases(OBSERVATION_CASES[code])
    assert case["dataset_code"] == code
    assert all(path.exists() for path in source_fixtures(case))
    row = register_row(code)
    assert OBSERVATION_CASES[code] in row[2] and all(str(path.relative_to(REPO_ROOT)) in row[1] for path in source_fixtures(case))


@pytest.mark.parametrize("code", sorted(INDICATOR_CASES))
def test_indicator_evidence_is_committed_and_registered(code):
    case = load_cases(INDICATOR_CASES[code])
    assert all(path.exists() for path in source_fixtures(case))
    row = register_row(code)
    assert INDICATOR_CASES[code] in row[1]
    assert row[3] == ("yes" if registry.get(code).imputes else "no")
    documented = sorted(i for i in entries() if i.rsplit("-", 1)[0] == code)
    listed = [] if row[4] == "none known" else [c.strip() for c in row[4].split(",")]
    assert listed == documented, f"{code}: register lists {listed}, methodology-conflicts.md documents {documented}"


def _variants():
    for code, filename in INDICATOR_CASES.items():
        for variant in load_cases(filename).get("variants", []):
            yield code, variant


def test_legacy_failures_are_registered_divergences_and_nothing_else_is():
    """A golden variant where the legacy route raised must be an explicitly registered divergence with an APPROVED
    policy; a registered divergence must correspond to such a variant; every other variant is held to exact parity
    or is a pending decision (next test)."""
    failures = {(code, v["name"]) for code, v in _variants() if legacy_failure(v)}
    assert failures == set(INTENTIONAL_DIVERGENCES), f"legacy failures {sorted(failures)} vs registered divergences {sorted(INTENTIONAL_DIVERGENCES)}"
    documented = entries()
    for key, conflict in INTENTIONAL_DIVERGENCES.items():
        assert conflict in documented, f"{key}: divergence cites {conflict}, which is not in docs/methodology-conflicts.md"
        assert "Implementation policy" in documented[conflict], f"{conflict}: a divergence entry must state the implementation policy adopted"
        assert f"`{key[1]}`" in MIGRATION and conflict in MIGRATION, f"{key}: divergence must be listed in docs/indicator-migration.md"


def test_legacy_output_conflicts_are_pending_or_resolved_decisions():
    """A golden variant where the legacy route stored more than one score for an identity is a methodology decision,
    registered exactly once: PENDING (pointing at an UNRESOLVED entry that lays out the options without adopting one; the
    new backend raises there) or RESOLVED (pointing at a RESOLVED entry with cited evidence; the indicator's golden test
    holds the decided result exactly). It is never registered as a divergence."""
    conflicts = {(code, v["name"]) for code, v in _variants() if legacy_output_conflict(v)}
    registered = set(PENDING_METHODOLOGY_DECISIONS) | set(RESOLVED_METHODOLOGY_DECISIONS)
    assert conflicts == registered, f"legacy output conflicts {sorted(conflicts)} vs registered decisions {sorted(registered)}"
    assert not set(PENDING_METHODOLOGY_DECISIONS) & set(RESOLVED_METHODOLOGY_DECISIONS)
    assert not registered & set(INTENTIONAL_DIVERGENCES)
    documented = entries()
    for key, conflict in PENDING_METHODOLOGY_DECISIONS.items():
        assert conflict in documented, f"{key}: pending decision cites {conflict}, which is not in docs/methodology-conflicts.md"
        text = documented[conflict]
        assert "Status: unresolved" in text, f"{conflict}: a pending decision must be unresolved"
        assert "Potential direction A" in text and "Potential direction B" in text, f"{conflict}: must lay out the options for the methodology team"
        assert "Implementation policy adopted" not in text, f"{conflict}: a pending decision must not claim an adopted policy"
        assert f"`{key[1]}`" in MIGRATION and conflict in MIGRATION, f"{key}: pending decision must be listed in docs/indicator-migration.md"
    for key, conflict in RESOLVED_METHODOLOGY_DECISIONS.items():
        assert conflict in documented, f"{key}: resolved decision cites {conflict}, which is not in docs/methodology-conflicts.md"
        text = documented[conflict]
        assert "Status: resolved" in text and "Resolution evidence:" in text, f"{conflict}: a resolved decision must be resolved with cited evidence"
        assert f"`{key[1]}`" in MIGRATION and conflict in MIGRATION, f"{key}: resolved decision must be listed in docs/indicator-migration.md"


def test_inoperative_legacy_impute_routes_are_registered_and_reproduced_without_imputation():
    """An indicator whose legacy impute route raised on the committed fixture as a whole (top-level
    ``legacy_impute_error``) is registered in INOPERATIVE_IMPUTE_ROUTES, and only then. The golden file must show the
    route raising on the fixture, on an empty dataset and on the probe written for the route's own schema, and
    leaving no imputed score behind; the new backend then has no imputation strategy, so it stores exactly what
    legacy stored. The cited entry is unresolved and lays out the options without adopting one."""
    failing = {code for code, filename in INDICATOR_CASES.items() if load_cases(filename).get("legacy_impute_error")}
    assert failing == set(INOPERATIVE_IMPUTE_ROUTES), f"top-level legacy impute failures {sorted(failing)} vs registered {sorted(INOPERATIVE_IMPUTE_ROUTES)}"
    assert not set(INOPERATIVE_IMPUTE_ROUTES) & {code for code, _ in list(INTENTIONAL_DIVERGENCES) + list(PENDING_METHODOLOGY_DECISIONS) + list(RESOLVED_METHODOLOGY_DECISIONS)}
    documented = entries()
    for code, conflict in INOPERATIVE_IMPUTE_ROUTES.items():
        case = load_cases(INDICATOR_CASES[code])
        assert case["impute_route_exists"] is True and case["imputed_scores"] == [], code
        runs = case["impute_route"]
        assert set(runs) == {"fixture", "empty_dataset", "legacy_schema_probe"}, f"{code}: the route must be shown failing on every recorded state"
        for name, outcome in runs.items():
            assert outcome["legacy_impute_error"], f"{code}: the legacy impute route completed on {name}"
            assert not [d for d in outcome["imputed_collection_after"] if d.get("IndicatorCode") == code], f"{code}: the route left imputed scores on {name}"
        assert runs["fixture"]["legacy_impute_error"] == case["legacy_impute_error"] == case["empty_dataset"]["legacy_impute_error"]
        assert not registry.get(code).imputes, f"{code}: an inoperative legacy impute route is reproduced by having no imputation strategy"
        assert registry_row_imputes(code) == "no"
        assert conflict in documented, f"{code}: cites {conflict}, which is not in docs/methodology-conflicts.md"
        text = documented[conflict]
        assert "Status: unresolved" in text and "Potential direction A" in text and "Potential direction B" in text, f"{conflict}: must be unresolved and lay out the options"
        assert "Implementation policy adopted" not in text, f"{conflict}: must not claim an adopted policy"
        section = MIGRATION.split("## Inoperative legacy impute routes", 1)[1].split("\n## ", 1)[0]
        assert f"`{code}`" in section and conflict in section, f"{code}: must be listed under 'Inoperative legacy impute routes' in docs/indicator-migration.md"


def test_observed_only_executions_are_registered_both_ways_and_keep_the_legacy_route_testable():
    """An indicator whose legacy impute route works on the committed fixture but whose registered definition imputes
    nothing is registered in OBSERVED_ONLY_EXECUTIONS, and only then. The golden file must show the route succeeding on
    the fixture and failing on the recorded probe of the current situation; the preserved legacy strategy must exist and
    differ from the registered one (which is None); the approval must be confirmed; the cited entry must stay unresolved,
    record the approved treatment and adopt no policy; the migration doc and register row must say so."""
    import importlib

    observed_only = {
        code for code, filename in INDICATOR_CASES.items()
        if load_cases(filename).get("impute_route_exists") and not registry.get(code).imputes and code not in INOPERATIVE_IMPUTE_ROUTES
        and code not in PRODUCTION_PRECEDENCE  # observed-only because production stores no imputation (CSTUNT-4, DEFRST-4)
    }
    assert observed_only == set(OBSERVED_ONLY_EXECUTIONS), f"observed-only definitions with a working legacy route {sorted(observed_only)} vs registered {sorted(OBSERVED_ONLY_EXECUTIONS)}"
    assert not set(OBSERVED_ONLY_EXECUTIONS) & set(INOPERATIVE_IMPUTE_ROUTES)
    documented = entries()
    section = MIGRATION.split("## Approved observed-only executions", 1)[1].split("\n## ", 1)[0]
    for code, registered in OBSERVED_ONLY_EXECUTIONS.items():
        case = load_cases(INDICATOR_CASES[code])
        assert case["legacy_impute_error"] is None and case["imputed_scores"] and legacy_output_conflict(case) is None, f"{code}: the legacy route must work on the fixture"
        assert case[registered.probe]["legacy_impute_error"], f"{code}: the probe must record the legacy failure"
        module, name = registered.legacy_imputation.rsplit(".", 1)
        legacy = getattr(importlib.import_module(module), name)
        assert legacy is not None and registry.get(code).imputation is None and registry_row_imputes(code) == "no", code
        assert registered.confirmed and registered.approval and registered.treatment, f"{code}: approval not confirmed"
        assert registered.conflict in documented, f"{code}: cites {registered.conflict}, which is not in docs/methodology-conflicts.md"
        text = documented[registered.conflict]
        assert "Status: unresolved" in text and "Approved execution treatment" in text and "Potential direction A" in text, f"{registered.conflict}: must stay unresolved and record the treatment"
        assert "Implementation policy adopted" not in text, f"{registered.conflict}: must not claim an adopted policy"
        assert f"`{code}`" in section and registered.conflict in section, f"{code}: must be listed under 'Approved observed-only executions' in docs/indicator-migration.md"


def test_approved_storage_corrections_are_registered_both_ways_and_keep_the_methodology_question_open():
    """An indicator whose legacy impute route inserts its scores into ``sspi_indicator_data`` is registered in
    APPROVED_STORAGE_CORRECTIONS, and only then. The golden file must show, from executed legacy code, that the route
    cleared ``sspi_imputed_data`` and filled the observed collection, that one compute-then-impute pass held no identity
    twice (so exact parity is required), that a second impute run held every imputed identity twice and that a later
    compute run erased the imputations. The approval must be confirmed; the cited correction entry must be resolved
    and record it; the cited open question must stay unresolved and adopt nothing; the migration doc must list both."""
    misdirected = {code for code, filename in INDICATOR_CASES.items() if load_cases(filename).get("impute_route_inserts_into") == "sspi_indicator_data"}
    assert misdirected == set(APPROVED_STORAGE_CORRECTIONS), f"golden files recording impute routes writing to the observed collection {sorted(misdirected)} vs registered {sorted(APPROVED_STORAGE_CORRECTIONS)}"
    documented = entries()
    section = MIGRATION.split("## Approved storage corrections", 1)[1].split("\n## ", 1)[0]
    for code, registered in APPROVED_STORAGE_CORRECTIONS.items():
        case = load_cases(INDICATOR_CASES[code])
        assert case["impute_route_clears"] == "sspi_imputed_data" and case["legacy_impute_error"] is None and case["imputed_scores"], code
        assert legacy_output_conflict(case) is None, f"{code}: one legacy pass must be consistent for parity to be required"
        imputed, observed = len(case["imputed_scores"]), len(case["observed_scores"])
        storage = case["legacy_storage"]
        assert storage["compute_then_impute"] == {"sspi_indicator_data": observed + imputed, "sspi_indicator_data_imputed": imputed, "sspi_indicator_data_identities_held_twice": 0, "sspi_imputed_data": 0}, code
        assert storage["then_impute_again"]["sspi_indicator_data_identities_held_twice"] == imputed and storage["then_impute_again"]["sspi_imputed_data"] == 0, code
        assert storage["then_compute_again"]["sspi_indicator_data_imputed"] == storage["impute_then_compute"]["sspi_indicator_data_imputed"] == 0, code
        assert all(all(i["imputed"] for i in s["inputs"]) for s in case["imputed_scores"]), f"{code}: the legacy rows must mark their inputs imputed"
        assert registry.get(code).imputes and registry_row_imputes(code) == "yes", code
        assert registered.confirmed and registered.approval and registered.treatment, f"{code}: approval not confirmed"
        assert registered.conflict in documented and registered.open_question in documented, f"{code}: cites {registered.conflict} / {registered.open_question}, not both in docs/methodology-conflicts.md"
        text = documented[registered.conflict]
        assert "Approved storage correction" in text and "Status: resolved" in text and "Resolution evidence:" in text, f"{registered.conflict}: must be resolved and record the approval"
        question = documented[registered.open_question]
        assert "Status: unresolved" in question and "Potential direction A" in question and "Potential direction B" in question, f"{registered.open_question}: must be unresolved and lay out the options"
        assert "Implementation policy adopted" not in question, f"{registered.open_question}: must not claim an adopted policy"
        assert f"`{code}`" in section and registered.conflict in section and registered.open_question in section, f"{code}: must be listed under 'Approved storage corrections' in docs/indicator-migration.md"


def approved_source_correction_problems(register, observation_cases, supported, goldens, documented, section, readers) -> list[str]:
    """Every way the approved source-correction register disagrees with the evidence; empty when the gate passes.

    ``goldens`` maps golden file names to their content, ``readers`` dataset codes to the registered indicators reading
    them. A dataset whose golden file records an approved name table must be registered, and only then. Each entry needs,
    from executed legacy code, what the legacy cleaner did (a clean failure on the source or a variant, the rows it
    dropped for exactly the corrected names, or the years and names it got wrong), exactly the registered table, the
    corrected rows, a confirmed approval and resolved cited entries recording it. A blocked entry keeps its dataset not
    ingestible and unread by any registered indicator while its blocking entry stays unresolved; an unblocked one must
    be ingestible with its golden file in OBSERVATION_CASES. Observations that are not legacy output (an independent
    reading of a source the legacy code never read) need an approved new source, cited and resolved."""
    problems = []
    corrected = {}
    for name, case in goldens.items():
        if "approved_name_corrections" in case:
            corrected.setdefault(case["dataset_code"], set()).add(name)
    if set(corrected) != set(register):
        problems.append(f"golden files with approved corrections {sorted(corrected)} vs registered {sorted(register)}")
    for code, registered in register.items():
        filename = observation_cases.get(code) or registered.golden
        if not filename or (registered.golden is None) != (code in observation_cases):
            problems.append(f"{code}: the corrected golden file must be named once, in OBSERVATION_CASES or in the register")
            continue
        if filename not in corrected.get(code, set()):
            problems.append(f"{code}: {filename} does not record the approved name table")
            continue
        case = goldens[filename]
        failures = [case.get("legacy_clean_error")] + [v if isinstance(v, str) else v.get("legacy_error") for v in case.get("invalid_variants", {}).values()]
        dropped = {row["country_code"] for row in case.get("legacy_dropped_rows", [])}
        divergence = case.get("legacy_divergence", {})
        if not (any(f and f.startswith("InvalidDocumentFormatError") for f in failures) or dropped or divergence):
            problems.append(f"{code}: no recorded legacy behaviour")
        if not dropped <= {c for c in registered.name_corrections.values() if c}:
            problems.append(f"{code}: dropped rows of a country the name table does not repair")
        if dropped and {name: case.get("legacy_matcher_results", {}).get(name) for name in registered.name_corrections} != {name: name for name in registered.name_corrections}:
            problems.append(f"{code}: the legacy matcher must have failed on every corrected name")
        if divergence and not (set(divergence.get("names", {})) == set(registered.name_corrections) and all(v["approved"] == registered.name_corrections[n] and v["legacy_code"] != v["approved"] for n, v in divergence["names"].items())):
            problems.append(f"{code}: the recorded legacy divergence does not cover exactly the corrected names")
        if case["approved_name_corrections"] != registered.name_corrections:
            problems.append(f"{code}: golden name table differs from the register")
        if ("not_legacy_observations" in case) != (registered.new_source_approved_by is not None):
            problems.append(f"{code}: observations that are not legacy output need an approved new source (new_source_approved_by), and only those")
        elif registered.new_source_approved_by and registered.new_source_approved_by not in (registered.conflict, *registered.related_conflicts):
            problems.append(f"{code}: the approved new source {registered.new_source_approved_by} must be one of the cited resolved entries")
        if not (case.get("observations") or case.get("corrected_variants")):
            problems.append(f"{code}: no corrected rows")
        if not (registered.confirmed and registered.approval):
            problems.append(f"{code}: approval not confirmed")
        for conflict in (registered.conflict, *registered.related_conflicts):
            text = documented.get(conflict)
            if text is None:
                problems.append(f"{code}: cites {conflict}, which is not in docs/methodology-conflicts.md")
            elif not ("Approved source correction" in text and "Status: resolved" in text and "Resolution evidence:" in text):
                problems.append(f"{conflict}: must be resolved and record the approval")
        if registered.blocked_by:
            if code in supported or code in observation_cases or readers.get(code):
                problems.append(f"{code}: blocked by {registered.blocked_by}, so neither ingestible nor read by a registered indicator")
            if "Status: unresolved" not in documented.get(registered.blocked_by, ""):
                problems.append(f"{code}: {registered.blocked_by} must stay unresolved while it blocks the dataset")
            if registered.blocked_by not in section:
                problems.append(f"{code}: the blocking entry must be listed under 'Approved source-representation corrections'")
        elif code not in supported:
            problems.append(f"{code}: approved and unblocked, but not ingestible")
        if f"`{code}`" not in section or registered.conflict not in section:
            problems.append(f"{code}: must be listed under 'Approved source-representation corrections' in docs/indicator-migration.md")
    return problems


def approved_source_correction_evidence():
    goldens = {path.name: json.loads(path.read_text()) for path in sorted(HERE.glob("*_cases.json"))}
    readers = {}
    for indicator in INDICATOR_CASES:
        for code in registry.get(indicator).dataset_codes:
            readers.setdefault(code, []).append(indicator)
    section = MIGRATION.split("## Approved source-representation corrections", 1)[1].split("\n## ", 1)[0]
    return {"register": dict(APPROVED_SOURCE_CORRECTIONS), "observation_cases": dict(OBSERVATION_CASES), "supported": set(SUPPORTED_DATASETS), "goldens": goldens, "documented": entries(), "section": section, "readers": readers}


def test_approved_source_corrections_are_registered_both_ways_and_record_the_legacy_failure():
    """A dataset whose golden file records legacy behaviour repaired by an approved source-representation correction
    is registered in APPROVED_SOURCE_CORRECTIONS, and only then, with the evidence ``approved_source_correction_problems``
    requires. Every golden file named is also pinned to the legacy commit (``load_cases``)."""
    evidence = approved_source_correction_evidence()
    assert approved_source_correction_problems(**evidence) == []
    for code, registered in APPROVED_SOURCE_CORRECTIONS.items():
        load_cases(OBSERVATION_CASES.get(code) or registered.golden)


def _mutated(**changes):
    import copy

    evidence = copy.deepcopy(approved_source_correction_evidence())
    for key, change in changes.items():
        evidence[key] = change(evidence[key])
    return approved_source_correction_problems(**evidence)


def _with(mapping, key, value):
    return {**mapping, key: value}


def test_the_gate_refuses_an_unconfirmed_or_unrecorded_approval():
    import dataclasses

    assert "SIPRI_ARMEXP: approval not confirmed" in _mutated(register=lambda r: _with(r, "SIPRI_ARMEXP", dataclasses.replace(r["SIPRI_ARMEXP"], confirmed=False)))
    assert any("golden name table differs" in p for p in _mutated(register=lambda r: _with(r, "SIPRI_ARMEXP", dataclasses.replace(r["SIPRI_ARMEXP"], name_corrections={**r["SIPRI_ARMEXP"].name_corrections, "Narnia": "NAR"}))))
    assert any(p.startswith("golden files with approved corrections") for p in _mutated(register=lambda r: {k: v for k, v in r.items() if k != "SIPRI_ARMEXP"}))  # an unregistered correction
    assert any("must be resolved and record the approval" in p for p in _mutated(documented=lambda d: _with(d, "ARMEXP-4", d["ARMEXP-4"].replace("Status: resolved", "Status: unresolved"))))


def test_the_gate_refuses_a_correction_without_legacy_evidence():
    golden = OBSERVATION_CASES["SIPRI_ARMEXP"]

    def strip(goldens):
        case = dict(goldens[golden])
        case["legacy_dropped_rows"], case["invalid_variants"], case["legacy_clean_error"] = [], {}, None
        return _with(goldens, golden, case)

    assert "SIPRI_ARMEXP: no recorded legacy behaviour" in _mutated(goldens=strip)

    def foreign_rows(goldens):
        case = dict(goldens[golden])
        case["legacy_dropped_rows"] = [*case["legacy_dropped_rows"], {"country_code": "AUT", "year": 2000, "value": 1.0, "unit": "x"}]
        return _with(goldens, golden, case)

    assert "SIPRI_ARMEXP: dropped rows of a country the name table does not repair" in _mutated(goldens=foreign_rows)
    milex = OBSERVATION_CASES["SIPRI_MILEXP"]

    def wrong_divergence(goldens):
        case = dict(goldens[milex])
        case["legacy_divergence"] = {**case["legacy_divergence"], "names": {n: {**v, "legacy_code": v["approved"]} for n, v in case["legacy_divergence"]["names"].items()}}
        return _with(goldens, milex, case)

    assert "SIPRI_MILEXP: the recorded legacy divergence does not cover exactly the corrected names" in _mutated(goldens=wrong_divergence)


def test_a_blocked_dataset_cannot_become_ingestible_or_lose_its_block():
    import dataclasses

    def blocked(register):  # SIPRI_MILEXP as it stood before MILEXP-5 was decided, blocked by an open entry
        return _with(register, "SIPRI_MILEXP", dataclasses.replace(register["SIPRI_MILEXP"], golden=OBSERVATION_CASES["SIPRI_MILEXP"], blocked_by="MILEXP-3"))

    def unlisted(cases):
        return {k: v for k, v in cases.items() if k != "SIPRI_MILEXP"}

    def listed_block(section):
        return section + " MILEXP-3"

    assert any("blocked by MILEXP-3, so neither ingestible" in p for p in _mutated(register=blocked, observation_cases=unlisted, section=listed_block))  # still ingestible
    assert not [p for p in _mutated(register=blocked, observation_cases=unlisted, section=listed_block, supported=lambda s: s - {"SIPRI_MILEXP"}, readers=lambda r: _with(r, "SIPRI_MILEXP", [])) if "SIPRI_MILEXP" in p]
    assert any("MILEXP-3 must stay unresolved" in p for p in _mutated(register=blocked, observation_cases=unlisted, section=listed_block, supported=lambda s: s - {"SIPRI_MILEXP"}, readers=lambda r: _with(r, "SIPRI_MILEXP", []), documented=lambda d: _with(d, "MILEXP-3", d["MILEXP-3"].replace("Status: unresolved", "Status: resolved"))))
    assert any("approved and unblocked, but not ingestible" in p for p in _mutated(supported=lambda s: s - {"SIPRI_ARMEXP"}))


def test_observations_that_are_not_legacy_output_need_an_approved_new_source():
    import dataclasses

    assert any("need an approved new source" in p for p in _mutated(register=lambda r: _with(r, "SIPRI_MILEXP", dataclasses.replace(r["SIPRI_MILEXP"], new_source_approved_by=None))))
    golden = OBSERVATION_CASES["SIPRI_ARMEXP"]
    assert any(p.startswith("SIPRI_ARMEXP: observations that are not legacy output") for p in _mutated(goldens=lambda g: _with(g, golden, {**g[golden], "not_legacy_observations": "relabelled"})))
    assert any("must be one of the cited resolved entries" in p for p in _mutated(register=lambda r: _with(r, "SIPRI_MILEXP", dataclasses.replace(r["SIPRI_MILEXP"], new_source_approved_by="MILEXP-3"))))


def suppressed_constant_problems(definitions, resolved, cases, documented) -> list[str]:
    """A listed constant suppressed by observations (``observed_suppresses_constants``) is an approved exception: for
    each (indicator, country) there must be a RESOLVED decision whose golden variant records the legacy route storing an
    observed and an imputed score for exactly that country (and nothing imputed twice), with the conflict entry resolved
    and recording an approved storage and provenance correction; and every such variant must be applied."""
    problems = []
    suppressed = {(code, country) for code, definition in definitions.items() for country in getattr(definition.imputation, "observed_suppresses_constants", ())}
    approved = {}
    for (code, variant), conflict in resolved.items():
        definition = definitions.get(code)
        if definition is None or not getattr(definition.imputation, "listed_constants", ()):
            continue
        case = next((v for v in cases[code].get("variants", []) if v["name"] == variant), None)
        if case is None:
            problems.append(f"{code}/{variant}: no golden variant")
            continue
        conflicts = case["legacy_output_conflicts"]
        countries = {c for c, _ in conflicts["observed_and_imputed"]}
        if conflicts["duplicate_imputed"] or not countries <= {c for c, _ in definition.imputation.listed_constants}:
            problems.append(f"{code}/{variant}: the legacy conflict is not an observation meeting a listed constant")
        for country in countries:
            approved[(code, country)] = conflict
    if suppressed != set(approved):
        problems.append(f"suppressed listed constants {sorted(suppressed)} vs approved by resolved decisions {sorted(approved)}")
    for (code, country), conflict in approved.items():
        text = documented.get(conflict, "")
        if not ("Status: resolved" in text and "Resolution evidence:" in text and "Approved storage and provenance correction" in text):
            problems.append(f"{conflict}: must be resolved and record the approved storage and provenance correction for {code}/{country}")
    return problems


def _suppression_evidence():
    definitions = {code: registry.get(code) for code in INDICATOR_CASES}
    cases = {code: load_cases(INDICATOR_CASES[code]) for code in INDICATOR_CASES}
    return definitions, dict(RESOLVED_METHODOLOGY_DECISIONS), cases, entries()


def test_observation_suppressed_constants_are_approved_resolved_decisions():
    assert suppressed_constant_problems(*_suppression_evidence()) == []
    assert getattr(registry.get("MILEXP").imputation, "observed_suppresses_constants", ()) == ("ISL",)


def test_the_gate_refuses_an_unapproved_suppression_or_an_unapplied_decision():
    import dataclasses

    definitions, resolved, cases, documented = _suppression_evidence()
    milexp = definitions["MILEXP"]
    unapplied = {**definitions, "MILEXP": dataclasses.replace(milexp, imputation=dataclasses.replace(milexp.imputation, observed_suppresses_constants=()))}
    assert any(p.startswith("suppressed listed constants") for p in suppressed_constant_problems(unapplied, resolved, cases, documented))
    unapproved = {k: v for k, v in resolved.items() if v != "MILEXP-5"}
    assert any(p.startswith("suppressed listed constants") for p in suppressed_constant_problems(definitions, unapproved, cases, documented))
    reopened = {**documented, "MILEXP-5": documented["MILEXP-5"].replace("Status: resolved", "Status: unresolved")}
    assert any(p.startswith("MILEXP-5: must be resolved") for p in suppressed_constant_problems(definitions, resolved, cases, reopened))
    twice = {**cases, "MILEXP": {**cases["MILEXP"], "variants": [{**v, "legacy_output_conflicts": {**v["legacy_output_conflicts"], "duplicate_imputed": [["ISL", 2000]]}} for v in cases["MILEXP"]["variants"]]}}
    assert any("is not an observation meeting a listed constant" in p for p in suppressed_constant_problems(definitions, resolved, twice, documented))


def test_unrelated_datasets_are_unaffected_by_the_extension():
    """The earlier corrections still rest on a recorded legacy clean failure, and a dataset without an approved table
    gains nothing from dropped rows or a divergence record."""
    goldens = approved_source_correction_evidence()["goldens"]
    for code in ("ITU_CYBSEC", "FSI_SECAPP"):
        case = goldens[OBSERVATION_CASES[code]]
        assert "legacy_dropped_rows" not in case and "legacy_divergence" not in case
        assert any((v if isinstance(v, str) else v.get("legacy_error") or "").startswith("InvalidDocumentFormatError") for v in [case.get("legacy_clean_error"), *case.get("invalid_variants", {}).values()] if v)
    unrelated = OBSERVATION_CASES["WB_MURDER"]

    def smuggled(goldens):
        return _with(goldens, unrelated, {**goldens[unrelated], "approved_name_corrections": {"Narnia": "NAR"}, "legacy_dropped_rows": []})

    assert any(p.startswith("golden files with approved corrections") for p in _mutated(goldens=smuggled))


def test_proposed_source_corrections_stay_unconfirmed_and_unregistered():
    """A proposed correction is never confirmed, its dataset is not ingestible, its golden file records exactly the
    proposed name table, its cited entry is not resolved, and the migration doc lists it as proposed."""
    documented = entries()
    section = MIGRATION.split("## Proposed source-representation corrections", 1)[1].split("\n## ", 1)[0]
    assert not set(PROPOSED_SOURCE_CORRECTIONS) & set(APPROVED_SOURCE_CORRECTIONS)
    for code, proposed in PROPOSED_SOURCE_CORRECTIONS.items():
        assert proposed.confirmed is False and proposed.status, code
        assert code not in SUPPORTED_DATASETS and code not in OBSERVATION_CASES, f"{code}: a dataset with an unconfirmed correction must not be ingestible"
        case = load_cases(proposed.golden)
        assert case["dataset_code"] == code and case["proposed_name_corrections"] == proposed.name_corrections, f"{code}: golden name table differs from the register"
        assert case["observations"], code
        assert proposed.conflict in documented, f"{code}: cites {proposed.conflict}, which is not in docs/methodology-conflicts.md"
        text = documented[proposed.conflict]
        assert "Status: resolved" not in text and "Proposed source-representation correction" in text, f"{proposed.conflict}: must stay open and describe the proposal"
        assert f"`{code}`" in section and proposed.conflict in section, f"{code}: must be listed under 'Proposed source-representation corrections' in docs/indicator-migration.md"


def production_precedence_problems(register, goldens, documented, section, rows, registered_codes) -> list[str]:
    """Every way the production-precedence register disagrees with the evidence; empty when the gate passes.

    ``goldens`` maps production golden paths (relative to tests/golden/) to their content, ``rows`` indicator codes to
    their register row in docs/indicator-migration.md. Each production golden is registered, and only then; each entry
    names a golden generated from a dated snapshot of the production API with checksummed collections, from a committed
    fixture whose checksum it records; the parity kind is known; the superseded behaviour, where one is kept, is
    importable at ``preserved``; the approval is confirmed; the cited entry is resolved and records production precedence
    and what it supersedes; the indicator is registered and executable, and listed in the 'Production precedence'
    section and in its register row."""
    import importlib

    problems = []
    if set(goldens) != {r.production_golden for r in register.values()}:
        problems.append(f"production golden files {sorted(goldens)} vs registered {sorted(r.production_golden for r in register.values())}")
    for code, registered in register.items():
        case = goldens.get(registered.production_golden)
        if case is None:
            problems.append(f"{code}: {registered.production_golden} is not a committed production golden")
            continue
        snapshot = case.get("generated_from", {}).get("production", {})
        collections = snapshot.get("collections", {})
        if snapshot.get("base_url") != PRODUCTION_BASE_URL or not snapshot.get("date") or not collections or not all(c.get("sha256") and c.get("fetched_at") for c in collections.values()):
            problems.append(f"{code}: the golden must record the production snapshot (base URL, date, every collection's fetch time and SHA-256)")
        fixture = REPO_ROOT / case.get("source_fixture", "")
        if not (case.get("source_fixture") and fixture.is_file() and hashlib.sha256(fixture.read_bytes()).hexdigest() == case.get("source_fixture_sha256")):
            problems.append(f"{code}: the golden's source fixture must be committed and match its recorded SHA-256")
        if case.get("indicator_code") != code or not all(key in case for key in ("observed_scores", "imputed_scores", "window_scores")) or not (case["observed_scores"] or case["imputed_scores"]):
            problems.append(f"{code}: the golden must hold production's observed, imputed and window scores for this indicator")
        if registered.parity not in PRODUCTION_PARITY_KINDS:
            problems.append(f"{code}: unknown parity kind {registered.parity!r}")
        if registered.preserved is not None:
            module, _, attribute = registered.preserved.rpartition(".")
            try:
                getattr(importlib.import_module(module), attribute)
            except (ImportError, AttributeError):
                problems.append(f"{code}: the superseded behaviour is not preserved at {registered.preserved}")
        if not (registered.confirmed and registered.approval):
            problems.append(f"{code}: approval not confirmed")
        text = documented.get(registered.conflict)
        if text is None:
            problems.append(f"{code}: cites {registered.conflict}, which is not in docs/methodology-conflicts.md")
        elif not ("Status: resolved" in text and "Resolution evidence:" in text and "Production precedence" in text and registered.superseded in text):
            problems.append(f"{registered.conflict}: must be resolved and record production precedence and what it supersedes ({registered.superseded})")
        if code not in registered_codes:
            problems.append(f"{code}: production precedence for an indicator that is not registered")
        if f"`{code}`" not in section or registered.conflict not in section:
            problems.append(f"{code}: must be listed under 'Production precedence' in docs/indicator-migration.md")
        row = rows.get(code)
        if row is None or Path(registered.production_golden).name not in row[1] or registered.conflict not in row[4]:
            problems.append(f"{code}: the register row must name the production golden and cite {registered.conflict}")
    return problems


def production_precedence_evidence():
    directory = HERE / PRODUCTION_PRECEDENCE_DIRECTORY
    goldens = {f"{PRODUCTION_PRECEDENCE_DIRECTORY}/{path.name}": json.loads(path.read_text()) for path in sorted(directory.glob("*_production_cases.json"))}
    section = MIGRATION.split("## Production precedence", 1)[1].split("\n## ", 1)[0] if "## Production precedence" in MIGRATION else ""
    rows = {code: register_row(code) for code in PRODUCTION_PRECEDENCE if code in INDICATOR_CASES}
    return {"register": dict(PRODUCTION_PRECEDENCE), "goldens": goldens, "documented": entries(), "section": section, "rows": rows, "registered_codes": set(registry.codes())}


def test_production_precedence_is_registered_both_ways_with_its_snapshot_and_decision():
    assert production_precedence_problems(**production_precedence_evidence()) == []


def test_the_gate_refuses_an_unregistered_or_unconfirmed_production_precedence():
    import copy
    import dataclasses

    def mutated(**changes):
        evidence = copy.deepcopy(production_precedence_evidence())
        for key, change in changes.items():
            evidence[key] = change(evidence[key])
        return production_precedence_problems(**evidence)

    assert "MSWGEN: approval not confirmed" in mutated(register=lambda r: _with(r, "MSWGEN", dataclasses.replace(r["MSWGEN"], confirmed=False)))
    assert any(p.startswith("production golden files") for p in mutated(register=lambda r: {k: v for k, v in r.items() if k != "BIODIV"}))  # an unregistered golden
    assert any("not preserved" in p for p in mutated(register=lambda r: _with(r, "BIODIV", dataclasses.replace(r["BIODIV"], preserved="sspi.indicators.biodiv.NOWHERE"))))
    assert any("unknown parity kind" in p for p in mutated(register=lambda r: _with(r, "CARBON", dataclasses.replace(r["CARBON"], parity="close enough"))))
    assert any("must be resolved and record production precedence" in p for p in mutated(documented=lambda d: _with(d, "MSWGEN-1", d["MSWGEN-1"].replace("Status: resolved", "Status: unresolved"))))
    assert any("SHA-256" in p for p in mutated(goldens=lambda g: _with(g, "production/biodiv_production_cases.json", {**g["production/biodiv_production_cases.json"], "source_fixture_sha256": "0" * 64})))
    assert any("'Production precedence'" in p for p in mutated(section=lambda s: ""))


def registry_row_imputes(code: str) -> str:
    return register_row(code)[3]


def test_conflict_entries_are_well_formed():
    found = entries()
    assert found, "no entries parsed from docs/methodology-conflicts.md"
    for identifier, text in found.items():
        status = re.findall(r"^Status: (.+)$", text, re.MULTILINE)
        assert len(status) == 1 and status[0] in STATUSES, f"{identifier}: Status must be one of {sorted(STATUSES)}, got {status}"
        for section in REQUIRED_SECTIONS:
            assert section in text, f"{identifier}: missing section {section!r}"
        index = re.search(rf"^\| {re.escape(identifier)} \| .+ \| (\w+) \|$", CONFLICTS, re.MULTILINE)
        assert index and index.group(1) == status[0], f"{identifier}: index table row missing or its status differs from the entry"


def test_conflict_entries_cite_files_that_exist():
    cited = set(re.findall(r"`((?:src|tests|docs|scripts)/[^`\s(]+)`", CONFLICTS))
    assert cited and not [p for p in cited if not (REPO_ROOT / p).exists()]


def test_nothing_is_marked_resolved_without_cited_evidence():
    for identifier, text in entries().items():
        if "Status: resolved" in text:
            assert "Resolution evidence:" in text, f"{identifier}: resolved entries must carry a 'Resolution evidence:' section"


def approved_change_problems(definitions, documented) -> list[str]:
    """Every approved change on a registered definition (``observation_adjustments``, ``replaced_imputation``) must cite
    a resolved entry with cited evidence that names the indicator's module. Empty when the gate passes."""
    problems = []
    for code, definition in definitions.items():
        module = f"src/sspi/indicators/{code.lower()}.py"
        for decision in definition.approved_changes:
            text = documented.get(decision)
            if text is None:
                problems.append(f"{code}: approved change cites {decision}, which is not an entry in docs/methodology-conflicts.md")
            elif not ("Status: resolved" in text and "Resolution evidence:" in text):
                problems.append(f"{code}: {decision} must be resolved with cited evidence before the change is registered")
            elif module not in text:
                problems.append(f"{code}: {decision} must name {module} among the new-backend files")
    return problems


def test_approved_changes_cite_resolved_decisions():
    assert approved_change_problems({code: registry.get(code) for code in registry.codes()}, entries()) == []


def test_the_gate_refuses_an_approved_change_without_a_resolved_decision():
    documented = entries()
    pubacc = registry.get("PUBACC")

    def problems(definition):
        return approved_change_problems({"PUBACC": definition}, documented)

    def capped(decision):
        return dataclasses.replace(pubacc, observation_adjustments=(Cap("WB_PUBACC", decision, upper=90),))

    assert problems(pubacc) == []
    assert problems(capped("PUBACC-99")) == ["PUBACC: approved change cites PUBACC-99, which is not an entry in docs/methodology-conflicts.md"]
    assert problems(capped("PUBACC-1")) == ["PUBACC: PUBACC-1 must be resolved with cited evidence before the change is registered"]
    assert problems(capped("MSWGEN-1")) == ["PUBACC: MSWGEN-1 must name src/sspi/indicators/pubacc.py among the new-backend files"]
    filled = dataclasses.replace(pubacc, imputation=SeriesFillThenScore(pubacc.observed_score, (2000, 2023)), replaced_imputation=ReplacedImputation("PUBACC-1", None))
    assert problems(filled) == ["PUBACC: PUBACC-1 must be resolved with cited evidence before the change is registered"]


def test_parity_runs_the_baseline_and_today_every_baseline_is_the_registered_definition():
    """The golden tests call ``registry.baseline``; while no change is approved it is the registered definition itself."""
    assert all(registry.baseline(code) is registry.get(code) for code in registry.codes() if not registry.get(code).approved_changes)
