"""
What each reporting interval means, by project

How wide one step of a reporting interval is taken to be, and which intervals a project
uses only for multi-year climatologies. Shared by every parser which needs to know what
a dataset's reporting interval says: the filename's and the time values'.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from esmporium.datasets.time import TimeDelta, TimeStep

if TYPE_CHECKING:
    from collections.abc import Mapping

# This is a guess.
# Also support using the time bounds to figure this out
# as a "higher tier" source.
DELTA_BY_REPORTING_INTERVAL: Mapping[str, TimeDelta] = {
    "dec": TimeDelta(10, TimeStep.YEARS),
    "yr": TimeDelta(1, TimeStep.YEARS),
    "yrPt": TimeDelta(1, TimeStep.YEARS),
    "mon": TimeDelta(1, TimeStep.MONTHS),
    # Not in the CMIP6 vocabulary, and published for CMIP6 datasets all the same
    # (34 on the ESGF 1.5 bridge, recorded 2026-11).
    "month": TimeDelta(1, TimeStep.MONTHS),
    "monC": TimeDelta(1, TimeStep.MONTHS),
    "monClim": TimeDelta(1, TimeStep.MONTHS),
    "monPt": TimeDelta(1, TimeStep.MONTHS),
    "day": TimeDelta(1, TimeStep.DAYS),
    "6hr": TimeDelta(6, TimeStep.HOURS),
    "6hrPt": TimeDelta(6, TimeStep.HOURS),
    "6hrLev": TimeDelta(6, TimeStep.HOURS),
    "3hr": TimeDelta(3, TimeStep.HOURS),
    "3hrPt": TimeDelta(3, TimeStep.HOURS),
    "1hr": TimeDelta(1, TimeStep.HOURS),
    "1hrPt": TimeDelta(1, TimeStep.HOURS),
    "1hrCM": TimeDelta(1, TimeStep.HOURS),
}
"""
How wide one reporting step is taken to be, by the reporting interval which names it

**An assumption**, and the fast path: a filename's half-open end is its last stamp
advanced by one of these, so a `3hr` file whose last stamp is `...2100` is taken to
run to midnight, not to 22:00. That holds when the data's time bounds are contiguous
and each as wide as its interval says, and it is what the first lower and last upper
time bound of a file check.

The point intervals -- `yrPt`, `monPt`, `6hrPt`, `3hrPt`, `1hrPt` -- are a convention
rather than a fact. Their values are instants, not intervals, so "the last step is one
interval wide" says where the next instant would be rather than where the data ends.

Pooled across projects rather than keyed by one, because the vocabulary is shared --
`mon` means the same thing wherever it appears. `monClim` is CMIP5's spelling of what
CMIP6 calls `monC`, which is why both are here. An interval a project uses and we do
not list is an [UnknownReportingIntervalError][(m).UnknownReportingIntervalError],
which is the point: there is no width to guess at.
"""


CLIMATOLOGY_INTERVALS_BY_PROJECT: Mapping[str, frozenset[str]] = {
    "CMIP5": frozenset({"monClim"}),
    "CMIP6": frozenset({"monC", "1hrCM"}),
    # CMIP6Plus's frequency vocabulary is CMIP6's, checked on both ESGF-NG mirrors on
    # 2026-11-27. No CMIP6Plus climatology dataset was published to read, so how one
    # is labelled in its files is not confirmed.
    "CMIP6Plus": frozenset({"monC", "1hrCM"}),
    # TODO: check the CMIP7 vocabulary for a frequency or temporal label meaning a
    # climatology. Until then a CMIP7 climatology is told apart by whether its
    # climatology bounds meet end to end.
    # Checked and CMIP7 doesn't have a climatology frequency, but the 'statistical
    # climatology' as per CF (contiguous) could be caught in processing_id.
    # Decision to make about if we include here or not.
    # What we hold so far (2026-12-11) is the facet listing only, in
    # tests/test-data/search/esgf-ng-stac-cmip7-*-facets.json: temporal labels `tclm`
    # (ch4, co2, n2o, o3, o3ref, pfull, phalf) and `tclmdc` (rlut, rlutcs, rsdt, rsut,
    # rsutcs), the label being the first `-` token of `processing_id`. The variables
    # match CMIP6's climatology tables by name, but no `tclm` or `tclmdc` file has been
    # opened: not its filename, its `climatology` attribute, whether its bounds meet
    # end to end, nor its `cell_methods`. Read one of each before keying on the label.
    # Until then the filename and search record give such a dataset a range.
    "CMIP7": frozenset(),
}
"""
Which reporting intervals mean a dataset is a multi-year climatology, per project

