"""
What has been recorded about a version's time, as a solve reads it

The enricher writes one row per version, source and units
([DatasetVersionTimeRange][esmporium.db.schema.DatasetVersionTimeRange]), and one
branch point per pair of axes
([DatasetVersionBranchPoint][esmporium.db.schema.DatasetVersionBranchPoint]). A
solve reads them back as the values here, and the two functions at the bottom choose
which of them answers.

Here rather than beside the tables because
[Covers][esmporium.requirements.Covers] reads them *at solve time*, and
`esmporium.requirements` may import `esmporium.datasets` and not `esmporium.db`.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from enum import Enum

from esmporium.datasets.information import (
    Assumption,
    InformationSource,
    NoRangeReason,
    time_range_trust_rank,
)
from esmporium.datasets.time import (
    MONTHS_PER_YEAR,
    BranchPoint,
    TimeAxis,
    TimeDelta,
    TimeRange,
    TimeStep,
)


class TimeRangeStatus(str, Enum):
    """
    What happened when a version's time range was looked for

    `str`-valued, for the same reason as every other enum esmporium stores.
    """

    RECORDED = "recorded"
    """
    A range was found and is on the row

    Says nothing about how far it can be believed: that is the row's `source`.
    """

    NO_TIME_AXIS = "no_time_axis"
    """
    The version's data has no time axis, e.g. `fx` data

    Terminal. Recorded so that nothing is ever fetched for such a version twice.
    """

    NEEDS_A_CALENDAR = "needs_a_calendar"
    """
    The source gives dates, and a range in these units needs the calendar to place them

    E.g. a daily filename, wanted as a count of days. Not terminal: reading the time
    bounds is what moves it on.
    """

    CLIMATOLOGY = "climatology"
    """
    The data is labelled a multi-year climatology, so it has no time range to record

    See [NoRangeReason.CLIMATOLOGY][esmporium.datasets.NoRangeReason.CLIMATOLOGY].
    Terminal.
    """

    CLIMATOLOGY_BOUNDS_NOT_CONTIGUOUS = "climatology_bounds_not_contiguous"
    """
    The time variable has climatology bounds whose steps do not meet end to end

    See
    [NoRangeReason.CLIMATOLOGY_BOUNDS_NOT_CONTIGUOUS][esmporium.datasets.NoRangeReason.CLIMATOLOGY_BOUNDS_NOT_CONTIGUOUS].
    Terminal.
    """

    CLIMATOLOGY_BOUNDS_NOT_CHECKED = "climatology_bounds_not_checked"
    """
    The time variable has climatology bounds, and whether they meet end to end could not
    be checked

    See
    [NoRangeReason.CLIMATOLOGY_BOUNDS_NOT_CHECKED][esmporium.datasets.NoRangeReason.CLIMATOLOGY_BOUNDS_NOT_CHECKED].
    """

    NO_BOUNDS = "no_bounds"
    """
    The time variable has no bounds, so where its data starts and ends is not recorded

    See [NoRangeReason.NO_BOUNDS][esmporium.datasets.NoRangeReason.NO_BOUNDS].
    Terminal for the time values; the filename may still give a range.
    """

    UNREADABLE = "unreadable"
    """
    The source has a value where the range should be, and it is not one we read

    Recorded so that it is not retried for ever; the source is worth a look by hand.
    """


TIME_RANGE_STATUS_BY_NO_RANGE_REASON: dict[NoRangeReason, TimeRangeStatus] = {
    NoRangeReason.FINER_THAN_A_MONTH: TimeRangeStatus.NEEDS_A_CALENDAR,
    NoRangeReason.CLIMATOLOGY: TimeRangeStatus.CLIMATOLOGY,
    NoRangeReason.CLIMATOLOGY_BOUNDS_NOT_CONTIGUOUS: (
        TimeRangeStatus.CLIMATOLOGY_BOUNDS_NOT_CONTIGUOUS
    ),
    NoRangeReason.CLIMATOLOGY_BOUNDS_NOT_CHECKED: (
        TimeRangeStatus.CLIMATOLOGY_BOUNDS_NOT_CHECKED
    ),
    NoRangeReason.NO_BOUNDS: TimeRangeStatus.NO_BOUNDS,
    NoRangeReason.UNREADABLE: TimeRangeStatus.UNREADABLE,
}
"""
The status recorded for a version when a source gives no range, by why it gave none

