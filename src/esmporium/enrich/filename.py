"""
Parsing everything a filename says about time

Where a filename puts its time range, and how it marks a climatology, is a project's own
convention, so that part is one parser per project, collected in
[FILENAME_TIME_PARSERS_BY_PROJECT][(m).FILENAME_TIME_PARSERS_BY_PROJECT]. Everything
after it is shared by every project: how precisely the stamps are written is read off
their length, how wide the last step is comes from the reporting interval
([esmporium.enrich.reporting_intervals][]), and only years and months give a range.

[PublishedRange.to_half_open][(m).PublishedRange.to_half_open] is the only place in
esmporium where a published, inclusive range becomes a half-open one, so it is the only
place the `+ 1` lives and the only place to look when an extent is wrong.
"""

from __future__ import annotations

import pathlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from esmporium.datasets.information import (
    Assumption,
    InformationSource,
    NoRangeReason,
    SourcedTimeRange,
)
from esmporium.datasets.time import (
    TimeAxis,
    TimeDelta,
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

_STAMP_PART_WIDTHS = (4, 2, 2, 2, 2)
"""
How many digits each part of a stamp takes: year, month, day, hour, minute

The truncated ISO 8601 basic format, `YYYY[MM[DD[HH[mm]]]]`.
"""

_STAMP_LENGTHS = frozenset(sum(_STAMP_PART_WIDTHS[:n_parts]) for n_parts in range(1, 6))
"""How many digits a stamp in that format can have: 4, 6, 8, 10 or 12"""


STEP_BY_STAMP_LENGTH: Mapping[int, TimeStep] = {
    4: TimeStep.YEARS,
    6: TimeStep.MONTHS,
    8: TimeStep.DAYS,
    10: TimeStep.HOURS,
    12: TimeStep.MINUTES,
}
"""
How precisely a filename's timestamp is written, by how many digits it has

`YYYY`, `YYYYMM`, `YYYYMMDD`, `YYYYMMDDHH`, `YYYYMMDDHHmm`: how the projects in
[FILENAME_TIME_PARSERS_BY_PROJECT][(m).FILENAME_TIME_PARSERS_BY_PROJECT] write a
stamp, so the precision is read off the string's own length. Twelve digits is the
ordinary spelling for sub-daily data, not an edge case -- a `3hr` file is stamped
`185001010300-185101010000`. A project which spells its stamps some other way needs
its own reading, not another entry here.

A six-digit stamp is read as a year and a month rather than a six-digit year, which is
the only ambiguity here. CMIP piControl runs do use year numbers in the thousands
(`320001` is January 3200), and none has been seen past four digits.
"""

CLIMATOLOGY_SUFFIX = "-clim"
"""
What CMIP filenames append to the time range of a climatology, e.g.
`185001-185012-clim`

Every project in
[FILENAME_TIME_PARSERS_BY_PROJECT][(m).FILENAME_TIME_PARSERS_BY_PROJECT] writes it this
way. Another project may mark a climatology differently, or not in the filename at all.
The suffix is not part of the range, so it comes off before the stamps are read -- but
it is kept, as published, on
[PublishedRange.suffix][esmporium.enrich.PublishedRange.suffix], and
[parse_trailing_range][(m).parse_trailing_range] marks the range
[is_climatology][esmporium.enrich.PublishedRange.is_climatology], because twelve
monthly values labelled 1850-1850 are not a twelve-month run.
"""


class UnreadableTimestampError(ValueError):
    """
    Raised when a filename's timestamp is not a shape we read
    """

    def __init__(self, stamp: str) -> None:
        """
        Initialise the error

        Parameters
        ----------
        stamp
            The timestamp which could not be read
        """
        self.stamp = stamp
        super().__init__(
            f"{stamp!r} is not a timestamp this reads: expected digits in the shape "
            f"YYYY[MM[DD[HH[mm]]]], and got {len(stamp)} characters."
        )


class StampPrecisionMismatchError(ValueError):
    """
    Raised when a timestamp is not written to the precision it is read at
    """

    def __init__(self, stamp: str, precision: TimeStep) -> None:
        """
        Initialise the error

        Parameters
        ----------
        stamp
            The timestamp

        precision
            The precision it was read at
        """
        self.stamp = stamp
        self.precision = precision
        super().__init__(
            f"{stamp!r} is not written to the {precision.value.rstrip('s')}, which is "
            "the precision it was read at. Reading it at another precision would "
            "either drop parts it states or fill in parts it does not, so it is "
            "refused instead."
        )


class CalendarRequiredError(ValueError):
    """
    Raised when a range is written finer than a month, so has no natural axis
    """

    def __init__(self, published: PublishedRange, precision: TimeStep) -> None:
        """
        Initialise the error

        Parameters
        ----------
        published
            The range which cannot be converted

        precision
            The precision its stamps are written to
        """
        self.published = published
        self.precision = precision
        super().__init__(
            f"{published.start_raw}-{published.end_raw} is written to the "
            f"{precision.value.rstrip('s')}, and only years and months have a "
            "calendar-free ordinal to place it on. Two dates are a length only "
            "once the calendar is known, and an exact dated range comes from the "
            "file's time bounds rather than from its name."
        )


class UnknownProjectFilenameTimeParserError(NotImplementedError):
    """
    Raised when we have no filename time parser for a project
    """

    def __init__(self, project: str, parsers: Mapping[str, FilenameTimeParser]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        project
            The project we have no parser for

        parsers
            The parsers which were available
        """
        self.project = project
        self.parsers = parsers
        known = ", ".join(sorted(parsers)) or "none"
        super().__init__(
            f"No filename time parser for project {project!r}. Known projects: "
            f"{known}. Where a filename puts its time range is a project's own "
            f"convention, so there is no generic fallback -- pass your own `parsers` "
            f"mapping, e.g. "
            f"{{**FILENAME_TIME_PARSERS_BY_PROJECT, {project!r}: my_parser}}."
        )


@dataclass(frozen=True)
class PublishedRange:
    """
    The time range a filename publishes, exactly as it publishes it

    Inclusive at both ends, because that is what a filename means: a monthly file
    named `..._320001-325012.nc` contains December 325012. Only the text is kept,
    because the text is the observation. How precisely the stamps are written and how
    wide the last step is are readings of it, so they are passed to
    [to_half_open][(c).to_half_open] rather than stored here.
    """

    start_raw: str
    """The start of the range, as the filename spells it"""

    end_raw: str
    """The end of the range, as the filename spells it, and inclusive"""

    suffix: str | None = None
    """
    Anything the filename appends to the range, as it spells it, e.g. `"-clim"`

    `None` when the range is the whole field. What a suffix means is the project's
    convention, not this type's.
    """

    is_climatology: bool = False
    """
    Whether the filename marks the data as a multi-year climatology

    Set by the project's parser, because how a filename marks one is the project's
    convention: every project we know appends
    [CLIMATOLOGY_SUFFIX][esmporium.enrich.CLIMATOLOGY_SUFFIX].
    """

    def to_half_open(
        self, *, precision: TimeStep, reports_every: TimeDelta
    ) -> TimeRange:
        """
        Convert to a half-open range on the natural axis of `precision`

        **The only place the `+ 1` lives.** Everything downstream reads
        `end_exclusive` and subtracts.

        The half-open end rests on an assumption, which is why `reports_every` is
        passed rather than looked up: that the last step is one `reports_every` wide,
        i.e. that the data runs to the end of the step its last stamp names. That is
        true when the time bounds are contiguous and as wide as the reporting
        interval, and only a convention for point data, whose values are instants.
        The file's time bounds are what check it.

        Parameters
        ----------
        precision
            How precisely the two stamps are written, which is the step of the axis
            the range is placed on

        reports_every
            How wide the last step of the range is taken to be

        Returns
        -------
        :
            The same range, half-open, as
            [TimeRange][esmporium.datasets.TimeRange] on a natural axis of
            `precision`

        Raises
        ------
        CalendarRequiredError
            `precision` is finer than a month

        UnreadableTimestampError
            One of the stamps is not a shape we read

        StampPrecisionMismatchError
            One of the stamps is not written to `precision`

        Examples
        --------
        Yearly data published as 1850 to 1860 holds eleven years:

        >>> published = PublishedRange("1850", "1860")
        >>> half_open = published.to_half_open(
        ...     precision=TimeStep.YEARS, reports_every=TimeDelta(1, TimeStep.YEARS)
        ... )
        >>> half_open.start.value, half_open.end_exclusive.value, str(half_open.extent)
        (1850, 1861, '11 years')

        A single month holds one month, where subtracting the published values would
        give none:

        >>> single = PublishedRange("320001", "320001")
        >>> str(
        ...     single.to_half_open(
        ...         precision=TimeStep.MONTHS,
        ...         reports_every=TimeDelta(1, TimeStep.MONTHS),
        ...     ).extent
        ... )
        '1 month'

        A daily range says what it needs rather than guessing:

        >>> daily = PublishedRange("18500101", "18591231")
        >>> try:
        ...     daily.to_half_open(
        ...         precision=TimeStep.DAYS, reports_every=TimeDelta(1, TimeStep.DAYS)
        ...     )
        ... except CalendarRequiredError as error:
        ...     error.precision
        <TimeStep.DAYS: 'days'>
        """
        if not precision.is_calendar_free:
            raise CalendarRequiredError(self, precision)

        axis = TimeAxis(TimeUnits(precision))

        return TimeRange(
            start=_time_point_of_stamp(self.start_raw, precision, axis),
            end_exclusive=_time_point_of_stamp(self.end_raw, precision, axis).plus(
                reports_every
            ),
        )


def _read_stamp(stamp: str) -> tuple[int, ...]:
    """
    Read a filename timestamp into the parts it states

    Parameters
    ----------
    stamp
        The timestamp, e.g. `"185001"`

    Returns
    -------
    :
        Year, then month, day, hour and minute for as many of those as the stamp
        writes, and no more

    Raises
    ------
    UnreadableTimestampError
        The stamp is not all digits, or is not one of the lengths
        `YYYY[MM[DD[HH[mm]]]]` gives

    Examples
    --------
    >>> _read_stamp("185001")
    (1850, 1)

    >>> _read_stamp("185001010300")
    (1850, 1, 1, 3, 0)
    """
    if not stamp.isdigit() or len(stamp) not in _STAMP_LENGTHS:
        raise UnreadableTimestampError(stamp)

    parts = []
    at = 0
    for width in _STAMP_PART_WIDTHS:
        if at == len(stamp):
            break

        parts.append(int(stamp[at : at + width]))
        at += width

    return tuple(parts)


def _time_point_of_stamp(stamp: str, precision: TimeStep, axis: TimeAxis) -> TimePoint:
    """
    Get where a filename timestamp falls on a natural axis

    Parameters
    ----------
    stamp
        The timestamp, e.g. `"185001"`

    precision
        The precision the stamp is written to, years or months

    axis
        The natural axis of `precision`

    Returns
    -------
    :
        It as a time point on `axis`

    Raises
    ------
    UnreadableTimestampError
        The stamp is not a shape we read

    StampPrecisionMismatchError
        The stamp is not written to `precision`
    """
    parts = _read_stamp(stamp)
    wanted = 1 if precision == TimeStep.YEARS else 2
    if len(parts) != wanted:
        raise StampPrecisionMismatchError(stamp, precision)

    return TimePoint.from_year_and_month(
        axis, year=parts[0], month=parts[1] if precision == TimeStep.MONTHS else None
    )


class FilenameTimeParser(Protocol):
    """
    Parses the time range a project's filenames publish

    One per project, registered in
    [FILENAME_TIME_PARSERS_BY_PROJECT][esmporium.enrich.FILENAME_TIME_PARSERS_BY_PROJECT],
    because where a filename puts its range, whether it has one at all and how it marks
    a climatology are a project's own convention.
    """

    def __call__(self, filename: str) -> PublishedRange | None:
        """
        Parse the time range out of a filename

        Parameters
        ----------
        filename
            The filename, with its extension, and no directories

        Returns
        -------
        :
            What the filename published, or `None` if it carries no range at all

            `None` is the ordinary answer for a dataset with no time axis, e.g. an
            `fx` file, and is not an error.
        """
        ...


def step_of_stamp(
    stamp: str, steps: Mapping[int, TimeStep] = STEP_BY_STAMP_LENGTH
) -> TimeStep:
    """
    Get how precisely a filename timestamp is written

    Parameters
    ----------
    stamp
        The timestamp, e.g. `"185001"`

    steps
        The precision each length of stamp is written to

    Returns
    -------
    :
        The finest step the stamp names

    Raises
    ------
    UnreadableTimestampError
        The stamp is not all digits, or is not a length in `steps`

    Examples
    --------
    >>> step_of_stamp("185001")
    <TimeStep.MONTHS: 'months'>
    """
    if not stamp.isdigit() or len(stamp) not in steps:
        raise UnreadableTimestampError(stamp)

    return steps[len(stamp)]


def parse_trailing_range(filename: str) -> PublishedRange | None:
    """
    Parse a time range written as the last underscore-separated field of a filename

    The convention every project in `FILENAME_TIME_PARSERS_BY_PROJECT` shares.

    Parameters
    ----------
    filename
        The filename, with its extension and no directories

    Returns
    -------
    :
        What the filename published, or `None` if its last field is not a range

        The stamps are returned as written, whatever their length: whether they are
        a shape that can be read is the conversion's question.

    Examples
    --------
    >>> published = parse_trailing_range(
    ...     "tas_Amon_HadGEM2-ES_historical_r1i1p1_185912-188411.nc"
    ... )
    >>> published.start_raw, published.end_raw, published.suffix
    ('185912', '188411', None)

    A climatology keeps its range, and the suffix it was marked with:

    >>> clim = parse_trailing_range(
    ...     "tas_Amon_ACCESS-ESM1-5_historical_r1i1p1f1_gn_185001-185012-clim.nc"
    ... )
    >>> clim.start_raw, clim.suffix, clim.is_climatology
    ('185001', '-clim', True)

    A fixed field has no range, and says so quietly:

    >>> parse_trailing_range("areacella_fx_HadGEM2-ES_historical_r0i0p0.nc") is None
    True
    """
    field = pathlib.PurePath(filename).stem.rsplit("_", 1)[-1]

    suffix = None
    if field.endswith(CLIMATOLOGY_SUFFIX):
        suffix = CLIMATOLOGY_SUFFIX
        field = field[: -len(CLIMATOLOGY_SUFFIX)]

    stamps = field.split("-")
    # A range is a start and an end, so two is the only number it could be.
    if len(stamps) != 2 or not all(  # noqa: PLR2004
        stamp.isdigit() for stamp in stamps
    ):
        return None

    start_raw, end_raw = stamps

    return PublishedRange(
        start_raw=start_raw,
        end_raw=end_raw,
        suffix=suffix,
        is_climatology=suffix == CLIMATOLOGY_SUFFIX,
    )


FILENAME_TIME_PARSERS_BY_PROJECT: Mapping[str, FilenameTimeParser] = {
    "CMIP5": parse_trailing_range,
    "CMIP6": parse_trailing_range,
    "CMIP6Plus": parse_trailing_range,
    "CMIP7": parse_trailing_range,
}
"""
Which [FilenameTimeParser][esmporium.enrich.FilenameTimeParser] parses each project

Every project we know shares one convention today -- the range is the last
underscore-separated field -- so they share one parser rather than four copies of it.
That holds across a change of DRS: a CMIP7 filename looks nothing like a CMIP6 one
(`tas_tavg-h2m-hxy-u_day_glb_g120_CanESM5-1_1pctCO2_r1i1p2f1_18500101-18601231.nc`)
and its range is still the last field.
"""


def parser_for_project(
    project: str,
    parsers: Mapping[str, FilenameTimeParser] = FILENAME_TIME_PARSERS_BY_PROJECT,
) -> FilenameTimeParser:
    """
    Get the filename time parser for a project

    Parameters
    ----------
    project
        The project whose filenames are to be parsed

    parsers
        The parsers to choose from

    Returns
    -------
    :
        The parser for that project

    Raises
    ------
    UnknownProjectFilenameTimeParserError
        We have no parser for that project, and there is no generic fallback

    Examples
    --------
    >>> parser_for_project("CMIP6") is parse_trailing_range
    True

    >>> try:
    ...     parser_for_project("MIP1")
    ... except UnknownProjectFilenameTimeParserError as error:
    ...     error.project
    'MIP1'
    """
    try:
        return parsers[project]
    except KeyError as error:
        raise UnknownProjectFilenameTimeParserError(project, parsers) from error


@dataclass(frozen=True)
class ParsedFilename:
    """
    Everything a filename says about time
    """

    published: PublishedRange
    """The stamps and any suffix, exactly as the filename wrote them"""

    precision: TimeStep
    """How precisely the stamps are written, read off their length"""

    natural: SourcedTimeRange | None
    """
    The range on the natural axis of `precision`, half-open

    Rests on
    [Assumption.LAST_STEP_IS_ONE_REPORTING_INTERVAL][esmporium.datasets.Assumption.LAST_STEP_IS_ONE_REPORTING_INTERVAL].
    `None` when there is no natural range to give, and `no_range_because` says why.
    """

    no_range_because: NoRangeReason | None
    """
    Why `natural` is `None`, or `None` when it is not

    [FINER_THAN_A_MONTH][esmporium.datasets.NoRangeReason.FINER_THAN_A_MONTH] for a
    daily or finer stamp, and
    [CLIMATOLOGY][esmporium.datasets.NoRangeReason.CLIMATOLOGY] for a multi-year
    climatology, marked by its filename or by its reporting interval, whose
    stamps are the period averaged over rather than a run of data.
    """


def parse_filename(  # noqa: PLR0913 - one argument per injection seam
    filename: str,
    *,
    project: str,
    reporting_interval: str,
    parsers: Mapping[str, FilenameTimeParser] = FILENAME_TIME_PARSERS_BY_PROJECT,
    deltas: Mapping[str, TimeDelta] = DELTA_BY_REPORTING_INTERVAL,
    steps: Mapping[int, TimeStep] = STEP_BY_STAMP_LENGTH,
    climatology_intervals: Mapping[str, frozenset[str]] = (
        CLIMATOLOGY_INTERVALS_BY_PROJECT
    ),
) -> ParsedFilename | None:
    """
    Parse everything a filename says about time

    Parameters
    ----------
    filename
        The filename, with its extension, and no directories

    project
        The project the file belongs to, which decides where its filenames put a range

    reporting_interval
        The dataset's reporting interval, e.g. `mon`, which says how wide the last
        step is taken to be

    parsers
        Which parser reads each project's filenames

    deltas
        How wide one step of each reporting interval is taken to be

    steps
        The precision each length of stamp is written to

    climatology_intervals
        Which reporting intervals mean a multi-year climatology, per project

    Returns
    -------
    :
        What the filename says, or `None` if it carries no range at all

        `None` is the ordinary answer for a file of fixed fields, and is not an error.

    Raises
    ------
    UnknownProjectFilenameTimeParserError
        We have no parser for `project`

    UnknownProjectClimatologyIntervalsError
        We do not know which of `project`'s reporting intervals are climatologies

    UnknownReportingIntervalError
        We do not know how wide one step of `reporting_interval` is

    UnreadableTimestampError
        A stamp is not a shape we read

    StampPrecisionMismatchError
        The two stamps are written to different precisions

    Examples
    --------
    >>> parsed = parse_filename(
    ...     "tas_Amon_HadGEM2-ES_historical_r1i1p1_185912-188411.nc",
    ...     project="CMIP5",
    ...     reporting_interval="mon",
    ... )
    >>> str(parsed.natural.range.extent), parsed.natural.assumption.value
    ('300 months', 'last_step_is_one_reporting_interval')

    A daily filename keeps its stamps, and says why it gives no range:

    >>> daily = parse_filename(
    ...     "tas_day_CanESM5_historical_r1i1p1f1_gn_18500101-18601231.nc",
    ...     project="CMIP6",
    ...     reporting_interval="day",
    ... )
    >>> daily.published.start_raw, daily.natural, daily.no_range_because.value
    ('18500101', None, 'finer_than_a_month')

    >>> print(
    ...     parse_filename(
    ...         "areacella_fx_HadGEM2-ES_historical_r0i0p0.nc",
    ...         project="CMIP5",
    ...         reporting_interval="fx",
    ...     )
    ... )
    None
    """
    published = parser_for_project(project, parsers)(filename)
    if published is None:
        return None

    precision = step_of_stamp(published.start_raw, steps)
    if step_of_stamp(published.end_raw, steps) != precision:
        raise StampPrecisionMismatchError(published.end_raw, precision)

    if published.is_climatology or is_climatology_interval(
        project, reporting_interval, climatology_intervals
    ):
        return ParsedFilename(
            published=published,
            precision=precision,
            natural=None,
            no_range_because=NoRangeReason.CLIMATOLOGY,
        )

    if not precision.is_calendar_free:
        return ParsedFilename(
            published=published,
            precision=precision,
            natural=None,
            no_range_because=NoRangeReason.FINER_THAN_A_MONTH,
        )

    natural = published.to_half_open(
        precision=precision,
        reports_every=delta_of_reporting_interval(reporting_interval, deltas),
    )

    return ParsedFilename(
        published=published,
        precision=precision,
        natural=SourcedTimeRange(
            range=natural,
            source=InformationSource.FILENAME,
            assumption=Assumption.LAST_STEP_IS_ONE_REPORTING_INTERVAL,
        ),
        no_range_because=None,
    )
