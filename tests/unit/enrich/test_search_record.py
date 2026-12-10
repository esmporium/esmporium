"""
Tests of parsing what a search record says about time

The values come from each search API's result parser
([ParsedDocument.time_values][esmporium.search.ParsedDocument.time_values]); what is
tested here is the range read off them. The recorded responses are run through the
whole path in `tests/unit/search/test_recorded_responses.py`.
"""

from __future__ import annotations

import pytest

from esmporium.datasets import Assumption, InformationSource, NoRangeReason
from esmporium.datasets.time import total_months
from esmporium.enrich.reporting_intervals import (
    UnknownProjectClimatologyIntervalsError,
    UnknownReportingIntervalError,
)
from esmporium.enrich.search_record import parse_search_record_time
from esmporium.search import PublishedTimeValues


def natural(first: str | None, last: str | None, reporting_interval: str = "mon"):
    """
    Parse a CMIP6 record's values and get its natural range as plain numbers

    Parameters
    ----------
    first
        The first time value

    last
        The last time value

    reporting_interval
        The dataset's reporting interval

    Returns
    -------
    :
        The range's start and end, or `None` with the reason there is no range
    """
    parsed = parse_search_record_time(
        PublishedTimeValues(first, last),
        project="CMIP6",
        reporting_interval=reporting_interval,
    )
    assert parsed is not None
    if parsed.natural is None:
        return None, parsed.no_range_because

    return parsed.natural.range.start.value, parsed.natural.range.end_exclusive.value


def test_a_monthly_record_covers_the_months_its_points_lie_in():
    """
    The last point is the middle of December, so the range runs to the end of it
    """
    parsed = parse_search_record_time(
        PublishedTimeValues("1850-01-16T12:00:00Z", "2014-12-16T12:00:00Z"),
        project="CMIP6",
        reporting_interval="mon",
    )

    assert parsed is not None
    assert parsed.natural is not None
    assert (
        parsed.natural.range.start.value,
        parsed.natural.range.end_exclusive.value,
    ) == (total_months(1850, 1), total_months(2015, 1))
    assert parsed.natural.source is InformationSource.SEARCH_RECORD
    assert (
        parsed.natural.assumption
        is Assumption.POINTS_LIE_IN_STEPS_OF_THE_REPORTING_INTERVAL
    )
    assert parsed.no_range_because is None


def test_the_published_values_are_kept_as_written():
    published = PublishedTimeValues("1850-01-16T12:00:00Z", "2014-12-16T12:00:00Z")

    parsed = parse_search_record_time(
        published, project="CMIP6", reporting_interval="mon"
    )

    assert parsed is not None
    assert parsed.published == published


def test_a_yearly_record_covers_whole_years():
    assert natural("1850-07-02T00:00:00Z", "2014-07-02T00:00:00Z", "yr") == (
        1850,
        2015,
    )


def test_a_single_month_record_covers_one_month():
    assert natural("1850-01-16T12:00:00Z", "1850-01-16T12:00:00Z") == (
        total_months(1850, 1),
        total_months(1850, 2),
    )


@pytest.mark.parametrize(
    ("project", "reporting_interval"),
    [("CMIP6", "monC"), ("CMIP6", "1hrCM"), ("CMIP5", "monClim")],
)
def test_a_climatology_gives_no_range(project, reporting_interval):
    """
    Its values are the period averaged over, not a run of data
    """
    parsed = parse_search_record_time(
        PublishedTimeValues("1850-01-16T12:00:00Z", "1850-12-16T12:00:00Z"),
        project=project,
        reporting_interval=reporting_interval,
    )

    assert parsed is not None
    assert parsed.natural is None
    assert parsed.no_range_because is NoRangeReason.CLIMATOLOGY


@pytest.mark.parametrize("reporting_interval", ["day", "6hr", "3hr", "1hr"])
def test_data_finer_than_a_month_keeps_its_values_and_gives_no_range(
    reporting_interval,
):
    """
    There is no calendar to count days in
    """
    parsed = parse_search_record_time(
        PublishedTimeValues("1850-01-01T12:00:00Z", "2014-12-31T12:00:00Z"),
        project="CMIP6",
        reporting_interval=reporting_interval,
    )

    assert parsed is not None
    assert parsed.no_range_because is NoRangeReason.FINER_THAN_A_MONTH
    assert parsed.published.last == "2014-12-31T12:00:00Z"


def test_a_record_with_neither_value_says_nothing():
    assert (
        parse_search_record_time(
            PublishedTimeValues(None, None), project="CMIP6", reporting_interval="mon"
        )
        is None
    )


@pytest.mark.parametrize(
    ("first", "last"),
    [
        pytest.param("1850-01-16T12:00:00Z", None, id="no last value"),
        pytest.param(None, "2014-12-16T12:00:00Z", id="no first value"),
        pytest.param("not a date", "2014-12-16T12:00:00Z", id="not a date"),
        pytest.param("1850-13-16T12:00:00Z", "2014-12-16T12:00:00Z", id="month 13"),
        pytest.param(
            "2014-12-16T12:00:00Z", "1850-01-16T12:00:00Z", id="last before first"
        ),
    ],
)
def test_a_value_we_cannot_read_costs_the_range_and_not_the_record(first, last):
    """
    These are written by many indexes over many years
    """
    assert natural(first, last) == (None, NoRangeReason.UNREADABLE)


def test_a_date_only_a_model_calendar_holds_is_read():
    """
    30 February exists on a `360_day` calendar, and only the year and month are read
    """
    assert natural("2000-02-30T00:00:00Z", "2000-02-30T00:00:00Z") == (
        total_months(2000, 2),
        total_months(2000, 3),
    )


def test_a_year_past_9999_is_read():
    """
    Long control runs count years beyond four digits
    """
    assert natural("10001-01-16T12:00:00Z", "10001-12-16T12:00:00Z") == (
        total_months(10001, 1),
        total_months(10002, 1),
    )


def test_an_interval_whose_width_we_do_not_know_is_refused():
    with pytest.raises(UnknownReportingIntervalError):
        parse_search_record_time(
            PublishedTimeValues("1850-01-16T12:00:00Z", "2014-12-16T12:00:00Z"),
            project="CMIP6",
            reporting_interval="subhr",
        )


def test_a_project_whose_climatologies_we_do_not_know_is_refused():
    with pytest.raises(UnknownProjectClimatologyIntervalsError):
        parse_search_record_time(
            PublishedTimeValues("1850-01-16T12:00:00Z", "2014-12-16T12:00:00Z"),
            project="CORDEX",
            reporting_interval="mon",
        )
