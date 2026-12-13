"""
Tests of which recorded range and branch point answer a coverage check
"""

from __future__ import annotations

import pytest

from esmporium.datasets import (
    BranchPoint,
    InformationSource,
    NoRangeOnARecordedRowError,
    TimeAxis,
    TimeDelta,
    TimePoint,
    TimeRange,
    TimeRangeRecord,
    TimeRangeStatus,
    TimeStep,
    TimeUnits,
    branch_point_on,
    preferred_time_range,
)

MONTHS = TimeAxis(TimeUnits(TimeStep.MONTHS))
YEARS = TimeAxis(TimeUnits(TimeStep.YEARS))
SIX_MONTHS = TimeDelta(6, TimeStep.MONTHS)
NOLEAP_1850 = TimeAxis(TimeUnits(TimeStep.DAYS, "1850-01-01"), "noleap")


def recorded(
    source: InformationSource,
    axis: TimeAxis = MONTHS,
    *,
    contiguous: bool | None = True,
) -> TimeRangeRecord:
    """Get a record of a range on `axis`, from `source`"""
    return TimeRangeRecord(
        source=source,
        status=TimeRangeStatus.RECORDED,
        range=TimeRange.from_values(1, 1981, axis),
        is_contiguous=contiguous,
        n_files=1 if contiguous is not None else None,
    )


def test_the_most_trusted_source_answers():
    filename = recorded(InformationSource.FILENAME)
    values = recorded(InformationSource.VARIABLE_VALUES)

    assert preferred_time_range([filename, values], wanted=()) == values


def test_a_natural_range_answers_before_a_more_trusted_dated_one():
    # A requirement is in years or months, which a natural axis answers with no
    # calendar arithmetic, and branch points are derived on the natural axes.
    dated = recorded(InformationSource.VARIABLE_VALUES, NOLEAP_1850)
    natural = recorded(InformationSource.FILENAME)

    assert preferred_time_range([dated, natural], wanted=()) == natural


def test_a_dated_range_answers_when_it_is_all_there_is():
    dated = recorded(InformationSource.VARIABLE_VALUES, NOLEAP_1850)

    assert preferred_time_range([dated], wanted=()) == dated


def test_a_search_record_never_answers():
    # It cannot see the files, so it cannot say there is no gap between them.
    assert (
        preferred_time_range(
            [recorded(InformationSource.SEARCH_RECORD, contiguous=None)], wanted=()
        )
        is None
    )


def test_a_record_of_no_range_never_answers():
    nothing = TimeRangeRecord(
        source=InformationSource.FILENAME, status=TimeRangeStatus.NEEDS_A_CALENDAR
    )

    assert preferred_time_range([nothing], wanted=()) is None


def test_a_count_of_years_cannot_answer_six_months():
    """
    Which row answers depends on what is asked of it

    The yearly case which used to go round in a circle: six months is not a position
    on a count of years, so the dated range off the time bounds answers instead.
    """
    yearly = recorded(InformationSource.VARIABLE_VALUES, YEARS)
    dated = recorded(InformationSource.VARIABLE_VALUES, NOLEAP_1850)

    assert preferred_time_range([yearly, dated], wanted=[SIX_MONTHS]) == dated
    assert preferred_time_range([yearly], wanted=[SIX_MONTHS]) is None


def test_a_count_of_years_answers_whole_years_of_months():
    yearly = recorded(InformationSource.FILENAME, YEARS)

    assert (
        preferred_time_range([yearly], wanted=[TimeDelta(24, TimeStep.MONTHS)])
        == yearly
    )


def test_a_count_of_months_answers_years_and_months():
    monthly = recorded(InformationSource.FILENAME)
    wanted = [SIX_MONTHS, TimeDelta(20, TimeStep.YEARS)]

    assert preferred_time_range([monthly], wanted=wanted) == monthly


@pytest.mark.parametrize(
    ("status", "time_range"),
    [
        (TimeRangeStatus.RECORDED, None),
        (TimeRangeStatus.UNREADABLE, TimeRange.from_values(1, 2, MONTHS)),
    ],
)
def test_a_range_is_given_exactly_when_one_was_recorded(status, time_range):
    with pytest.raises(NoRangeOnARecordedRowError):
        TimeRangeRecord(
            source=InformationSource.FILENAME, status=status, range=time_range
        )


def test_the_branch_point_on_the_chosen_axes_is_picked():
    dated = BranchPoint(
        in_parent=TimePoint(3650.0, NOLEAP_1850), in_child=TimePoint(0.0, NOLEAP_1850)
    )
    natural = BranchPoint(
        in_parent=TimePoint(121, MONTHS), in_child=TimePoint(1, MONTHS)
    )

    assert branch_point_on([dated, natural], child=MONTHS, parent=MONTHS) == natural
    assert (
        branch_point_on([dated, natural], child=NOLEAP_1850, parent=NOLEAP_1850)
        == dated
    )


def test_a_branch_point_with_no_child_end_matches_on_its_parent_end():
    # CMIP5, which publishes no `branch_time_in_child`.
    cmip5 = BranchPoint(in_parent=TimePoint(121, MONTHS))

    assert branch_point_on([cmip5], child=MONTHS, parent=MONTHS) == cmip5


def test_a_branch_point_off_the_chosen_axes_is_still_handed_back():
    # So the check reports it as off its runs' axes, rather than as never recorded.
    dated = BranchPoint(in_parent=TimePoint(3650.0, NOLEAP_1850))

    assert branch_point_on([dated], child=MONTHS, parent=MONTHS) == dated


def test_no_branch_point_is_none():
    assert branch_point_on([], child=MONTHS, parent=MONTHS) is None
