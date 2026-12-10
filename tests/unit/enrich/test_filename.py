"""
Tests of parsing a time range out of a filename
"""

from __future__ import annotations

import pytest

from esmporium.datasets import Assumption, InformationSource, NoRangeReason
from esmporium.datasets.no_time_axis import NO_TIME_AXIS_INTERVALS_BY_PROJECT
from esmporium.datasets.time import TimeDelta, TimeRange, TimeStep, total_months
from esmporium.enrich.filename import (
    CLIMATOLOGY_SUFFIX,
    FILENAME_TIME_PARSERS_BY_PROJECT,
    CalendarRequiredError,
    PublishedRange,
    StampPrecisionMismatchError,
    UnknownProjectFilenameTimeParserError,
    UnreadableTimestampError,
    parse_filename,
    parse_trailing_range,
    parser_for_project,
    step_of_stamp,
)
from esmporium.enrich.reporting_intervals import (
    UnknownProjectClimatologyIntervalsError,
    UnknownReportingIntervalError,
    delta_of_reporting_interval,
)

from .recorded_headers import RECORDED_HEADER_PARAMS


def half_open(read: PublishedRange, reporting_interval: str) -> TimeRange:
    """
    Get the natural half-open range of what a filename published

    Parameters
    ----------
    read
        What the filename published

    reporting_interval
        The dataset's reporting interval, which gives the width of the last step

    Returns
    -------
    :
        The range, at the precision its start stamp is written to
    """
    return read.to_half_open(
        precision=step_of_stamp(read.start_raw),
        reports_every=delta_of_reporting_interval(reporting_interval),
    )


# ---------------------------------------------------------------- real filenames


@pytest.mark.parametrize(
    ("project", "reporting_interval", "filename", "published", "extent"),
    [
        (
            "CMIP5",
            "mon",
            "tas_Amon_HadGEM2-ES_historical_r1i1p1_185912-188411.nc",
            ("185912", "188411"),
            # December 1859 to November 1884 inclusive, which is twenty-five years
            300,
        ),
        (
            "CMIP5",
            "yr",
            "co2_Ayr_CanESM2_historical_r1i1p1_1850-2005.nc",
            ("1850", "2005"),
            156,
        ),
        (
            "CMIP6",
            "mon",
            "tas_Amon_ACCESS-ESM1-5_historical_r1i1p1f1_gn_185001-201412.nc",
            ("185001", "201412"),
            # 1850 to 2014 inclusive is 165 years
            1980,
        ),
        (
            "CMIP6",
            "mon",
            "tas_Amon_GFDL-ESM4_piControl_r1i1p1f1_gr1_320001-325012.nc",
            ("320001", "325012"),
            612,
        ),
        (
            # A CMIP6-shaped name under its own experiment, because a CMIP6Plus
            # document *is* a CMIP6 document -- same DRS, same facet names, read by
            # CMIP6's naming table with nothing invented. That is pinned against a
            # live document in
            # `tests/integration/requirements/test_cmip6plus_registration.py`; what
            # is pinned here is only that the key reaches a parser.
            "CMIP6Plus",
            "mon",
            "tas_Amon_MIROC6_esm-hist_r1i1p1f1_gn_185001-202012.nc",
            ("185001", "202012"),
            # 1850 to 2020 inclusive is 171 years
            2052,
        ),
    ],
)
def test_reading_a_monthly_or_yearly_filename(
    project, reporting_interval, filename, published, extent
):
    """
    The calendar-free cases, which cost nothing and need nothing installed
    """
    read = parser_for_project(project)(filename)

    assert (read.start_raw, read.end_raw) == published
    assert half_open(read, reporting_interval).extent.count == extent


def test_a_single_month_file_holds_one_month():
    """
    The case which catches a conversion that subtracted the published values
    """
    read = parse_trailing_range(
        "tas_Amon_GFDL-ESM4_piControl_r1i1p1f1_gr1_320001-320001.nc"
    )

    assert half_open(read, "mon").extent == TimeDelta(1, TimeStep.MONTHS)


