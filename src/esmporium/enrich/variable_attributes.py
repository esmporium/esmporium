"""
Parsing what a file's variables say about themselves

The input is every variable's attributes, keyed by variable name, exactly as
[esmporium.headers][] read them
([FileHeader.variable_attributes][esmporium.headers.FileHeader.variable_attributes]).
They are not the file's global attributes: a CMIP file does not publish its own
calendar globally.

What is parsed out of them today is the time variable: which variable it is, the axis
its values are on and the variables holding its bounds. Project-independent, and
deliberately so: `axis`, `standard_name`, `units`, `calendar`, `bounds` and
`climatology` are CF attributes, so the formats are per-file, not per-project.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from esmporium.datasets.time import TimeAxis, TimeUnits
from esmporium.headers.contents import DEFAULT_TIME_VARIABLE

if TYPE_CHECKING:
    from collections.abc import Mapping

CF_AXIS_ATTRIBUTE = "axis"
"""The CF attribute naming which axis a coordinate is: `T` for time"""

CF_STANDARD_NAME_ATTRIBUTE = "standard_name"
"""The CF attribute naming what a variable is: `time` for a time coordinate"""

CF_UNITS_ATTRIBUTE = "units"
"""The CF attribute naming what a time coordinate's values count"""

CF_CALENDAR_ATTRIBUTE = "calendar"
"""The CF attribute naming which calendar a time coordinate's values are in"""

CF_BOUNDS_ATTRIBUTE = "bounds"
"""The CF attribute naming the variable which holds a coordinate's cell bounds"""

CF_CLIMATOLOGY_ATTRIBUTE = "climatology"
"""
The CF attribute naming the variable which holds a time coordinate's climatology
bounds

Carried instead of `bounds` by a time variable on climatological time (CF conventions,
section 7.4), where each value comes from a set of sub-periods which need not be
contiguous. Whether those bounds give a time range depends on whether they meet end to
end; see [parse_variable_values][esmporium.enrich.parse_variable_values].
"""


@dataclass(frozen=True)
class ParsedTimeVariable:
    """
    What a file's time variable says about itself
    """

    name: str
    """
    The time variable's name

    The variable whose first and last bounds
    [FirstAndLastTimeBounds][esmporium.headers.FirstAndLastTimeBounds] holds, when the
    header was read for them, so the two can be checked against each other.
    """

    axis: TimeAxis
    """
    The units and calendar its values are on

    The calendar as [canonical_calendar][esmporium.datasets.canonical_calendar] gives
    it; [calendar_raw][(c).calendar_raw] is what the file published.
    """

    calendar_raw: str
    """
    The time variable's `calendar` attribute, as published, e.g. `365_day`

    Kept beside the canonical name on [axis][(c).axis], so what the file said is never
    lost to our reading of it.
    """

    bounds_variable: str | None
    """
    The variable holding its cell bounds, from its `bounds` attribute

    `None` when it has none, which is usual for data reported at instants rather than
    over intervals.
    """

    climatology_variable: str | None
    """
    The variable holding its climatology bounds, from its `climatology` attribute

    `None` unless the time variable is on climatological time. See
    [CF_CLIMATOLOGY_ATTRIBUTE][(m).CF_CLIMATOLOGY_ATTRIBUTE].
    """


@dataclass(frozen=True)
class ParsedVariableAttributes:
    """
    Everything a file's variables say about themselves
    """

    time: ParsedTimeVariable | None
    """
    What the file's time variable says, or `None` when the file has no time variable

    `None` is the ordinary answer for a file of fixed fields, e.g. `areacella`, and is
    not an error.
    """


