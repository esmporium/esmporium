"""
Tests of [SpansFromBranchPoint][esmporium.requirements.SpansFromBranchPoint]

Runs here are on a `noleap` dated axis, days since 1850-01-01, so 150 years is
`150 * 365` days, and where a test needs a filenames-only range, on a monthly axis.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from esmporium.datasets import (
    InformationSource,
    TimeAxis,
    TimeDelta,
    TimePoint,
    TimeRange,
    TimeRangeRecord,
    TimeRangeStatus,
    TimeStep,
    TimeUnits,
)
from esmporium.query import Query
from esmporium.requirements import (
    Ancestors,
    EnrichmentInput,
    ExplanationStatusNotOk,
    InMemoryCatalogue,
    MissingTimeFact,
    OwnBranch,
    ParentDeclaration,
    Requirement,
    SpansFromBranchPoint,
    SpansNeedsATimeAxisError,
    SpansNotInLineageError,
    SpansOnAScopeError,
    leaf,
    requirement,
    scope,
    solve,
)

from .catalogues import MONTHLY_AXIS, recorded_range

pytest.importorskip("cftime")

DAYS = TimeAxis(TimeUnits(TimeStep.DAYS, "1850-01-01"), "noleap")
"""The axis every run below is on"""

YEAR = 365
"""Days in a `noleap` year"""

FACETS = {
    "project": "CMIP6",
    "model": "ModelA",
    "variant_label": "r1i1p1f1",
    "reporting_interval": "mon",
    "variable": "tas",
    "experiment": "abrupt-4xCO2",
}

GREGORY = SpansFromBranchPoint(role="self", at_least=TimeDelta(150, TimeStep.YEARS))
"""The check most tests attach: the first 150 years after the branch"""


def dated(start: float, end_exclusive: float, **kwargs) -> TimeRangeRecord:
    """Get a range read off the time bounds"""
    return TimeRangeRecord(
        source=InformationSource.VARIABLE_VALUES,
        status=TimeRangeStatus.RECORDED,
        range=TimeRange.from_values(start, end_exclusive, DAYS),
        is_contiguous=kwargs.get("contiguous", True),
        n_files=1,
    )


def branched_at(days: float | None, **kwargs) -> OwnBranch:
    """Get a run's own word on its branch, at `days` on its own axis"""
    return OwnBranch(
        ParentDeclaration.PARENT,
        header_read=True,
        branch_time_in_child=days,
        axis=kwargs.get("axis", DAYS),
    )


@pytest.fixture
def run(make_entry):
    """Get a factory for one run"""

    def factory(entry_id=1, **facets):
        return make_entry(entry_id, label=f"run-{entry_id}", **{**FACETS, **facets})

    return factory


def solved(entry, time_range=None, own=None, check=GREGORY, tree=None):
    """Solve a one-leaf requirement carrying `check` against one run"""
    req = requirement(
        name="ecs",
        tree=tree or leaf(Query(variable="tas"), "tas").with_constraints(check),
        group_by=("model",),
    )
    entries = entry if isinstance(entry, tuple) else (entry,)
    catalogue = InMemoryCatalogue(
        entries=entries,
        time_ranges={} if time_range is None else {entries[0].id: (time_range,)},
        own_branches={} if own is None else {entries[0].id: own},
    )
    return solve(req, catalogue)


def test_from_branch_point_passes_a_run_starting_at_its_branch(run):
    result = solved(run(), dated(0, 160 * YEAR), branched_at(0))

    assert len(result.satisfied) == 1


def test_from_branch_point_fails_a_run_starting_late(run):
    result = solved(run(), dated(20 * YEAR, 180 * YEAR), branched_at(0))

    assert len(result.unsatisfied) == 1
    assert "7300 days after it" in result.explain()


def test_from_branch_point_one_day_off_fails(run):
    # KIOST-ESM: bounds start on day 1, `branch_time_in_child` is 0.
    result = solved(run(), dated(1, 160 * YEAR), branched_at(0))

    assert len(result.unsatisfied) == 1
    assert "1 days after it" in result.explain()


def test_from_branch_point_message_suggests_a_parent_fix(run):
    result = solved(run(), dated(1, 160 * YEAR), branched_at(0))

    assert "a `ParentFix` stating `branch_time_in_child` corrects" in result.explain()


def test_from_branch_point_parent_fix_corrects_branch_time(run):
    # CMCC-CM2-HR4 publishes 0, its data starts 1913-01: a fix stating 22995 passes.
    fixed = branched_at(22995)

    result = solved(run(), dated(22995, 22995 + 150 * YEAR), fixed)

    assert len(result.satisfied) == 1