A multi-year climatology, e.g. the average January over 1961 to 1990, holds values
describing a typical year, so the period it is labelled with is the period averaged
over and not a run of data, and no time range is read off it. These projects label one
in three ways at once: this reporting interval, a `-clim` suffix on the filename
([CLIMATOLOGY_SUFFIX][esmporium.enrich.CLIMATOLOGY_SUFFIX]) and `climatology` bounds
on the time variable. Seen on CMIP6 `monC` (E3SM-1-0 `phalf`) and `1hrCM`
(HadGEM3-GC31-LL `rsut`) files. The label is believed over the bounds: an E3SM-1-0
`monC` file carries bounds a month wide which meet end to end, and is still published
as a climatology.

Pass a mapping of your own to add a project, or override one of ours, e.g.
`{**CLIMATOLOGY_INTERVALS_BY_PROJECT, "MIP1": frozenset({"monC"})}`.
"""


class UnknownProjectClimatologyIntervalsError(NotImplementedError):
    """
    Raised when we cannot say which of a project's reporting intervals are climatologies
    """

    def __init__(self, project: str, intervals: Mapping[str, frozenset[str]]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        project
            The project we know nothing about

        intervals
            The per-project vocabularies which were available
        """
        self.project = project
        self.intervals = intervals
        known = ", ".join(sorted(intervals)) or "none"
        super().__init__(
            f"Do not know which of project {project!r}'s reporting intervals mean a "
            f"dataset is a multi-year climatology. Known projects: {known}. Answering "
            f"'none of them' would let a climatology's averaging period be read as a "
            f"run of data, so pass your own `intervals` mapping instead."
        )


def is_climatology_interval(
    project: str,
    reporting_interval: str,
    intervals: Mapping[str, frozenset[str]] = CLIMATOLOGY_INTERVALS_BY_PROJECT,
) -> bool:
    """
    Determine whether a reporting interval means a dataset is a multi-year climatology

    Parameters
    ----------
    project
        The project the dataset belongs to

    reporting_interval
        The dataset's reporting interval

    intervals
        Which intervals mean a climatology, per project

    Returns
    -------
    :
        `True` if the project uses this interval only for multi-year climatologies

    Raises
    ------
    UnknownProjectClimatologyIntervalsError
        We know nothing about that project, so we cannot say

    Examples
    --------
    >>> (
    ...     is_climatology_interval("CMIP6", "monC"),
    ...     is_climatology_interval("CMIP6", "mon"),
    ... )
    (True, False)
    """
    if project not in intervals:
        raise UnknownProjectClimatologyIntervalsError(project, intervals)

    return reporting_interval in intervals[project]


class UnknownReportingIntervalError(NotImplementedError):
    """
    Raised when we do not know how wide one step of a reporting interval is
    """

    def __init__(self, reporting_interval: str) -> None:
        """
        Initialise the error

        Parameters
        ----------
        reporting_interval
            The interval whose width we do not know
        """
        self.reporting_interval = reporting_interval
        known = ", ".join(sorted(DELTA_BY_REPORTING_INTERVAL))
        super().__init__(
            f"Do not know how long one {reporting_interval!r} step is, so the "
            f"half-open end of its range cannot be worked out. Known intervals: "
            f"{known}. `subhr` is absent on purpose: it says the data is finer than "
            f"hourly without saying how much finer."
        )


def delta_of_reporting_interval(
    reporting_interval: str,
    deltas: Mapping[str, TimeDelta] = DELTA_BY_REPORTING_INTERVAL,
) -> TimeDelta:
    """
    Get how wide one reporting step is

    Parameters
    ----------
    reporting_interval
        The reporting interval, e.g. `mon`, `3hr`

    deltas
        The widths to look it up in

    Returns
    -------
    :
        How long one step of that interval is

    Raises
    ------
    UnknownReportingIntervalError
        The interval is not one whose width we know

    Examples
    --------
    >>> str(delta_of_reporting_interval("3hr"))
    '3 hours'
    """
    try:
        return deltas[reporting_interval]
    except KeyError as error:
        raise UnknownReportingIntervalError(reporting_interval) from error