def test_a_climatology_keeps_its_range_and_its_suffix():
    """
    A CMIP climatology appends `-clim`, which is not part of the range
    """
    read = parse_trailing_range(
        "tas_Amon_ACCESS-ESM1-5_historical_r1i1p1f1_gn_185001-185012-clim.nc"
    )

    assert (read.start_raw, read.end_raw) == ("185001", "185012")
    assert read.suffix == CLIMATOLOGY_SUFFIX
    assert read.is_climatology
    assert half_open(read, "monC").extent == TimeDelta(12, TimeStep.MONTHS)


def test_a_cmip5_climatology_is_read_the_same_way():
    """
    One parser strips `-clim` for every project

    CMIP5 spells the interval `monClim` where CMIP6 spells it `monC`, but the suffix
    on the filename is the same.
    """
    read = parse_trailing_range(
        "difvho_Oclim_HadGEM2-ES_historical_r1i1p1_185001-185012-clim.nc"
    )

    assert (read.start_raw, read.end_raw) == ("185001", "185012")
    assert read.suffix == CLIMATOLOGY_SUFFIX
    assert half_open(read, "monClim").extent == TimeDelta(12, TimeStep.MONTHS)


def test_a_monthly_file_has_no_suffix():
    """
    `None` when nothing follows the range
    """
    read = parse_trailing_range(
        "tas_Amon_ACCESS-ESM1-5_historical_r1i1p1f1_gn_185001-185012.nc"
    )

    assert not read.is_climatology

    assert read.suffix is None


@pytest.mark.parametrize(
    ("project", "filename"),
    [
        ("CMIP5", "areacella_fx_HadGEM2-ES_historical_r0i0p0.nc"),
        ("CMIP6", "areacella_fx_ACCESS-ESM1-5_historical_r1i1p1f1_gn.nc"),
        ("CMIP6Plus", "areacella_fx_MIROC6_esm-hist_r1i1p1f1_gn.nc"),
        # No CMIP7 row: every CMIP7 filename recorded in `tests/test-data/search` is
        # daily, so there is no `fx` one to copy and inventing its branding would be
        # the guess this registry exists to avoid. That CMIP7 reads `fx` as having no
        # time axis is covered by
        # `test_fx_means_no_time_axis_in_every_project_we_know`, which needs no
        # filename.
    ],
)
def test_a_fixed_field_has_no_range_and_says_so_quietly(project, filename):
    """
    `None` rather than an error: there is nothing wrong with an `fx` file
    """
    assert parser_for_project(project)(filename) is None


def test_a_hyphenated_model_name_is_not_mistaken_for_a_range():
    """
    Only the last field is split on `-`, never the whole name

    `MPI-M-MPI-ESM1-2-HR` and `EUR-12` are both full of hyphens, and a parser which
    split the stem would find a "range" in either. A CORDEX-shaped name because it is
    the worst case to hand; this calls the parser directly, rather than through
    `parser_for_project`, which has no parser for that project.
    """
    assert (
        parse_trailing_range(
            "orog_EUR-12_MPI-M-MPI-ESM1-2-HR_historical_r1i1p1f1"
            "_GERICS_REMO2020_v1_fx.nc"
        )
        is None
    )


# ------------------------------------------------------------------ sub-daily data


