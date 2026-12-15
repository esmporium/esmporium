"""
Tests of [SameTimeRange][esmporium.requirements.SameTimeRange], and of the scopes it
is attached to

Everything here is in **years** on a yearly axis unless the test says otherwise, so the
numbers in a range are the years in its message: data from 1850 to 1999 is
`recorded_range(1850, 2000)`, half-open.
"""

from __future__ import annotations

import re

import pytest
from pydantic import ValidationError

from esmporium.datasets import (
    InformationSource,
    TimeAxis,
    TimeRange,
    TimeRangeRecord,
    TimeRangeStatus,
    TimeStep,
    TimeUnits,
)
from esmporium.query import Query
from esmporium.requirements import (
    Cardinality,
    EnrichmentInput,
    ExplanationStatusNotOk,
    MissingTimeFact,
    SameTimeRange,
    SameTimeRangeOnALeafError,
    SameTimeRangeUnknownRolesError,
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

GROUP_BY = ("model", "variant_label")
"""What these tests group by, as the other requirements tests do"""

FACETS = {
    "model": "ModelA",
    "variant_label": "r1i1p1f1",
    "reporting_interval": "mon",
}
"""Values every dataset below shares, so that they all fall in one group"""

TAS_AND_RLUT = SameTimeRange(roles=("tas", "rlut"))
"""The check most tests attach: warming and outgoing longwave over the same years"""


def gregory(experiment: str = "abrupt-4xCO2") -> object:
    """Get two leaves from one experiment, for a scope to hold"""
    return all_of(
        leaf(Query(variable="tas"), "tas"),
        leaf(Query(variable="rlut"), "rlut"),
    ).where(Query(experiment=experiment))


def one_scope(constraints=(TAS_AND_RLUT,)):
    """Get a requirement with one scope, `abrupt4x`, carrying `constraints`"""
    return requirement(
        name="gregory",
        tree=scope("abrupt4x", gregory(), constraints=constraints),
        group_by=GROUP_BY,
    )


@pytest.fixture
def entries(make_entry):
    """Get a factory for datasets of the variables and experiments named"""

    def factory(*wanted):
        return tuple(
            make_entry(
                index,
                variable=variable,
                experiment=experiment,
                label=f"{experiment}.{variable}",
                **FACETS,
            )
            for index, (variable, experiment) in enumerate(wanted, start=1)
        )

    return factory


def abrupt4x(entries):
    """Get tas (#1) and rlut (#2) from abrupt-4xCO2"""
    return entries(("tas", "abrupt-4xCO2"), ("rlut", "abrupt-4xCO2"))


# ------------------------------------------------------------- the three outcomes


def test_scope_carries_cross_leaf_constraints(entries):
    catalogue = catalogue_with_time_info(
        abrupt4x(entries),
        time_ranges={
            1: recorded_range(1850, 2000, YEARLY_AXIS),
            2: recorded_range(1850, 2000, YEARLY_AXIS),
        },
    )

    result = solve(one_scope(), catalogue)

    (solution,) = result.satisfied.values()
    assert set(solution.roles) == {"abrupt4x.tas", "abrupt4x.rlut"}
    assert solution.notes == ()


def test_cross_leaf_constraint_degrades_when_periods_differ(entries):
    catalogue = catalogue_with_time_info(
        abrupt4x(entries),
        time_ranges={
            1: recorded_range(1850, 2000, YEARLY_AXIS),
            2: recorded_range(1850, 1990, YEARLY_AXIS),
        },
    )

    result = solve(one_scope(), catalogue)

    (solution,) = result.satisfied.values()
    assert solution.notes == (
        "abrupt4x: SameTimeRange: they share only 1850 to 1989: "
        "tas (#1) 1850 to 1999; rlut (#2) 1850 to 1989",
    )


@pytest.mark.parametrize(
    "rlut_range",
    [
        pytest.param((1900, 1950), id="disjoint"),
        # Half-open, so a run ending where the next starts shares no year with it.
        pytest.param((1800, 1850), id="touching"),
    ],
)
def test_cross_leaf_constraint_fails_when_periods_are_disjoint(entries, rlut_range):
    catalogue = catalogue_with_time_info(
        abrupt4x(entries),
        time_ranges={
            1: recorded_range(1850, 1900, YEARLY_AXIS),
            2: recorded_range(*rlut_range, YEARLY_AXIS),
        },
    )

    result = solve(one_scope(), catalogue)

    (group,) = result.unsatisfied.values()
    assert "SameTimeRange: no period is in all of them" in result.explain()
    assert group.explanation.parts[0].subject == "abrupt4x"


def test_monthly_ranges_are_named_by_year_and_month(entries):
    catalogue = catalogue_with_time_info(
        abrupt4x(entries),
        time_ranges={
            1: recorded_range(22189, 22189 + 1800, MONTHLY_AXIS),
            2: recorded_range(22189, 22189 + 1680, MONTHLY_AXIS),
        },
    )

    (solution,) = solve(one_scope(), catalogue).satisfied.values()

    assert "they share only 1850-01 to 1989-12" in solution.notes[0]


# ------------------------------------------------------------ what it is scoped to


def test_cross_leaf_constraint_is_scoped_to_its_scope(entries):
    # The same two roles in two scopes. The abrupt-2xCO2 pair disagrees, so its
    # optional scope is dropped, while abrupt-4xCO2's, which agrees, is used: each
    # check sees its own scope's `tas` and `rlut`, and nothing of the other's.
    tree = all_of(
        scope("abrupt4x", gregory("abrupt-4xCO2"), constraints=[TAS_AND_RLUT]),
        optional(
            scope("abrupt2x", gregory("abrupt-2xCO2"), constraints=[TAS_AND_RLUT])
        ),
    )
    catalogue = catalogue_with_time_info(
        entries(
            ("tas", "abrupt-4xCO2"),
            ("rlut", "abrupt-4xCO2"),
            ("tas", "abrupt-2xCO2"),
            ("rlut", "abrupt-2xCO2"),
        ),
        time_ranges={
            1: recorded_range(1850, 2000, YEARLY_AXIS),
            2: recorded_range(1850, 2000, YEARLY_AXIS),
            3: recorded_range(1850, 1900, YEARLY_AXIS),
            4: recorded_range(1900, 1950, YEARLY_AXIS),
        },
    )

    result = solve(requirement(name="gregory", tree=tree, group_by=GROUP_BY), catalogue)

    (solution,) = result.satisfied.values()
    assert set(solution.roles) == {"abrupt4x.tas", "abrupt4x.rlut"}
    assert solution.notes[0].startswith(
        "optional(abrupt2x) absent: abrupt2x: SameTimeRange: no period is in all"
    )


def test_cross_leaf_constraint_on_the_requirement_sees_every_scope(entries):
    tree = all_of(
        scope("abrupt4x", gregory("abrupt-4xCO2")),
        scope("abrupt2x", gregory("abrupt-2xCO2")),
    )
    catalogue = catalogue_with_time_info(
        entries(
            ("tas", "abrupt-4xCO2"),
            ("rlut", "abrupt-4xCO2"),
            ("tas", "abrupt-2xCO2"),
            ("rlut", "abrupt-2xCO2"),
        ),
        time_ranges={
            entry_id: recorded_range(1850, 2000, YEARLY_AXIS) for entry_id in (1, 2, 3)
        }
        | {4: recorded_range(1850, 1950, YEARLY_AXIS)},
    )

    result = solve(
        requirement(
            name="gregory",
            tree=tree,
            group_by=GROUP_BY,
            constraints=[SameTimeRange(roles=("abrupt4x.tas", "abrupt2x.rlut"))],
        ),
        catalogue,
    )

    (solution,) = result.satisfied.values()
    assert solution.notes == (
        "model=ModelA, variant_label=r1i1p1f1: SameTimeRange: they share only "
        "1850 to 1949: abrupt4x.tas (#1) 1850 to 1999; abrupt2x.rlut (#4) 1850 to "
        "1949",
    )


def test_a_role_left_unfilled_is_not_compared(entries):
    tree = all_of(
        leaf(Query(variable="tas"), "tas"),
        optional(leaf(Query(variable="rlut"), "rlut")),
    ).where(Query(experiment="abrupt-4xCO2"))
    catalogue = catalogue_with_time_info(
        entries(("tas", "abrupt-4xCO2")),
        time_ranges={1: recorded_range(1850, 2000, YEARLY_AXIS)},
    )

    result = solve(
        requirement(
            name="gregory",
            tree=scope("abrupt4x", tree, constraints=[TAS_AND_RLUT]),
            group_by=GROUP_BY,
        ),
        catalogue,
    )

    (solution,) = result.satisfied.values()
    assert "abrupt4x: SameTimeRange: 'rlut' is not filled, so not compared" in (
        solution.notes
    )


def test_every_dataset_in_a_role_is_compared(entries, make_entry):
    # With `Cardinality.ALL` one role holds several datasets, so one role on its own
    # is a check that they agree.
    catalogue = catalogue_with_time_info(
        (
            make_entry(1, variable="tas", experiment="abrupt-4xCO2", **FACETS),
            make_entry(
                2,
                variable="tas",
                experiment="abrupt-4xCO2",
                grid_label="gr",
                **FACETS,
            ),
        ),
        time_ranges={
            1: recorded_range(1850, 2000, YEARLY_AXIS),
            2: recorded_range(1950, 2100, YEARLY_AXIS),
        },
    )
    tas = leaf(Query(variable="tas", experiment="abrupt-4xCO2"), "tas")

    result = solve(
        requirement(
            name="every-grid",
            tree=scope("abrupt4x", tas, constraints=[SameTimeRange(roles=("tas",))]),
            group_by=GROUP_BY,
            cardinality=Cardinality.ALL,
        ),
        catalogue,
    )

    (solution,) = result.satisfied.values()
    assert "tas (#1) 1850 to 1999; tas (#2) 1950 to 2099" in solution.notes[0]


# -------------------------------------------------------- what it cannot compare


def test_a_gap_fails(entries):
    catalogue = catalogue_with_time_info(
        abrupt4x(entries),
        time_ranges={
            1: recorded_range(1850, 2000, YEARLY_AXIS),
            2: recorded_range(1850, 2000, YEARLY_AXIS, contiguous=False),
        },
    )

    result = solve(one_scope(), catalogue)

    assert len(result.unsatisfied) == 1
    assert "rlut (#2) has a gap between files" in result.explain()


def test_an_unrecorded_range_needs_enrichment(entries):
    catalogue = catalogue_with_time_info(
        abrupt4x(entries),
        time_ranges={1: recorded_range(1850, 2000, YEARLY_AXIS)},
    )

    result = solve(one_scope(), catalogue)

    (group,) = result.couldnt_answer.values()
    assert group.status is ExplanationStatusNotOk.NEEDS_ENRICHMENT
    assert result.enrich_by_id_inputs == (
        EnrichmentInput(dataset_version_id=2, missing=MissingTimeFact.TIME_RANGE),
    )
    assert "whether they span the same period is not yet known" in result.explain()


def test_different_calendars_fail(entries):
    def dated(calendar):
        axis = TimeAxis(TimeUnits(TimeStep.DAYS, "1850-01-01"), calendar)
        return TimeRangeRecord(
            source=InformationSource.VARIABLE_VALUES,
            status=TimeRangeStatus.RECORDED,
            range=TimeRange.from_values(0, 36500, axis),
            is_contiguous=True,
            n_files=1,
        )

    catalogue = catalogue_with_time_info(
        abrupt4x(entries),
        time_ranges={1: dated("noleap"), 2: dated("360_day")},
    )

    result = solve(one_scope(), catalogue)

    assert len(result.unsatisfied) == 1
    assert "are on different calendars" in result.explain()


def test_months_against_years_is_a_missing_feature(entries):
    catalogue = catalogue_with_time_info(
        abrupt4x(entries),
        time_ranges={
            1: recorded_range(22189, 23989, MONTHLY_AXIS),
            2: recorded_range(1850, 2000, YEARLY_AXIS),
        },
    )

    result = solve(one_scope(), catalogue)

    (group,) = result.couldnt_answer.values()
    assert group.status is ExplanationStatusNotOk.MISSING_FEATURE_PLEASE_RAISE_ISSUE
    assert "count time in different steps ('months' and 'years')" in result.explain()


# ------------------------------------------------------- refused when it is built


def test_refused_on_a_leaf():
    with pytest.raises(SameTimeRangeOnALeafError, match="attached to the leaf 'tas'"):
        leaf(Query(variable="tas"), "tas").with_constraints(TAS_AND_RLUT)


def test_refused_when_pushed_down_from_above():
    # `.with_constraints()` reaches every leaf, where a comparison has nothing to
    # compare, so it is refused there rather than passing without comparing anything.
    with pytest.raises(SameTimeRangeOnALeafError):
        gregory().with_constraints(TAS_AND_RLUT)


def test_refused_when_a_role_is_not_in_its_scope():
    with pytest.raises(
        SameTimeRangeUnknownRolesError,
        match=re.escape("names 'abrupt4x.tas', which nothing where it is attached"),
    ):
        scope(
            "abrupt4x",
            gregory(),
            constraints=[SameTimeRange(roles=("abrupt4x.tas", "rlut"))],
        )


def test_refused_when_a_role_is_not_in_its_requirement():
    with pytest.raises(SameTimeRangeUnknownRolesError, match="'rsut'"):
        requirement(
            name="gregory",
            tree=gregory(),
            group_by=GROUP_BY,
            constraints=[SameTimeRange(roles=("tas", "rsut"))],
        )


def test_a_role_named_twice_is_refused():
    with pytest.raises(ValidationError, match="names 'tas' more than once"):
        SameTimeRange(roles=("tas", "rlut", "tas"))


def test_round_trips_with_its_requirement():
    original = one_scope()

    loaded = type(original).model_validate_json(original.model_dump_json())

    assert loaded == original
    assert loaded.requirement_hash() == original.requirement_hash()
