"""
Tests of what a reporting interval means: how wide a step is, and whether it is a
climatology
"""

from __future__ import annotations

import pytest

from esmporium.datasets.time import TimeDelta, TimeStep
from esmporium.enrich.filename import FILENAME_TIME_PARSERS_BY_PROJECT
from esmporium.enrich.reporting_intervals import (
    CLIMATOLOGY_INTERVALS_BY_PROJECT,
    UnknownProjectClimatologyIntervalsError,
    UnknownReportingIntervalError,
    delta_of_reporting_interval,
    is_climatology_interval,
)


@pytest.mark.parametrize(
    ("reporting_interval", "expected"),
    [
        ("yr", TimeDelta(1, TimeStep.YEARS)),
        ("dec", TimeDelta(10, TimeStep.YEARS)),
        ("mon", TimeDelta(1, TimeStep.MONTHS)),
        ("monC", TimeDelta(1, TimeStep.MONTHS)),
        ("monClim", TimeDelta(1, TimeStep.MONTHS)),
        ("day", TimeDelta(1, TimeStep.DAYS)),
        ("6hr", TimeDelta(6, TimeStep.HOURS)),
        ("3hr", TimeDelta(3, TimeStep.HOURS)),
        ("1hr", TimeDelta(1, TimeStep.HOURS)),
    ],
)
def test_how_wide_one_reporting_step_is(reporting_interval, expected):
    """
    The assumption a filename's half-open end rests on, checked by the time bounds
    """
    assert delta_of_reporting_interval(reporting_interval) == expected


def test_cmip5_and_cmip6_spell_a_monthly_climatology_differently():
    """
    `monClim` and `monC` are the same width, and both have to be known
    """
    assert delta_of_reporting_interval("monClim") == delta_of_reporting_interval("monC")


def test_an_interval_whose_width_we_do_not_know_is_refused():
    """
    `subhr` says the data is finer than hourly without saying how much finer
    """
    with pytest.raises(UnknownReportingIntervalError) as caught:
        delta_of_reporting_interval("subhr")

    assert caught.value.reporting_interval == "subhr"


@pytest.mark.parametrize(
    ("project", "reporting_interval", "expected"),
    [
        ("CMIP5", "monClim", True),
        ("CMIP5", "mon", False),
        # CMIP6's spelling means nothing to CMIP5.
        ("CMIP5", "monC", False),
        ("CMIP6", "monC", True),
        ("CMIP6", "1hrCM", True),
        ("CMIP6", "mon", False),
        ("CMIP6Plus", "monC", True),
        ("CMIP6Plus", "1hrCM", True),
        # CMIP7 has no climatology frequency; its climatologies are told apart by
        # their bounds.
        ("CMIP7", "mon", False),
        ("CMIP7", "monC", False),
    ],
)
def test_which_intervals_mean_a_climatology(project, reporting_interval, expected):
    assert is_climatology_interval(project, reporting_interval) is expected


def test_an_unknown_project_refuses_rather_than_saying_none_of_them():
    """
    "None of them" would let a climatology's averaging period be read as a run of data
    """
    with pytest.raises(UnknownProjectClimatologyIntervalsError) as caught:
        is_climatology_interval("CORDEX", "mon")

    assert caught.value.project == "CORDEX"


def test_a_project_can_be_added_without_forking_anything():
    intervals = {**CLIMATOLOGY_INTERVALS_BY_PROJECT, "MIP1": frozenset({"monC"})}

    assert is_climatology_interval("MIP1", "monC", intervals)


def test_every_project_whose_filenames_we_parse_knows_its_climatologies():
    """
    Or a project's filenames would parse and then fail on whether they are a
    climatology
    """
    assert set(FILENAME_TIME_PARSERS_BY_PROJECT) == set(
        CLIMATOLOGY_INTERVALS_BY_PROJECT
    )