@pytest.mark.parametrize(
    ("filename", "reporting_interval", "published", "precision"),
    [
        (
            "tasmax_day_HadGEM2-ES_historical_r1i1p1_19591201-19841130.nc",
            "day",
            ("19591201", "19841130"),
            TimeStep.DAYS,
        ),
        (
            "pr_3hr_ACCESS-ESM1-5_historical_r1i1p1f1_gn_185001010300-185101010000.nc",
            "3hr",
            ("185001010300", "185101010000"),
            TimeStep.MINUTES,
        ),
        (
            # The same twelve-digit stamp in CMIP5's spelling, which has no grid
            # label and no `f` in its ensemble member. The digit ladder is read off
            # the string, so one parser serves both.
            "pr_3hr_IPSL-CM5A-LR_historical_r1i1p1_197901010300-198001010000.nc",
            "3hr",
            ("197901010300", "198001010000"),
            TimeStep.MINUTES,
        ),
        (
            # A real CMIP7 filename, off a recorded ESGF-NG response
            # (`tests/test-data/search/esgf-ng-stac-cmip7-east-search.json`). Its DRS
            # looks nothing like CMIP6's -- a branded variable, a region, a grid label
            # where CMIP6 puts none -- and the range is still the last field, which is
            # why one parser serves every project we know.
            "tas_tavg-h2m-hxy-u_day_glb_g120_CanESM5-1_1pctCO2_r1i1p2f1"
            "_18500101-18601231.nc",
            "day",
            ("18500101", "18601231"),
            TimeStep.DAYS,
        ),
        (
            # A CORDEX-shaped name, here because its half-hour stamps and
            # hyphen-laden fields are the hardest thing the parser is asked to cope
            # with. Called directly rather than through `parser_for_project`, which
            # has no parser for that project.
            "pr_EUR-12_MPI-M-MPI-ESM1-2-HR_historical_r1i1p1f1_GERICS_REMO2020"
            "_v1_1hr_195001010030-195001312330.nc",
            "1hr",
            ("195001010030", "195001312330"),
            TimeStep.MINUTES,
        ),
    ],
)
def test_sub_monthly_filenames_are_read_and_not_placed_on_an_axis(
    filename, reporting_interval, published, precision
):
    """
    The stamps are read as written, and there is no natural axis to put them on

    An exact dated range comes from a file's time bounds, so the filename is not
    padded out to a date to stand in for them.
    """
    read = parse_trailing_range(filename)

    assert (read.start_raw, read.end_raw) == published
    assert step_of_stamp(read.start_raw) is precision
    with pytest.raises(CalendarRequiredError):
        half_open(read, reporting_interval)


# ----------------------------------------------------------------- stamp precision


@pytest.mark.parametrize(
    ("stamp", "expected"),
    [
        ("1850", TimeStep.YEARS),
        ("185001", TimeStep.MONTHS),
        ("18500101", TimeStep.DAYS),
        ("1850010103", TimeStep.HOURS),
        ("185001010300", TimeStep.MINUTES),
    ],
)
def test_how_precisely_a_stamp_is_written(stamp, expected):
    """
    Read off its length, which is all a filename gives us to go on
    """
    assert step_of_stamp(stamp) == expected


@pytest.mark.parametrize(
    "stamp", ["185", "18500101000000", "", "1850-01", "185x01", "18500101003000"]
)
def test_a_stamp_we_cannot_read_is_refused(stamp):
    """
    Fourteen digits -- seconds -- included: `subhr` has no step width either, so
    reading it as minutes would be a wrong answer presented as a right one
    """
    with pytest.raises(UnreadableTimestampError):
        step_of_stamp(stamp)


# --------------------------------------------------------------- what we refuse


def test_a_range_written_to_a_precision_we_do_not_read_is_kept_raw():
    """
    The parser keeps the stamps as written, and reading their precision refuses them
    rather than reading to the minute and being wrong by whatever the rest said
    """
    read = parse_trailing_range(
        "pr_1hr_X_historical_r1i1p1f1_gn_18500101000000-18500102000000.nc"
    )

    assert read.start_raw == "18500101000000"
    with pytest.raises(UnreadableTimestampError):
        step_of_stamp(read.start_raw)


def test_an_unknown_project_has_no_parser_and_no_fallback():
    """
    Where a filename puts its range is a project's own convention
    """
    with pytest.raises(UnknownProjectFilenameTimeParserError, match="MIP1"):
        parser_for_project("MIP1")


