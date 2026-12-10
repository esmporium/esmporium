"""
Tests of comparing what two sources say, so that a disagreement is found

The three cases worth testing first are the ones that happen: a filename whose stamps
do not match its bounds, a search record that disagrees with the filenames, and a
`branch_time_in_child` that is not where the child's data starts. Each is tested on
the recorded files where they can show it, and made up where they cannot.
"""

from __future__ import annotations

import pytest

from esmporium.datasets import InformationSource, SourcedTimeRange
from esmporium.datasets.time import (
    MismatchedTimeAxisError,
    TimeAxis,
    TimeDelta,
    TimePoint,
    TimeRange,
    TimeStep,
    TimeUnits,
    total_months,
)
from esmporium.enrich.consistency import (
    NotComparable,
    NotLessTrustedError,
    TimeRangeDisagreement,
    compare_branch_time_in_child,
    compare_time_ranges,
)
from esmporium.enrich.filename import parse_filename
from esmporium.enrich.global_attributes import parse_global_attributes
from esmporium.enrich.variable_attributes import parse_variable_attributes
from esmporium.enrich.variable_values import parse_variable_values

from .recorded_headers import RECORDED_HEADERS

MONTHLY = TimeAxis(TimeUnits(TimeStep.MONTHS))
YEARLY = TimeAxis(TimeUnits(TimeStep.YEARS))
NOLEAP_DAYS = TimeAxis(TimeUnits(TimeStep.DAYS, "1850-01-01"), "noleap")


def months(
    start: tuple[int, int], end_exclusive: tuple[int, int], source: InformationSource
) -> SourcedTimeRange:
    """
    Get a monthly range from a source

    Parameters
    ----------
    start
        The first month, as a year and a month

    end_exclusive
        The first month after the data, as a year and a month

    source
        Where the range came from

    Returns
    -------
    :
        The range, from that source
    """
    return SourcedTimeRange(
        TimeRange.from_values(
            total_months(*start), total_months(*end_exclusive), MONTHLY
        ),
        source,
    )


# ------------------------------------------- a filename which does not match its bounds


@pytest.mark.parametrize(
    "recording",
    [
        pytest.param(recording, id=recording.name)
        for recording in RECORDED_HEADERS
        if recording.filename_natural is not None
    ],
)
def test_a_recorded_file_s_name_agrees_with_its_bounds(recording, needs_cftime):
    header = recording.read()
    assert header.time_bounds is not None
    time = parse_variable_attributes(header.variable_attributes).time
    assert time is not None
    from_bounds = parse_variable_values(
        header.time_bounds,
        time,
        project=recording.project,
        reporting_interval=recording.reporting_interval,
    ).natural
    from_filename = parse_filename(
        recording.filename,
        project=recording.project,
        reporting_interval=recording.reporting_interval,
    )
    assert from_bounds is not None
    assert from_filename is not None
    assert from_filename.natural is not None

    assert compare_time_ranges(from_bounds, from_filename.natural) is None


def test_a_filename_claiming_a_month_its_bounds_do_not_cover_disagrees():
    """
    A file named to the end of 2014 whose last bound is the end of November
    """
    from_bounds = months((1850, 1), (2014, 12), InformationSource.VARIABLE_VALUES)
    from_filename = months((1850, 1), (2015, 1), InformationSource.FILENAME)

    disagreement = compare_time_ranges(from_bounds, from_filename)

    assert isinstance(disagreement, TimeRangeDisagreement)
    assert disagreement.start_difference == TimeDelta(0, TimeStep.MONTHS)
    assert disagreement.end_difference == TimeDelta(1, TimeStep.MONTHS)
    assert disagreement.more_trusted is from_bounds
    assert disagreement.less_trusted is from_filename


# ------------------------------ a search record which disagrees with the filenames


def test_a_search_record_ending_a_year_before_the_filenames_disagrees():
    from_filenames = months((1850, 1), (2015, 1), InformationSource.FILENAME)
    from_search_record = months((1850, 1), (2014, 1), InformationSource.SEARCH_RECORD)

    disagreement = compare_time_ranges(from_filenames, from_search_record)

    assert isinstance(disagreement, TimeRangeDisagreement)
    assert disagreement.end_difference == TimeDelta(-12, TimeStep.MONTHS)


