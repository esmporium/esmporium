"""
Tests of parsing a file's variable attributes

Note what is being passed in throughout: the attributes of the file's **variables**,
keyed by name. A CMIP file does not publish its own calendar globally, which is why
these tests never build a dict of global attributes and call it a header.
"""

from __future__ import annotations

import pytest

from esmporium.datasets.time import (
    TimeStep,
    UnknownTimeUnitsError,
    canonical_calendar,
)
from esmporium.enrich.variable_attributes import (
    ManyTimeVariablesError,
    NoCalendarError,
    NoTimeUnitsError,
    ParsedTimeVariable,
    find_time_variable,
    parse_variable_attributes,
)

from .recorded_headers import RECORDED_HEADER_PARAMS


def parse_time(attributes: dict[str, object]) -> ParsedTimeVariable | None:
    """
    Parse a file whose only variable is a time variable named `time`

    Parameters
    ----------
    attributes
        The time variable's attributes

    Returns
    -------
    :
        What the time variable says
    """
    return parse_variable_attributes({"time": attributes}).time


@pytest.mark.parametrize(
    ("attributes", "units", "calendar"),
    [
        (
            {"units": "days since 1850-01-01", "calendar": "noleap"},
            "days since 1850-01-01",
            "noleap",
        ),
        (
            {"units": "days since 0001-01-01 00:00:00", "calendar": "360_day"},
            "days since 0001-01-01 00:00:00",
            "360_day",
        ),
        (
            {"units": "hours since 1850-1-1", "calendar": "standard"},
            "hours since 1850-1-1",
            "standard",
        ),
    ],
)
def test_parsing_a_time_axis(attributes, units, calendar):
    """
    The units string is kept as the file wrote it, because that is the observation
    """
    axis = parse_time(attributes).axis

    assert str(axis.units) == units
    assert axis.calendar == calendar


def test_the_bounds_variable_is_named_and_other_attributes_are_ignored():
    """
    A time variable carries bounds, axis labels and long names too
    """
    parsed = parse_time(
        {
            "units": "days since 1850-01-01",
            "calendar": "noleap",
            "bounds": "time_bnds",
            "axis": "T",
            "long_name": "time",
            "standard_name": "time",
        }
    )

    assert parsed.axis.units.step == TimeStep.DAYS
    assert parsed.bounds_variable == "time_bnds"
    assert parsed.climatology_variable is None


def test_a_climatology_names_its_climatological_bounds():
    """
    Carried instead of `bounds`, as CMIP7's `tminavg` and `tmaxavg` files do
    """
    parsed = parse_time(
        {
            "units": "days since 1850-01-01",
            "calendar": "360_day",
            "climatology": "climatology_bnds",
        }
    )

    assert parsed.bounds_variable is None
    assert parsed.climatology_variable == "climatology_bnds"


@pytest.mark.parametrize("calendar", [None, "", b""])
def test_a_file_which_names_no_calendar_says_so(calendar):
    """
    Rather than assuming CF's `standard`

    CF's rule is how to read a file, not evidence of what the model ran, and a silent
    default is how a day count comes out wrong unnoticed. The message lists what the
    attributes did say, so whoever reads it can see what was there.
    """
    attributes: dict[str, object] = {"units": "days since 1850-01-01", "axis": "T"}
    if calendar is not None:
        attributes["calendar"] = calendar

    with pytest.raises(NoCalendarError, match=r"axis, .*units") as error:
        parse_time(attributes)

    assert error.value.attributes is attributes


def test_attributes_with_no_units_say_what_is_missing_and_why():
    """
    And point at the mistake most likely to have caused it

    Asking for global attributes and finding no `units` is exactly what happens if
    you read the wrong half of the header, so the message says so.
    """
    with pytest.raises(NoTimeUnitsError, match="global attributes"):
        parse_time({"long_name": "time", "axis": "T"})


def test_units_we_cannot_read_are_refused():
    """
    Rather than guessed at
    """
    with pytest.raises(UnknownTimeUnitsError):
        parse_time({"units": "fortnights since 1850-01-01"})


def test_a_character_attribute_stored_as_bytes_is_decoded():
    """
    Not stringified, which would give a calendar name of `b'noleap'`

    A classic netCDF `NC_CHAR` attribute is bytes on the wire, and `str()` of those
    is a name no calendar library has heard of -- arrived at silently, which is the
    worst way to be wrong.
    """
    axis = parse_time({"units": b"days since 1850-01-01", "calendar": b"noleap"}).axis

    assert axis.calendar == "noleap"
    assert str(axis.units) == "days since 1850-01-01"


# ------------------------------------------------------ which variable is time


def test_the_axis_marker_decides_before_the_name():
    """
    A variable called `time` which is not marked as the time axis is not taken for it
    """
    assert (
        find_time_variable(
            {"time": {"units": "days since 1850-01-01"}, "t": {"axis": "T"}}
        )
        == "t"
    )


def test_the_standard_name_decides_when_no_variable_is_marked_with_an_axis():
    assert (
        find_time_variable(
            {"time": {}, "t": {"standard_name": "time"}, "lat": {"axis": "Y"}}
        )
        == "t"
    )


def test_the_name_decides_when_no_variable_carries_a_marker():
    assert find_time_variable({"time": {}, "time_bnds": {}}) == "time"


def test_a_marker_stored_as_bytes_is_read():
    assert find_time_variable({"t": {"axis": b"T"}}) == "t"


def test_two_variables_marked_as_time_are_refused():
    """
    Picking one would be a guess about which the data is on
    """
    with pytest.raises(ManyTimeVariablesError) as caught:
        find_time_variable({"time": {"axis": "T"}, "time2": {"axis": "T"}})

    assert caught.value.names == ("time", "time2")


def test_a_file_with_no_time_variable_has_none():
    """
    A file of fixed fields, e.g. `areacella`
    """
    parsed = parse_variable_attributes(
        {"areacella": {"units": "m2"}, "lat": {"axis": "Y"}, "lon": {"axis": "X"}}
    )

    assert parsed.time is None


def test_the_time_variable_is_named_and_the_other_variables_change_nothing():
    alone = parse_variable_attributes(
        {"t": {"axis": "T", "units": "days since 1850-01-01", "calendar": "noleap"}}
    ).time
    among_others = parse_variable_attributes(
        {
            "t": {"axis": "T", "units": "days since 1850-01-01", "calendar": "noleap"},
            "tas": {"units": "K", "standard_name": "air_temperature"},
            "lat": {"axis": "Y", "units": "degrees_north"},
        }
    ).time

    assert alone is not None
    assert alone.name == "t"
    assert among_others == alone


@pytest.mark.parametrize("recording", RECORDED_HEADER_PARAMS)
def test_what_a_recorded_file_s_variables_say(recording):
    header = recording.read()

    time = parse_variable_attributes(header.variable_attributes).time

    assert time is not None
    assert time.name == "time"
    assert str(time.axis.units) == recording.units
    # Some recordings publish `365_day`, which the axis keeps as `noleap`.
    assert time.axis.calendar == canonical_calendar(recording.calendar)
    assert time.calendar_raw == recording.calendar
    if recording.name == "cmip7-netcdf4-climatology":
        assert (time.bounds_variable, time.climatology_variable) == (
            None,
            "climatology_bnds",
        )
    else:
        assert (time.bounds_variable, time.climatology_variable) == ("time_bnds", None)