def test_a_project_can_be_added_without_forking_anything():
    """
    The registry idiom `GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT` already sets
    """

    def parse_mip1(filename):
        """Pretend MIP1 writes its range first"""
        start_raw, end_raw = filename.split("_")[0].split("-")

        return PublishedRange(start_raw, end_raw)

    parser = parser_for_project(
        "MIP1", parsers={**FILENAME_TIME_PARSERS_BY_PROJECT, "MIP1": parse_mip1}
    )
    read = parser("185001-185012_tas_MIP1.nc")

    assert half_open(read, "mon").extent == TimeDelta(12, TimeStep.MONTHS)


def test_the_two_registries_name_the_same_projects():
    """
    Or a project would parse its filenames and then not know what `fx` means

    They are separate mappings because they answer separate questions, and a project
    in one and not the other is a half-registered project: the thing to notice is
    that adding one entry means adding both.
    """
    assert set(FILENAME_TIME_PARSERS_BY_PROJECT) == set(
        NO_TIME_AXIS_INTERVALS_BY_PROJECT
    )


# -------------------------------------------------------- everything a filename says


def parsed_range(filename: str, project: str, reporting_interval: str):
    """
    Parse a filename and get its natural range as plain numbers

    Parameters
    ----------
    filename
        The filename

    project
        The project it belongs to

    reporting_interval
        The dataset's reporting interval

    Returns
    -------
    :
        The range's start and end, or `None` with the reason there is no range
    """
    parsed = parse_filename(
        filename, project=project, reporting_interval=reporting_interval
    )
    assert parsed is not None
    if parsed.natural is None:
        return None, parsed.no_range_because

    return parsed.natural.range.start.value, parsed.natural.range.end_exclusive.value


def test_a_monthly_filename_gives_its_range_and_says_what_it_assumed():
    parsed = parse_filename(
        "tas_Amon_HadGEM2-ES_historical_r1i1p1_185912-188411.nc",
        project="CMIP5",
        reporting_interval="mon",
    )

    assert parsed is not None
    assert parsed.precision is TimeStep.MONTHS
    assert parsed.published.start_raw == "185912"
    assert parsed.natural is not None
    assert (
        parsed.natural.range.start.value,
        parsed.natural.range.end_exclusive.value,
    ) == (total_months(1859, 12), total_months(1884, 12))
    assert parsed.natural.source is InformationSource.FILENAME
    assert parsed.natural.assumption is Assumption.LAST_STEP_IS_ONE_REPORTING_INTERVAL
    assert parsed.no_range_because is None


def test_a_yearly_filename_gives_whole_years():
    assert parsed_range(
        "tas_yr_MODEL_historical_r1i1p1f1_gn_1850-2014.nc", "CMIP6", "yr"
    ) == (1850, 2015)


@pytest.mark.parametrize(
    ("filename", "project", "reporting_interval"),
    [
        pytest.param(
            "tas_Amon_ACCESS-ESM1-5_historical_r1i1p1f1_gn_185001-185012-clim.nc",
            "CMIP6",
            "mon",
            id="a -clim filename",
        ),
        pytest.param(
            "phalf_Amon_E3SM-1-0_historical_r1i1p1f1_gr_185001-189912.nc",
            "CMIP6",
            "monC",
            id="CMIP6 monC with a plain filename",
        ),
        pytest.param(
            "rsut_E1hrClimMon_HadGEM3-GC31-LL_historical_r1i1p1f3_gn_185001010030-185012312330.nc",
            "CMIP6",
            "1hrCM",
            id="CMIP6 1hrCM, stamped finer than a month",
        ),
        pytest.param(
            "difvho_Oclim_HadGEM2-ES_historical_r1i1p1_185001-185012.nc",
            "CMIP5",
            "monClim",
            id="CMIP5 monClim with a plain filename",
        ),
    ],
)
def test_a_climatology_gives_no_range(filename, project, reporting_interval):
    """
    Its stamps are the period averaged over, not a run of data

    Labelled by its filename or by its reporting interval, and either is enough. The
    label is checked before the stamps' precision, so a climatology stamped to the
    minute says it is a climatology.
    """
    assert parsed_range(filename, project, reporting_interval) == (
        None,
        NoRangeReason.CLIMATOLOGY,
    )


