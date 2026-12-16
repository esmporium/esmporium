"""
Tests of parsing a file's first and last time bounds into the range its data spans

Arranged as the parser decides: the two halves must be about one variable, then a
labelled climatology gives no range, then no bounds give no range, then climatology
bounds give one only when their steps meet end to end, and otherwise the bounds are
the range.

```text
  name mismatch ───────────────────► TimeVariableMismatchError
  monC / 1hrCM / monClim label ────► CLIMATOLOGY
  no bounds ───────────────────────► NO_BOUNDS
  climatology, pairs not read ─────► CLIMATOLOGY_BOUNDS_NOT_CHECKED
  climatology, a gap or overlap ───► CLIMATOLOGY_BOUNDS_NOT_CONTIGUOUS
  climatology, end to end ─────────► range
  ordinary bounds ─────────────────► dated range, and a natural one
```
"""

from __future__ import annotations

import pytest

from esmporium.datasets import Assumption, InformationSource, NoRangeReason
from esmporium.datasets.time import (
    TimeAxis,
    TimeStep,
    TimeUnits,
    total_months,
)
from esmporium.enrich.variable_attributes import (
    ParsedTimeVariable,
    parse_variable_attributes,
)
from esmporium.enrich.variable_values import (
    TimeVariableMismatchError,
    natural_step_for,
    parse_variable_values,
)
from esmporium.headers import BoundsAttribute, FirstAndLastTimeBounds

from .recorded_headers import RECORDED_HEADER_PARAMS

NOLEAP_DAYS = TimeAxis(TimeUnits(TimeStep.DAYS, "1850-01-01"), "noleap")


def time_variable(
    *, bounds: str | None = "time_bnds", climatology: str | None = None
) -> ParsedTimeVariable:
    """
    Get what a monthly `noleap` time variable's attributes say

    Parameters
    ----------
    bounds
        The variable its `bounds` attribute names

    climatology
        The variable its `climatology` attribute names

    Returns
    -------
    :
        The parsed time variable, named `time`
    """
    return ParsedTimeVariable(
        name="time",
        axis=NOLEAP_DAYS,
        calendar_raw="noleap",
        bounds_variable=bounds,
        climatology_variable=climatology,
    )


def values(
    pairs: list[tuple[float, float]],
    *,
    bounds_attribute: BoundsAttribute | None = BoundsAttribute.BOUNDS,
    every_pair_read: bool = True,
    time_variable_name: str = "time",
) -> FirstAndLastTimeBounds:
    """
    Get what a reader would read from a time variable with these bounds

    Parameters
    ----------
    pairs
        Every step's lower and upper bound, in order

    bounds_attribute
        Which attribute named them, or `None` for a time variable with no bounds

    every_pair_read
        Whether every pair was read, which a reader does only for climatology bounds
        stored in one piece

    time_variable_name
        The variable the values were read from

    Returns
    -------
    :
        The first and last values and bounds, and every pair if they were read
    """
    has_bounds = bounds_attribute is not None
    is_climatology = bounds_attribute is BoundsAttribute.CLIMATOLOGY

    return FirstAndLastTimeBounds(
        time_variable=time_variable_name,
        n_steps=len(pairs),
        first_value=(pairs[0][0] + pairs[0][1]) / 2,
        last_value=(pairs[-1][0] + pairs[-1][1]) / 2,
        bounds_attribute=bounds_attribute,
        bounds_variable=(
            None
            if not has_bounds
            else "climatology_bnds"
            if is_climatology
            else "time_bnds"
        ),
        first_bounds=pairs[0] if has_bounds else None,
        last_bounds=pairs[-1] if has_bounds else None,
        climatology_bounds=(
            tuple(pairs) if is_climatology and every_pair_read else None
        ),
    )


MONTHS_OF_1850 = [
    (0.0, 31.0),
    (31.0, 59.0),
    (59.0, 90.0),
    (90.0, 120.0),
    (120.0, 151.0),
    (151.0, 181.0),
    (181.0, 212.0),
    (212.0, 243.0),
    (243.0, 273.0),
    (273.0, 304.0),
    (304.0, 334.0),
    (334.0, 365.0),
]
"""Every month of 1850 on a `noleap` calendar, in days since 1850-01-01"""