def test_from_branch_point_too_short(run):
    result = solved(run(), dated(0, 100 * YEAR), branched_at(0))

    assert len(result.unsatisfied) == 1
    assert "shorter than the 150 years from its branch required" in result.explain()


def test_from_branch_point_degrades_below_ideal(run):
    check = SpansFromBranchPoint(
        role="self",
        at_least=TimeDelta(140, TimeStep.YEARS),
        ideal_at_least=TimeDelta(150, TimeStep.YEARS),
    )

    result = solved(run(), dated(0, 145 * YEAR), branched_at(0), check=check)

    assert len(result.satisfied) == 1
    assert "shorter than the 150 years wanted" in result.explain()


def test_from_branch_point_cmip5_states_the_assumption(run):
    cmip5 = run(project="CMIP5")

    result = solved(cmip5, recorded_range(0, 150 * 12, MONTHLY_AXIS), branched_at(None))

    (solution,) = result.satisfied.values()
    assert any("assumed to start at its branch" in note for note in solution.notes)


def test_from_branch_point_needs_branch_points(run):
    result = solved(run(), dated(0, 160 * YEAR))

    (group,) = result.couldnt_answer.values()
    assert group.status is ExplanationStatusNotOk.NEEDS_ENRICHMENT
    assert result.enrich_by_id_inputs == (
        EnrichmentInput(dataset_version_id=1, missing=MissingTimeFact.BRANCH_POINT),
    )


def test_from_branch_point_needs_no_parent_found(run, make_entry):
    # An `Ancestors` lineage whose parent was never looked for: the run's own header
    # is enough, so no `NEEDS_FIND_PARENTS`.
    tree = (
        leaf(Query(variable="tas"), "tas")
        .where(Query(experiment="abrupt-4xCO2"))
        .with_lineage(Ancestors(until=Query(experiment="piControl"), role="control"))
        .with_constraints(GREGORY)
    )
    result = solved(run(), dated(0, 160 * YEAR), branched_at(0), tree=tree)

    statuses = {group.status for group in result.couldnt_answer.values()}
    assert statuses == {ExplanationStatusNotOk.NEEDS_FIND_PARENTS}
    assert "SpansFromBranchPoint" not in result.explain()


def test_from_branch_point_root_run_fails(run):
    own = OwnBranch(ParentDeclaration.NO_PARENT, header_read=True)

    result = solved(run(), dated(0, 160 * YEAR), own)

    assert len(result.unsatisfied) == 1
    assert "says it has no parent" in result.explain()


def test_from_branch_point_header_without_branch_time_fails(run):
    result = solved(run(), dated(0, 160 * YEAR), branched_at(None))

    assert len(result.unsatisfied) == 1
    assert "header publishes no `branch_time_in_child`" in result.explain()


def test_from_branch_point_filenames_only_compares_to_the_month(run):
    # January 1850 on a monthly axis is day 0: the same instant as the branch.
    months = recorded_range(
        TimePoint.from_year_and_month(MONTHLY_AXIS, year=1850, month=1).value,
        TimePoint.from_year_and_month(MONTHLY_AXIS, year=2000, month=1).value,
        MONTHLY_AXIS,
        source=InformationSource.FILENAME,
    )

    result = solved(run(), months, branched_at(0))

    (solution,) = result.satisfied.values()
    assert any("compared with its branch to the month" in n for n in solution.notes)


def test_from_branch_point_on_a_plain_leaf_refuses_other_names():
    with pytest.raises(SpansNotInLineageError):
        requirement(
            name="x",
            group_by=("model",),
            tree=leaf(Query(variable="tas"), "tas").with_constraints(
                SpansFromBranchPoint(
                    role="control", at_least=TimeDelta(150, TimeStep.YEARS)
                )
            ),
        )


def test_from_branch_point_refused_on_an_fx_only_leaf():
    with pytest.raises(SpansNeedsATimeAxisError):
        leaf(
            Query(variable="areacella", reporting_interval="fx", project="CMIP6"),
            "areacella",
        ).with_constraints(GREGORY)


def test_from_branch_point_refused_as_a_scope_constraint():
    with pytest.raises(SpansOnAScopeError):
        scope("s", leaf(Query(variable="tas"), "tas"), constraints=[GREGORY])


def test_from_branch_point_requires_a_positive_length():
    with pytest.raises(ValidationError, match="positive length"):
        SpansFromBranchPoint(role="self", at_least=TimeDelta(0, TimeStep.YEARS))


def test_from_branch_point_round_trips():
    req = requirement(
        name="ecs",
        tree=leaf(Query(variable="tas"), "tas").with_constraints(GREGORY),
        group_by=("model",),
    )

    reloaded = Requirement.model_validate_json(req.model_dump_json())

    assert reloaded == req
    assert reloaded.requirement_hash() == req.requirement_hash()