def test_a_cmip7_monthly_filename_gives_a_range():
    """
    CMIP7 has no climatology frequency, so `mon` is a run of data
    """
    assert parsed_range(
        "tas_tavg-h2m-hxy-u_mon_glb_g100_MODEL_historical_r1i1p1f1_185001-201412.nc",
        "CMIP7",
        "mon",
    ) == (total_months(1850, 1), total_months(2015, 1))


@pytest.mark.parametrize(
    ("filename", "reporting_interval"),
    [
        ("tas_day_CanESM5_historical_r1i1p1f1_gn_18500101-18601231.nc", "day"),
        ("tas_3hr_MODEL_historical_r1i1p1f1_gn_185001010300-185101010000.nc", "3hr"),
    ],
)
def test_a_filename_stamped_finer_than_a_month_keeps_its_stamps_and_gives_no_range(
    filename, reporting_interval
):
    parsed = parse_filename(
        filename, project="CMIP6", reporting_interval=reporting_interval
    )

    assert parsed is not None
    assert parsed.natural is None
    assert parsed.no_range_because is NoRangeReason.FINER_THAN_A_MONTH
    assert parsed.published.start_raw.startswith("18500101")


def test_a_fixed_field_s_filename_says_nothing():
    assert (
        parse_filename(
            "areacella_fx_HadGEM2-ES_historical_r0i0p0.nc",
            project="CMIP5",
            reporting_interval="fx",
        )
        is None
    )


def test_stamps_written_to_different_precisions_are_refused():
    with pytest.raises(StampPrecisionMismatchError):
        parse_filename(
            "tas_Amon_MODEL_historical_r1i1p1f1_gn_185001-1850.nc",
            project="CMIP6",
            reporting_interval="mon",
        )


def test_a_project_whose_filenames_we_do_not_parse_is_refused():
    with pytest.raises(UnknownProjectFilenameTimeParserError):
        parse_filename(
            "tas_MODEL_185001-185012.nc", project="CORDEX", reporting_interval="mon"
        )


def test_a_project_whose_climatologies_we_do_not_know_is_refused():
    with pytest.raises(UnknownProjectClimatologyIntervalsError):
        parse_filename(
            "tas_MODEL_185001-185012.nc",
            project="MIP1",
            reporting_interval="mon",
            parsers={**FILENAME_TIME_PARSERS_BY_PROJECT, "MIP1": parse_trailing_range},
        )


def test_an_interval_whose_width_we_do_not_know_is_refused():
    with pytest.raises(UnknownReportingIntervalError):
        parse_filename(
            "tas_MODEL_historical_185001-185012.nc",
            project="CMIP6",
            reporting_interval="subhr",
        )


def test_a_project_s_parser_decides_what_marks_a_climatology():
    """
    A project which marks a climatology some other way is believed

    `MIP1` here marks one by ending its filenames `_clim`, which no CMIP project does.
    """

    def parse_mip1(filename: str) -> PublishedRange | None:
        published = parse_trailing_range(filename.removesuffix("_clim.nc") + ".nc")
        if published is None:
            return None

        return PublishedRange(
            start_raw=published.start_raw,
            end_raw=published.end_raw,
            is_climatology=filename.endswith("_clim.nc"),
        )

    parsed = parse_filename(
        "tas_MIP1_185001-185012_clim.nc",
        project="MIP1",
        reporting_interval="mon",
        parsers={**FILENAME_TIME_PARSERS_BY_PROJECT, "MIP1": parse_mip1},
        climatology_intervals={"MIP1": frozenset()},
    )

    assert parsed is not None
    assert parsed.no_range_because is NoRangeReason.CLIMATOLOGY


@pytest.mark.parametrize("recording", RECORDED_HEADER_PARAMS)
def test_the_range_a_recorded_file_s_name_gives(recording):
    expected = (
        (None, NoRangeReason.FINER_THAN_A_MONTH)
        if recording.filename_natural is None
        else recording.filename_natural
    )

    assert (
        parsed_range(
            recording.filename, recording.project, recording.reporting_interval
        )
        == expected
    )