def parse(bounds: FirstAndLastTimeBounds, variable: ParsedTimeVariable, **kwargs):
    """
    Parse a CMIP7 monthly file's time values, unless told otherwise

    CMIP7 has no climatology frequency, so its climatology bounds are judged by
    whether they meet end to end.
    """
    return parse_variable_values(
        bounds,
        variable,
        **{"project": "CMIP7", "reporting_interval": "mon", **kwargs},
    )


# --------------------------------------------------------------- the two halves


def test_values_and_attributes_about_different_variables_are_refused():
    """
    One variable's values on another's units and calendar would look right and not be
    """
    with pytest.raises(TimeVariableMismatchError) as caught:
        parse(values(MONTHS_OF_1850, time_variable_name="time1"), time_variable())

    assert (caught.value.values_of, caught.value.attributes_of) == ("time1", "time")


# ------------------------------------------------------------ no range, and why


@pytest.mark.parametrize(
    ("project", "reporting_interval"),
    [("CMIP6", "monC"), ("CMIP6", "1hrCM"), ("CMIP5", "monClim")],
)
def test_a_labelled_climatology_gives_no_range_whatever_its_bounds(
    project, reporting_interval
):
    """
    Even bounds a month wide meeting end to end, as an E3SM-1-0 `monC` file has
    """
    parsed = parse(
        values(MONTHS_OF_1850),
        time_variable(),
        project=project,
        reporting_interval=reporting_interval,
    )

    assert (parsed.dated, parsed.natural) == (None, None)
    assert parsed.no_range_because is NoRangeReason.CLIMATOLOGY


def test_a_time_variable_with_no_bounds_gives_no_range():
    """
    Usual for data at instants; the values alone would need a guess at a step's width
    """
    parsed = parse(
        values(MONTHS_OF_1850, bounds_attribute=None), time_variable(bounds=None)
    )

    assert (parsed.dated, parsed.natural) == (None, None)
    assert parsed.no_range_because is NoRangeReason.NO_BOUNDS


def test_climatology_bounds_not_all_read_give_no_range():
    """
    Stored a pair at a time, reading every pair would cost about a request per step
    """
    parsed = parse(
        values(
            MONTHS_OF_1850,
            bounds_attribute=BoundsAttribute.CLIMATOLOGY,
            every_pair_read=False,
        ),
        time_variable(bounds=None, climatology="climatology_bnds"),
    )

    assert parsed.no_range_because is NoRangeReason.CLIMATOLOGY_BOUNDS_NOT_CHECKED


@pytest.mark.parametrize(
    "pairs",
    [
        pytest.param(
            [(0.0, 31.0), (32.0, 59.0), (59.0, 90.0)], id="a gap between two steps"
        ),
        pytest.param(
            [(0.0, 31.0), (30.0, 59.0), (59.0, 90.0)], id="two steps overlapping"
        ),
        pytest.param(
            [(0.0, 10950.0 + 31), (31.0, 10950.0 + 59), (59.0, 10950.0 + 90)],
            id="a multi-year climatology, every step spanning thirty years",
        ),
    ],
)
def test_climatology_bounds_which_do_not_meet_end_to_end_give_no_range(pairs):
    parsed = parse(
        values(pairs, bounds_attribute=BoundsAttribute.CLIMATOLOGY),
        time_variable(bounds=None, climatology="climatology_bnds"),
    )

    assert (parsed.dated, parsed.natural) == (None, None)
    assert parsed.no_range_because is NoRangeReason.CLIMATOLOGY_BOUNDS_NOT_CONTIGUOUS


# --------------------------------------------------------------------- a range


def test_ordinary_bounds_are_the_dated_range_exactly(needs_cftime):
    parsed = parse(values(MONTHS_OF_1850), time_variable())

    assert parsed.no_range_because is None
    assert parsed.dated is not None
    assert parsed.dated.range.axis == NOLEAP_DAYS
    assert (
        parsed.dated.range.start.value,
        parsed.dated.range.end_exclusive.value,
    ) == (0.0, 365.0)
    assert parsed.dated.source is InformationSource.VARIABLE_VALUES
    assert parsed.dated.assumption is None


def test_bounds_on_month_edges_give_a_natural_range_resting_on_nothing(needs_cftime):
    parsed = parse(values(MONTHS_OF_1850), time_variable())

    assert parsed.natural is not None
    assert (
        parsed.natural.range.start.value,
        parsed.natural.range.end_exclusive.value,
    ) == (total_months(1850, 1), total_months(1851, 1))
    assert parsed.natural.source is InformationSource.VARIABLE_VALUES
    assert parsed.natural.assumption is None