def test_a_search_record_agreeing_with_the_filenames_is_quiet():
    assert (
        compare_time_ranges(
            months((1850, 1), (2015, 1), InformationSource.FILENAME),
            months((1850, 1), (2015, 1), InformationSource.SEARCH_RECORD),
        )
        is None
    )


def test_a_yearly_range_is_compared_in_months():
    from_bounds = months((1850, 1), (2015, 1), InformationSource.VARIABLE_VALUES)
    from_search_record = SourcedTimeRange(
        TimeRange.from_values(1850, 2015, YEARLY), InformationSource.SEARCH_RECORD
    )

    assert compare_time_ranges(from_bounds, from_search_record) is None


# ----------------------- a branch time which is not where the child's data starts


@pytest.mark.parametrize(
    "recording",
    [
        pytest.param(recording, id=recording.name)
        for recording in RECORDED_HEADERS
        if recording.branch_time_in_child is not None
    ],
)
def test_a_recorded_child_s_data_starts_where_it_branched(recording):
    """
    Read off one header: its global attributes and its first time bound
    """
    header = recording.read()
    assert header.time_bounds is not None
    assert header.time_bounds.first_bounds is not None
    time = parse_variable_attributes(header.variable_attributes).time
    assert time is not None
    parent = parse_global_attributes(
        header.global_attributes, project=recording.project, model=recording.model
    )
    assert parent.branch_time_in_child is not None

    assert (
        compare_branch_time_in_child(
            TimePoint(parent.branch_time_in_child, time.axis),
            TimePoint(header.time_bounds.first_bounds[0], time.axis),
        )
        is None
    )


def test_a_child_whose_first_year_of_files_is_missing_disagrees():
    disagreement = compare_branch_time_in_child(
        TimePoint(0.0, NOLEAP_DAYS), TimePoint(365.0, NOLEAP_DAYS)
    )

    assert disagreement is not None
    assert disagreement.difference == TimeDelta(365.0, TimeStep.DAYS, "noleap")


def test_a_branch_time_in_another_calendar_is_refused():
    with pytest.raises(MismatchedTimeAxisError):
        compare_branch_time_in_child(
            TimePoint(0.0, NOLEAP_DAYS),
            TimePoint(0.0, TimeAxis(TimeUnits(TimeStep.DAYS, "1850-01-01"), "360_day")),
        )


# ------------------------------------------------------------ which side is which


@pytest.mark.parametrize(
    ("more_trusted", "less_trusted"),
    [
        pytest.param(
            InformationSource.FILENAME,
            InformationSource.VARIABLE_VALUES,
            id="the wrong way round",
        ),
        pytest.param(
            InformationSource.FILENAME, InformationSource.FILENAME, id="the same source"
        ),
    ],
)
def test_the_less_trusted_range_has_to_come_second(more_trusted, less_trusted):
    with pytest.raises(NotLessTrustedError):
        compare_time_ranges(
            months((1850, 1), (2015, 1), more_trusted),
            months((1850, 1), (2015, 1), less_trusted),
        )


def test_a_fix_outranks_the_bounds():
    disagreement = compare_time_ranges(
        months((1850, 1), (2015, 1), InformationSource.FIX),
        months((1850, 1), (2014, 1), InformationSource.VARIABLE_VALUES),
    )

    assert isinstance(disagreement, TimeRangeDisagreement)


# --------------------------------------------------------------- no common axis


def test_a_natural_range_and_a_dated_one_are_not_compared():
    """
    Placing a dated bound on a month is a choice about part-steps neither source made
    """
    result = compare_time_ranges(
        SourcedTimeRange(
            TimeRange.from_values(0.0, 365.0, NOLEAP_DAYS),
            InformationSource.VARIABLE_VALUES,
        ),
        months((1850, 1), (1851, 1), InformationSource.FILENAME),
    )

    assert isinstance(result, NotComparable)
    assert "natural" in result.reason


def test_dated_ranges_in_different_calendars_are_not_compared():
    result = compare_time_ranges(
        SourcedTimeRange(
            TimeRange.from_values(0.0, 365.0, NOLEAP_DAYS), InformationSource.FIX
        ),
        SourcedTimeRange(
            TimeRange.from_values(
                0.0, 360.0, TimeAxis(TimeUnits(TimeStep.DAYS, "1850-01-01"), "360_day")
            ),
            InformationSource.VARIABLE_VALUES,
        ),
    )

    assert isinstance(result, NotComparable)