class ManyTimeVariablesError(ValueError):
    """
    Raised when more than one of a file's variables is marked as the time coordinate
    """

    def __init__(self, names: tuple[str, ...]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        names
            The variables marked as the time coordinate
        """
        self.names = names
        super().__init__(
            f"More than one variable is marked as the time coordinate: "
            f"{', '.join(names)}. Picking one would be a guess about which the data "
            f"is on."
        )


class NoTimeUnitsError(ValueError):
    """
    Raised when a time variable's attributes do not say what its values count
    """

    def __init__(self, attributes: Mapping[str, object]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        attributes
            The attributes which were read
        """
        self.attributes = attributes
        found = ", ".join(sorted(str(name) for name in attributes)) or "none"
        super().__init__(
            f"These attributes do not include {CF_UNITS_ATTRIBUTE!r}, so there is "
            f"nothing to say what the time values count. Attributes found: {found}. "
            f"Note that a file's calendar and time units are attributes of its time "
            f"*variable* and not global attributes, so a header read which asked for "
            f"globals will never find them."
        )


class NoCalendarError(ValueError):
    """
    Raised when a time variable's attributes do not say which calendar it is on
    """

    def __init__(self, attributes: Mapping[str, object]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        attributes
            The attributes which were read
        """
        self.attributes = attributes
        found = ", ".join(sorted(str(name) for name in attributes)) or "none"
        super().__init__(
            f"These attributes do not include a {CF_CALENDAR_ATTRIBUTE!r}, so they do "
            f"not say which calendar the time values are in. Attributes found: "
            f"{found}. CF reads a missing calendar as 'standard', but that is a rule "
            f"for reading a file rather than evidence of what the model ran, so it is "
            f"not assumed here. If the calendar is known from elsewhere, record it as "
            f"a fix."
        )


def parse_variable_attributes(
    variable_attributes: Mapping[str, Mapping[str, object]],
) -> ParsedVariableAttributes:
    """
    Parse everything a file's variables say about themselves

    Parameters
    ----------
    variable_attributes
        Every variable's attributes, keyed by variable name, names and values
        untouched

    Returns
    -------
    :
        What the variables say: today, what the time variable says

    Raises
    ------
    ManyTimeVariablesError
        More than one variable is marked as the time coordinate

    NoTimeUnitsError
        The time variable's attributes do not include `units`

    NoCalendarError
        The time variable's attributes do not include `calendar`, or it is empty

    UnknownTimeUnitsError
        The time variable's `units` attribute is not a string we read

    Examples
    --------
    >>> parsed = parse_variable_attributes(
    ...     {
    ...         "time": {
    ...             "axis": "T",
    ...             "units": "days since 1850-01-01",
    ...             "calendar": "noleap",
    ...             "bounds": "time_bnds",
    ...         },
    ...         "time_bnds": {},
    ...         "tas": {"units": "K", "standard_name": "air_temperature"},
    ...     }
    ... )
    >>> str(parsed.time.axis.units), parsed.time.axis.calendar
    ('days since 1850-01-01', 'noleap')
    >>> parsed.time.name, parsed.time.bounds_variable
    ('time', 'time_bnds')

    A file of fixed fields has no time variable, and says so quietly:

    >>> print(parse_variable_attributes({"areacella": {"units": "m2"}}).time)
    None

    A time variable which does not name a calendar says so, listing what it did name:

    >>> try:
    ...     parse_variable_attributes(
    ...         {"time": {"units": "days since 1850-01-01", "axis": "T"}}
    ...     )
    ... except NoCalendarError as error:
    ...     sorted(error.attributes)
    ['axis', 'units']
    """
    name = find_time_variable(variable_attributes)

    return ParsedVariableAttributes(
        time=(
            None
            if name is None
            else _parse_time_variable(name, variable_attributes[name])
        ),
    )


def find_time_variable(
    variable_attributes: Mapping[str, Mapping[str, object]],
) -> str | None:
    """
    Find which of a file's variables is its time coordinate

    By the markers CF gives a time coordinate, most specific first: an `axis` of `T`,
    then a `standard_name` of `time`, then the name
    [DEFAULT_TIME_VARIABLE][esmporium.headers.DEFAULT_TIME_VARIABLE]. The first marker
    any variable carries decides.

    Parameters
    ----------
    variable_attributes
        Every variable's attributes, keyed by variable name

    Returns
    -------
    :
        The time variable's name, or `None` if no variable is marked as one

    Raises
    ------
    ManyTimeVariablesError
        More than one variable carries the first marker any variable carries

    Examples
    --------
    >>> find_time_variable(
    ...     {"time": {"axis": "T"}, "lat": {"axis": "Y"}, "time_bnds": {}}
    ... )
    'time'

    >>> find_time_variable({"t": {"standard_name": "time"}})
    't'
    """
    by_axis = tuple(
        name
        for name, attributes in variable_attributes.items()
        if _as_text(attributes.get(CF_AXIS_ATTRIBUTE)) == "T"
    )
    by_standard_name = tuple(
        name
        for name, attributes in variable_attributes.items()
        if _as_text(attributes.get(CF_STANDARD_NAME_ATTRIBUTE)) == "time"
    )
    by_name = tuple(
        name for name in variable_attributes if name == DEFAULT_TIME_VARIABLE
    )

    for marked in (by_axis, by_standard_name, by_name):
        if len(marked) > 1:
            raise ManyTimeVariablesError(marked)

        if marked:
            return marked[0]

    return None


def _parse_time_variable(
    name: str, attributes: Mapping[str, object]
) -> ParsedTimeVariable:
    """
    Parse what a time variable's attributes say about it

    Parameters
    ----------
    name
        The time variable's name

    Attributes
    ----------
        Its attributes

    Returns
    -------
    :
        The axis its values are on, and which variables hold its bounds

    Raises
    ------
    NoTimeUnitsError
        The attributes do not include `units`

    NoCalendarError
        The attributes do not include `calendar`, or it is empty

    UnknownTimeUnitsError
        The `units` attribute is not a string we read
    """
    if CF_UNITS_ATTRIBUTE not in attributes:
        raise NoTimeUnitsError(attributes)

    units = TimeUnits.parse(_as_text(attributes[CF_UNITS_ATTRIBUTE]) or "")
    calendar = _as_text(attributes.get(CF_CALENDAR_ATTRIBUTE))
    if not calendar:
        raise NoCalendarError(attributes)

    return ParsedTimeVariable(
        name=name,
        axis=TimeAxis(units=units, calendar=calendar),
        calendar_raw=calendar,
        bounds_variable=_as_text(attributes.get(CF_BOUNDS_ATTRIBUTE)) or None,
        climatology_variable=(
            _as_text(attributes.get(CF_CLIMATOLOGY_ATTRIBUTE)) or None
        ),
    )


def _as_text(value: object) -> str | None:
    """
    Read an attribute value as text

    Parameters
    ----------
    value
        The value a header parser handed back, untouched

    Returns
    -------
    :
        The value as text, or `None` if there was no value

    Notes
    -----
    `bytes` is decoded rather than stringified, because a classic netCDF `NC_CHAR`
    attribute is bytes on the wire and `str(b"noleap")` is `"b'noleap'"` -- a calendar
    name no calendar library has heard of, arrived at silently.
    """
    if value is None:
        return None

    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")

    return str(value)
