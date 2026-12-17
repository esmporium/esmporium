"""
Tests of [Spans][esmporium.requirements.Spans]: one dataset has to be at least so long

Ranges are on a yearly axis unless a test says otherwise, so data from 1850 to 1999 is
`recorded_range(1850, 2000, YEARLY_AXIS)`, half-open.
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
    MissingTimeFact,
    Requirement,
    Sibling,
    Spans,
    SpansNeedsATimeAxisError,
    SpansNotInLineageError,
    SpansOnAScopeError,
    all_of,
    leaf,
    optional,
    requirement,
    scope,
    solve,
)

from .catalogues import (
    MONTHLY_AXIS,
    YEARLY_AXIS,
    catalogue_with_time_info,
    recorded_range,
)

FACETS = {
    "project": "CMIP6",
    "model": "ModelA",
    "variant_label": "r1i1p1f1",
    "reporting_interval": "mon",
    "variable": "tas",
}
"""Values every dataset below shares, so that they all fall in one group"""

THIRTY_YEARS = Spans(role="self", at_least=TimeDelta(30, TimeStep.YEARS))
"""The check most tests attach"""

MONTHS = TimeAxis(TimeUnits(TimeStep.MONTHS))


@pytest.fixture
def entry(make_entry):
    """Get a factory for one dataset, in abrupt-4xCO2 unless told otherwise"""

    def factory(entry_id, experiment="abrupt-4xCO2", **facets):
        return make_entry(
            entry_id,
            label=f"{experiment}-{entry_id}",
            **{**FACETS, "experiment": experiment, **facets},
        )

    return factory


def one_leaf(check: Spans = THIRTY_YEARS, **kwargs) -> Requirement:
    """Get a requirement with one leaf, `tas`, carrying `check`"""
    return requirement(
        name="spans",
        tree=leaf(Query(variable="tas"), "tas").with_constraints(check),
        group_by=("model",),
        **kwargs,
    )


def years(start: int, end_exclusive: int, **kwargs) -> TimeRangeRecord:
    """Get a range in years"""
    return recorded_range(start, end_exclusive, YEARLY_AXIS, **kwargs)


def dated(start: float, end_exclusive: float) -> TimeRangeRecord:
    """Get a range read off the time bounds, in days since 1850-01-01, `noleap`"""
    axis = TimeAxis(TimeUnits(TimeStep.DAYS, "1850-01-01"), "noleap")
    return TimeRangeRecord(
        source=InformationSource.VARIABLE_VALUES,
        status=TimeRangeStatus.RECORDED,
        range=TimeRange.from_values(start, end_exclusive, axis),
        is_contiguous=True,
        n_files=1,
    )


# ------------------------------------------------------------------- the outcomes


def test_spans_passes_a_long_enough_dataset(entry):
    catalogue = catalogue_with_time_info((entry(1),), time_ranges={1: years(1, 31)})

    result = solve(one_leaf(), catalogue)

    assert len(result.satisfied) == 1


def test_spans_fails_naming_the_length(entry):
    catalogue = catalogue_with_time_info((entry(1),), time_ranges={1: years(1, 21)})

    result = solve(one_leaf(), catalogue)

    assert len(result.unsatisfied) == 1
    explained = result.explain()
    assert "tas (#1) runs 1 to 20" in explained
    assert "shorter than the 30 years required" in explained


def test_spans_degrades_between_at_least_and_ideal(entry):
    check = Spans(
        role="self",
        at_least=TimeDelta(30, TimeStep.YEARS),
        ideal_at_least=TimeDelta(50, TimeStep.YEARS),
    )
    catalogue = catalogue_with_time_info((entry(1),), time_ranges={1: years(1, 41)})

    result = solve(one_leaf(check), catalogue)

    assert len(result.satisfied) == 1
    assert "shorter than the 50 years wanted" in result.explain()


def test_spans_asks_for_enrichment_without_a_range(entry):
    catalogue = catalogue_with_time_info((entry(1),))

    result = solve(one_leaf(), catalogue)

    (group,) = result.couldnt_answer.values()
    assert group.status is ExplanationStatusNotOk.NEEDS_ENRICHMENT
    assert result.enrich_by_id_inputs == (
        EnrichmentInput(dataset_version_id=1, missing=MissingTimeFact.TIME_RANGE),
    )
    assert "whether it is long enough is not yet known" in result.explain()


def test_spans_fails_on_a_gap(entry):
    catalogue = catalogue_with_time_info(
        (entry(1),), time_ranges={1: years(1, 101, contiguous=False)}
    )

    result = solve(one_leaf(), catalogue)

    assert len(result.unsatisfied) == 1
    assert "has a gap between files" in result.explain()


def test_spans_fails_on_a_climatology(entry):
    climatology = TimeRangeRecord(
        source=InformationSource.VARIABLE_VALUES,
        status=TimeRangeStatus.CLIMATOLOGY,
    )
    catalogue = catalogue_with_time_info((entry(1),), time_ranges={1: climatology})

    result = solve(one_leaf(), catalogue)

    assert len(result.unsatisfied) == 1
    assert "climatology" in result.explain()


def test_spans_360_months_is_30_years(entry):
    catalogue = catalogue_with_time_info(
        (entry(1),), time_ranges={1: recorded_range(0, 360, MONTHLY_AXIS)}
    )

    assert len(solve(one_leaf(), catalogue).satisfied) == 1

    short = catalogue_with_time_info(
        (entry(1),), time_ranges={1: recorded_range(0, 359, MONTHLY_AXIS)}
    )

    assert len(solve(one_leaf(), short).unsatisfied) == 1


@pytest.mark.usefixtures("needs_cftime")
def test_spans_dated_axis_anchors_at_start(entry):
    # 30 noleap years from 1850-01-01 is 30 * 365 days.
    catalogue = catalogue_with_time_info(
        (entry(1),), time_ranges={1: dated(0, 30 * 365)}
    )

    assert len(solve(one_leaf(), catalogue).satisfied) == 1

    short = catalogue_with_time_info(
        (entry(1),), time_ranges={1: dated(0, 30 * 365 - 1)}
    )

    assert len(solve(one_leaf(), short).unsatisfied) == 1


# ------------------------------------------------------------------- which dataset


def test_spans_on_a_plain_leaf(entry):
    catalogue = catalogue_with_time_info(
        (entry(1), entry(2, model="ModelB")),
        time_ranges={1: years(1, 31), 2: years(1, 11)},
    )

    result = solve(one_leaf(), catalogue)

    assert len(result.satisfied) == 1
    assert len(result.unsatisfied) == 1


def test_spans_on_a_sibling_measures_the_sibling(entry):
    tree = (
        leaf(Query(variable="tas"), "tas")
        .where(Query(experiment="piClim-4xCO2"))
        .with_lineage(Sibling(query=Query(experiment="piClim-control"), role="control"))
        .with_constraints(Spans(role="control", at_least=TimeDelta(30, TimeStep.YEARS)))
    )
    req = requirement(name="erf", tree=tree, group_by=("model",))
    catalogue = catalogue_with_time_info(
        (entry(1, "piClim-4xCO2"), entry(2, "piClim-control")),
        time_ranges={1: years(1, 2), 2: years(1, 21)},
    )

    result = solve(req, catalogue)

    assert len(result.unsatisfied) == 1
    assert "control.tas (#2) runs 1 to 20" in result.explain()


def test_spans_on_an_ancestor_end(entry):
    tree = (
        leaf(Query(variable="tas"), "tas")
        .where(Query(experiment="historical"))
        .with_lineage(Ancestors(until=Query(experiment="piControl"), role="control"))
        .with_constraints(Spans(role="end", at_least=TimeDelta(500, TimeStep.YEARS)))
    )
    req = requirement(name="long-control", tree=tree, group_by=("model",))
    catalogue = catalogue_with_time_info(
        (entry(1, "historical"), entry(2, "piControl")),
        parents={1: 2, 2: None},
        time_ranges={1: years(1850, 2015), 2: years(1, 401)},
    )

    result = solve(req, catalogue)

    assert len(result.unsatisfied) == 1
    assert "control.tas (#2) runs 1 to 400" in result.explain()


def test_spans_failing_on_optional_abrupt2x_drops_it(entry):
    abrupt2x = scope(
        "abrupt2x",
        leaf(Query(variable="tas"), "tas").where(Query(experiment="abrupt-2xCO2")),
    ).with_constraints(Spans(role="self", at_least=TimeDelta(150, TimeStep.YEARS)))
    req = requirement(
        name="ecs",
        tree=all_of(
            leaf(Query(variable="tas"), "tas4x").where(
                Query(experiment="abrupt-4xCO2")
            ),
            optional(abrupt2x),
        ),
        group_by=("model",),
    )
    catalogue = catalogue_with_time_info(
        (entry(1), entry(2, "abrupt-2xCO2")),
        time_ranges={1: years(1, 151), 2: years(1, 101)},
    )

    result = solve(req, catalogue)

    assert len(result.satisfied) == 1
    (group,) = result.satisfied.values()
    assert "abrupt2x.tas" not in group.roles


# ------------------------------------------------------------------ refused when built


def test_spans_refused_on_an_fx_only_leaf():
    with pytest.raises(SpansNeedsATimeAxisError, match="has no time axis"):
        leaf(
            Query(variable="areacella", reporting_interval="fx", project="CMIP6"),
            "areacella",
        ).with_constraints(THIRTY_YEARS)


def test_spans_refused_as_a_scope_constraint():
    with pytest.raises(SpansOnAScopeError, match="with_constraints"):
        scope("s", leaf(Query(variable="tas"), "tas"), constraints=[THIRTY_YEARS])


def test_spans_naming_a_lineage_member_on_a_plain_leaf_refused():
    with pytest.raises(SpansNotInLineageError, match="'control'"):
        one_leaf(Spans(role="control", at_least=TimeDelta(30, TimeStep.YEARS)))


def test_spans_requires_a_positive_length():
    with pytest.raises(ValidationError, match="positive length"):
        Spans(role="self", at_least=TimeDelta(0, TimeStep.YEARS))


def test_spans_ideal_shorter_than_required_refused():
    with pytest.raises(ValidationError, match="shorter than `at_least`"):
        Spans(
            role="self",
            at_least=TimeDelta(30, TimeStep.YEARS),
            ideal_at_least=TimeDelta(300, TimeStep.MONTHS),
        )


# ------------------------------------------------------------------------ windows


def window(start_year: int, end_year: int) -> tuple[TimePoint, TimePoint]:
    """Get a window of whole years on a monthly axis, half-open"""
    return (
        TimePoint.from_year_and_month(MONTHS, year=start_year, month=1),
        TimePoint.from_year_and_month(MONTHS, year=end_year, month=1),
    )


def in_window(at_least: int = 20) -> Spans:
    """Get a check for `at_least` years inside 1995 to 2014"""
    return Spans(
        role="self",
        at_least=TimeDelta(at_least, TimeStep.YEARS),
        within=window(1995, 2015),
    )


def monthly(start_year: int, end_year: int) -> TimeRangeRecord:
    """Get a monthly range of whole years, `end_year` excluded"""
    return recorded_range(
        TimePoint.from_year_and_month(MONTHS, year=start_year, month=1).value,
        TimePoint.from_year_and_month(MONTHS, year=end_year, month=1).value,
        MONTHLY_AXIS,
    )


def test_spans_window_contains(entry):
    whole = catalogue_with_time_info(
        (entry(1, "historical"),), time_ranges={1: monthly(1850, 2015)}
    )
    late = catalogue_with_time_info(
        (entry(1, "historical"),), time_ranges={1: monthly(2000, 2015)}
    )

    assert len(solve(one_leaf(in_window()), whole).satisfied) == 1
    result = solve(one_leaf(in_window()), late)
    assert len(result.unsatisfied) == 1
    assert "inside 1995-01 to 2014-12" in result.explain()


def test_spans_window_outside_the_range_fails(entry):
    catalogue = catalogue_with_time_info(
        (entry(1, "historical"),), time_ranges={1: monthly(1850, 1950)}
    )

    result = solve(one_leaf(in_window()), catalogue)

    assert len(result.unsatisfied) == 1
    assert "has nothing inside the window 1995-01 to 2014-12" in result.explain()


def test_spans_window_points_on_different_axes_refused():
    with pytest.raises(ValidationError, match="different axes"):
        Spans(
            role="self",
            at_least=TimeDelta(20, TimeStep.YEARS),
            within=(TimePoint(1995, YEARLY_AXIS), window(1995, 2015)[1]),
        )


def test_spans_window_on_an_incomparable_axis_is_missing_feature(entry):
    catalogue = catalogue_with_time_info(
        (entry(1, "historical"),), time_ranges={1: years(1850, 2015)}
    )

    result = solve(one_leaf(in_window()), catalogue)

    (group,) = result.couldnt_answer.values()
    assert group.status is ExplanationStatusNotOk.MISSING_FEATURE_PLEASE_RAISE_ISSUE
    assert "no range recorded on an axis comparable with the window's" in (
        result.explain()
    )


@pytest.mark.usefixtures("needs_cftime")
def test_spans_window_on_a_dated_axis(entry):
    axis = TimeAxis(TimeUnits(TimeStep.DAYS, "1850-01-01"), "noleap")
    check = Spans(
        role="self",
        at_least=TimeDelta(1, TimeStep.YEARS),
        within=(TimePoint(365 * 10, axis), TimePoint(365 * 12, axis)),
    )
    catalogue = catalogue_with_time_info(
        (entry(1, "historical"),), time_ranges={1: dated(365 * 11 + 10, 365 * 20)}
    )

    result = solve(one_leaf(check), catalogue)

    assert len(result.unsatisfied) == 1


def test_spans_window_round_trips():
    req = one_leaf(in_window())

    reloaded = Requirement.model_validate_json(req.model_dump_json())

    assert reloaded == req
    assert reloaded.requirement_hash() == req.requirement_hash()