@pytest.mark.parametrize(
    "pairs",
    [
        pytest.param([(0.0, 31.0), (31.0, 349.0)], id="ends on 16 December"),
        pytest.param([(15.0, 31.0), (31.0, 365.0)], id="starts on 16 January"),
    ],
)
def test_a_part_month_is_counted_as_covered_and_says_so(pairs, needs_cftime):
    """
    The dated range keeps where the data really starts and ends
    """
    parsed = parse(values(pairs), time_variable())

    assert parsed.natural is not None
    assert (
        parsed.natural.range.start.value,
        parsed.natural.range.end_exclusive.value,
    ) == (total_months(1850, 1), total_months(1851, 1))
    assert parsed.natural.assumption is Assumption.PART_STEPS_COUNT_AS_COVERED
    assert parsed.dated is not None
    assert (
        parsed.dated.range.start.value,
        parsed.dated.range.end_exclusive.value,
    ) == (pairs[0][0], pairs[-1][1])


def test_yearly_data_gives_whole_years(needs_cftime):
    parsed = parse(
        values([(0.0, 365.0), (365.0, 730.0)]), time_variable(), reporting_interval="yr"
    )

    assert parsed.natural is not None
    assert (
        parsed.natural.range.start.value,
        parsed.natural.range.end_exclusive.value,
    ) == (1850, 1852)


def test_daily_data_gives_whole_months(needs_cftime):
    parsed = parse(
        values([(0.0, 1.0), (364.0, 365.0)]), time_variable(), reporting_interval="day"
    )

    assert parsed.natural is not None
    assert parsed.natural.range.axis.units.step is TimeStep.MONTHS


def test_climatology_bounds_which_meet_end_to_end_are_a_run_of_data(needs_cftime):
    """
    A monthly mean of daily minima, as CMIP7's `tminavg`
    """
    parsed = parse(
        values(MONTHS_OF_1850, bounds_attribute=BoundsAttribute.CLIMATOLOGY),
        time_variable(bounds=None, climatology="climatology_bnds"),
    )

    assert parsed.no_range_because is None
    assert parsed.natural is not None
    assert (
        parsed.natural.range.start.value,
        parsed.natural.range.end_exclusive.value,
    ) == (total_months(1850, 1), total_months(1851, 1))


def test_climatology_steps_apart_by_less_than_the_tolerance_still_meet(needs_cftime):
    """
    Within a second, as a bound stored as a float comes back
    """
    half_a_second = 0.5 / 86_400
    pairs = [(0.0, 31.0), (31.0 + half_a_second, 59.0), (59.0 - half_a_second, 90.0)]

    parsed = parse(
        values(pairs, bounds_attribute=BoundsAttribute.CLIMATOLOGY),
        time_variable(bounds=None, climatology="climatology_bnds"),
    )

    assert parsed.no_range_because is None


@pytest.mark.parametrize(
    ("reporting_interval", "expected"),
    [
        ("yr", TimeStep.YEARS),
        ("dec", TimeStep.YEARS),
        ("mon", TimeStep.MONTHS),
        ("day", TimeStep.MONTHS),
        ("3hr", TimeStep.MONTHS),
    ],
)
def test_which_natural_step_a_range_is_counted_in(reporting_interval, expected):
    assert natural_step_for(reporting_interval) is expected


# ------------------------------------------------------------ the recorded files


@pytest.mark.parametrize("recording", RECORDED_HEADER_PARAMS)
def test_the_range_a_recorded_file_s_time_bounds_give(recording, needs_cftime):
    """
    Read, then the time variable parsed, then its values: the whole path

    The CMIP7 `tminavg` file goes through the climatology check, and passes it: 336
    one-month steps meeting end to end.
    """
    header = recording.read()
    assert header.time_bounds is not None
    time = parse_variable_attributes(header.variable_attributes).time
    assert time is not None

    parsed = parse_variable_values(
        header.time_bounds,
        time,
        project=recording.project,
        reporting_interval=recording.reporting_interval,
    )

    assert parsed.natural is not None
    assert (
        parsed.natural.range.start.value,
        parsed.natural.range.end_exclusive.value,
    ) == recording.natural
    assert parsed.natural.assumption is None
