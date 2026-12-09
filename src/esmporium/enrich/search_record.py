"""
Parsing what a dataset version's search record says about time

Every search API we query publishes the first and last time *value* of a version on its
record, and each API's result parser reads them into
[ParsedDocument.time_values][esmporium.search.ParsedDocument.time_values]. They are
points, not bounds (`1850-01-16T12:00:00Z` is the middle of January 1850), and they
carry no calendar, so the range read off them rests on an assumption and is counted in
whole months or years only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from esmporium.datasets.information import (
    Assumption,
    InformationSource,
    NoRangeReason,
    SourcedTimeRange,
)
from esmporium.datasets.time import (
    TimeAxis,
    TimePoint,
    TimeRange,
    TimeStep,
    TimeUnits,
)
from esmporium.enrich.reporting_intervals import (
    CLIMATOLOGY_INTERVALS_BY_PROJECT,
    DELTA_BY_REPORTING_INTERVAL,
    delta_of_reporting_interval,
    is_climatology_interval,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from esmporium.datasets.time import TimeDelta
    from esmporium.search import PublishedTimeValues


@dataclass(frozen=True)
class ParsedSearchRecordTime:
    """
    What a dataset version's search record says about time
    """

    published: PublishedTimeValues
    """The first and last time value, exactly as the record wrote them"""

    natural: SourcedTimeRange | None
    """
    The range on a natural axis of the reporting step, half-open

    From the step the first value lies in to the step after the one the last value
    lies in. Rests on
    [Assumption.POINTS_LIE_IN_STEPS_OF_THE_REPORTING_INTERVAL][esmporium.datasets.Assumption.POINTS_LIE_IN_STEPS_OF_THE_REPORTING_INTERVAL].
    `None` when there is no range to give, and `no_range_because` says why.
    """

    no_range_because: NoRangeReason | None
    """
    Why `natural` is `None`, or `None` when it is not

    [CLIMATOLOGY][esmporium.datasets.NoRangeReason.CLIMATOLOGY] when the reporting
    interval is one the project uses only for multi-year climatologies,
    [FINER_THAN_A_MONTH][esmporium.datasets.NoRangeReason.FINER_THAN_A_MONTH] when the
    data is reported daily or more often, and
    [UNREADABLE][esmporium.datasets.NoRangeReason.UNREADABLE] when a value is missing
    or not one we read.
    """


_YEAR_AND_MONTH = re.compile(r"^\s*(?P<year>\d{4,})-(?P<month>\d{2})")
"""
The year and month at the start of an ISO 8601 date

Matched as text rather than parsed as a date, because a model's calendar may hold dates
the proleptic Gregorian calendar does not, e.g. 30 February on a `360_day` calendar.
"""


def parse_search_record_time(
    published: PublishedTimeValues,
    *,
    project: str,
    reporting_interval: str,
    deltas: Mapping[str, TimeDelta] = DELTA_BY_REPORTING_INTERVAL,
    climatology_intervals: Mapping[str, frozenset[str]] = (
        CLIMATOLOGY_INTERVALS_BY_PROJECT
    ),
) -> ParsedSearchRecordTime | None:
    """
    Parse what a dataset version's search record says about time

    Parameters
    ----------
    published
        The first and last time value the record published, as
        [ParsedDocument.time_values][esmporium.search.ParsedDocument.time_values]
        carries them

    project
        The project the dataset belongs to

    reporting_interval
        The dataset's reporting interval, e.g. `mon`, which says how wide one step is

    deltas
        How wide one step of each reporting interval is taken to be

    climatology_intervals
        Which reporting intervals mean a multi-year climatology, per project

    Returns
    -------
    :
        What the record says, or `None` if it carries neither value

        A value that cannot be read costs the range, not the record: this is metadata
        written by many indexes over many years.

    Raises
    ------
    UnknownProjectClimatologyIntervalsError
        We do not know which of `project`'s reporting intervals are climatologies

    UnknownReportingIntervalError
        We do not know how wide one step of `reporting_interval` is

    Examples
    --------
    >>> from esmporium.search import PublishedTimeValues
    >>> parsed = parse_search_record_time(
    ...     PublishedTimeValues("1850-01-16T12:00:00Z", "2014-12-16T12:00:00Z"),
    ...     project="CMIP6",
    ...     reporting_interval="mon",
    ... )
    >>> str(parsed.natural.range.extent), parsed.natural.assumption.value
    ('1980 months', 'points_lie_in_steps_of_the_reporting_interval')

    Daily data keeps its values and gives no range, because there is no calendar to
    count days in:

    >>> daily = parse_search_record_time(
    ...     PublishedTimeValues("1850-01-01T12:00:00Z", "2014-12-31T12:00:00Z"),
    ...     project="CMIP6",
    ...     reporting_interval="day",
    ... )
    >>> daily.published.last, daily.no_range_because.value
    ('2014-12-31T12:00:00Z', 'finer_than_a_month')
    """
    if published.first is None and published.last is None:
        return None

    if is_climatology_interval(project, reporting_interval, climatology_intervals):
        return _no_range(published, NoRangeReason.CLIMATOLOGY)

    reports_every = delta_of_reporting_interval(reporting_interval, deltas)
    step = reports_every.step
    if not step.is_calendar_free:
        return _no_range(published, NoRangeReason.FINER_THAN_A_MONTH)

    axis = TimeAxis(TimeUnits(step))
    start = None if published.first is None else _step_of_date(published.first, axis)
    last = None if published.last is None else _step_of_date(published.last, axis)
    if start is None or last is None:
        return _no_range(published, NoRangeReason.UNREADABLE)

    end_exclusive = last.plus(reports_every)
    if end_exclusive.value <= start.value:
        return _no_range(published, NoRangeReason.UNREADABLE)

    return ParsedSearchRecordTime(
        published=published,
        natural=SourcedTimeRange(
            range=TimeRange(start=start, end_exclusive=end_exclusive),
            source=InformationSource.SEARCH_RECORD,
            assumption=Assumption.POINTS_LIE_IN_STEPS_OF_THE_REPORTING_INTERVAL,
        ),
        no_range_because=None,
    )


def _no_range(
    published: PublishedTimeValues, reason: NoRangeReason
) -> ParsedSearchRecordTime:
    """
    Get the parse of a record whose values give no range

    Parameters
    ----------
    published
        The values

    reason
        Why they give none

    Returns
    -------
    :
        The values, no range, and the reason
    """
    return ParsedSearchRecordTime(
        published=published, natural=None, no_range_because=reason
    )


def _step_of_date(text: str, axis: TimeAxis) -> TimePoint | None:
    """
    Get the step of a natural axis an ISO 8601 date lies in

    Parameters
    ----------
    text
        The date, e.g. `"1850-01-16T12:00:00Z"`

    axis
        The natural axis, yearly or monthly

    Returns
    -------
    :
        The step, or `None` if `text` does not start with a year and a month
    """
    matched = _YEAR_AND_MONTH.match(text)
    if matched is None:
        return None

    year, month = int(matched["year"]), int(matched["month"])
    if not 1 <= month <= 12:  # noqa: PLR2004 - the months of a year
        return None

    return TimePoint.from_year_and_month(
        axis, year=year, month=month if axis.units.step == TimeStep.MONTHS else None
    )