A source written to the day or finer gives no range only because a calendar-free count
cannot hold one, so it reads as
[NEEDS_A_CALENDAR][(m).TimeRangeStatus.NEEDS_A_CALENDAR]: what unblocks it.
"""

NO_SPAN_STATUSES: frozenset[TimeRangeStatus] = frozenset(
    {
        TimeRangeStatus.NO_TIME_AXIS,
        TimeRangeStatus.CLIMATOLOGY,
        TimeRangeStatus.CLIMATOLOGY_BOUNDS_NOT_CONTIGUOUS,
    }
)
"""
The statuses which say the data has no span at all, whatever else is read

A definite answer rather than a gap in what is recorded: a fixed field or a multi-year
climatology has nothing for a coverage check to compare, so reading more of it would
not give one.
"""


class NoRangeOnARecordedRowError(ValueError):
    """
    Raised when a record's range and its status disagree
    """

    def __init__(self, status: TimeRangeStatus, *, has_range: bool) -> None:
        """
        Initialise the error

        Parameters
        ----------
        status
            The status the record was given

        has_range
            Whether it was given a range
        """
        self.status = status
        if has_range:
            message = (
                f"A record with status {status.value!r} says no range was found, so it "
                "cannot carry one."
            )
        else:
            message = (
                f"A record with status {TimeRangeStatus.RECORDED.value!r} says a range "
                "was found, so it has to carry one."
            )

        super().__init__(message)


@dataclass(frozen=True)
class TimeRangeRecord:
    """
    What one source said a version's data spans, or why it said nothing

    One [DatasetVersionTimeRange][esmporium.db.schema.DatasetVersionTimeRange] row,
    as a solve reads it. A version has one per source and units it was looked at
    with, so it usually has several, and
    [preferred_time_range][(m).preferred_time_range] says which answers.
    """

    source: InformationSource
    """What was looked at"""

    status: TimeRangeStatus
    """Whether a range was found, and if not why"""

    range: TimeRange | None = None
    """
    The half-open range, `None` exactly when [status][(c).status] is not
    [RECORDED][(m).TimeRangeStatus.RECORDED]
    """

    is_contiguous: bool | None = None
    """
    Whether the version's files fill the range with no gap and no overlap

    `None` where the source cannot see files, which a search record cannot.
    """

    n_files: int | None = None
    """How many files the range was combined from, `None` as for `is_contiguous`"""

    assumption: Assumption | None = None
    """The guess the range rests on, or `None` when it rests on none"""

    def __post_init__(self) -> None:
        """
        Check that a range is given exactly when one was recorded

        Raises
        ------
        NoRangeOnARecordedRowError
            The range and the status disagree
        """
        recorded = self.status is TimeRangeStatus.RECORDED
        if recorded != (self.range is not None):
            raise NoRangeOnARecordedRowError(
                self.status, has_range=self.range is not None
            )

    def can_answer(self, wanted: Collection[TimeDelta]) -> bool:
        """
        Whether a coverage check asking for these lengths can be judged on this record

        Parameters
        ----------
        wanted
            The lengths the check will place on the record's axis, i.e. its overlap
            and its padding

        Returns
        -------
        :
            `True` if it holds a range, knows whether the files fill it, and its axis
            [fits][(m).fits_on] every length in `wanted`

            A record which cannot see files (a search record) cannot say there is no
            gap, and treating an unknown gap as no gap is how a missing decade is
            reported as covered.
        """
        if self.range is None or self.is_contiguous is None:
            return False

        axis = self.range.axis
        return all(fits_on(length, axis) for length in wanted)


def fits_on(length: TimeDelta, axis: TimeAxis) -> bool:
    """
    Determine whether an axis has a position a length away from any of its positions

    Parameters
    ----------
    length
        The length, e.g. a coverage check's padding

    axis
        The axis to place it on

    Returns
    -------
    :
        `True` if it fits as the axis stands

        A dated axis fits any length, given its calendar. A natural axis fits a whole
        number of its own steps: a count of months fits months and years, a count of
        years fits years and any number of months which makes whole years, and
        nothing finer than a month fits either.

    Examples
    --------
    >>> from esmporium.datasets import TimeUnits
    >>> yearly = TimeAxis(TimeUnits(TimeStep.YEARS))
    >>> fits_on(TimeDelta(24, TimeStep.MONTHS), yearly)
    True
    >>> fits_on(TimeDelta(6, TimeStep.MONTHS), yearly)
    False
    >>> monthly = TimeAxis(TimeUnits(TimeStep.MONTHS))
    >>> fits_on(TimeDelta(6, TimeStep.MONTHS), monthly)
    True
    >>> fits_on(TimeDelta(15, TimeStep.DAYS), monthly)
    False
    """
    if not axis.units.is_natural:
        return True

    if not length.step.is_calendar_free:
        return False

    if axis.units.step is TimeStep.MONTHS:
        return True

    if axis.units.step is TimeStep.YEARS:
        months = (
            length.count * MONTHS_PER_YEAR
            if length.step is TimeStep.YEARS
            else length.count
        )
        return months % MONTHS_PER_YEAR == 0

    return False


def preferred_time_range(
    records: Iterable[TimeRangeRecord], *, wanted: Collection[TimeDelta]
) -> TimeRangeRecord | None:
    """
    Choose which of a version's records answers a coverage check

    1. Only records which [can answer][(m).TimeRangeRecord.can_answer] the lengths
       `wanted`: a range, whether the files fill it, and an axis every length fits
       on. A search record never can, and a count of years cannot answer six months.
    2. A range on a natural axis (a count of months or years) before one on a dated
       axis, because a natural axis answers with no calendar arithmetic, and branch
       points are always derived on the natural axes wherever both runs have one.
    3. Then the most trusted source, by
       [TIME_RANGE_TRUST_ORDER][esmporium.datasets.TIME_RANGE_TRUST_ORDER]: a fix,
       then the time bounds, then the filenames.

    Parameters
    ----------
    records
        Everything recorded about one version's range

    wanted
        The lengths the check will place, i.e. its overlap and padding

        Always given, empty included: which record answers depends on what is asked
        of it.

    Returns
    -------
    :
        The record which answers, or `None` if none can
    """
    usable = [
        (record, record.range)
        for record in records
        if record.can_answer(wanted) and record.range is not None
    ]
    if not usable:
        return None

    # TODO future: coverage requirements are stated in years or months only
    # (`Covers._unsupported_spans` refuses anything finer as a `MissingFeature`). The
    # data itself may be daily or sub-daily: it is judged on the natural, whole-month
    # range widened from its time bounds, or on its dated range where a length does
    # not fit the natural one. Stating a requirement in days is a future option; a
    # length in days fits no natural axis, so `wanted` already sends it to the dated
    # rows, and what is left is lifting that refusal (and the calendar decision noted
    # on `covers._lengths_cross`).
    chosen, _ = min(
        usable,
        key=lambda pair: (
            not pair[1].axis.units.is_natural,
            time_range_trust_rank(pair[0].source),
            str(pair[1].axis.units),
        ),
    )

    return chosen


def branch_point_on(
    branch_points: Iterable[BranchPoint], *, child: TimeAxis, parent: TimeAxis
) -> BranchPoint | None:
    """
    Choose the branch point placed on the axes two runs' ranges were chosen on

    A branch point is derived once per pair of axes both runs' ranges are recorded on,
    and only one of those pairs is the pair the coverage check is comparing.

    Parameters
    ----------
    branch_points
        Every branch point recorded for the child's link to its parent

    child
        The axis the child's chosen range is on

    parent
        The axis the parent's chosen range is on

    Returns
    -------
    :
        The branch point whose `in_parent` is on `parent` and whose `in_child` is on
        `child` (or is not published, as for CMIP5), or `None` if none is

        Where none matches but one was recorded, that one is returned instead, so
        that the check reports a branch point off its runs' axes rather than one
        which was never recorded.
    """
    recorded = tuple(branch_points)
    for each in recorded:
        on_parent = each.in_parent.axis.is_comparable_with(parent)
        on_child = each.in_child is None or each.in_child.axis.is_comparable_with(child)
        if on_parent and on_child:
            return each

    return recorded[0] if recorded else None
