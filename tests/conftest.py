"""
Re-useable fixtures etc. for tests

See https://docs.pytest.org/en/7.1.x/reference/fixtures.html#conftest-py-sharing-fixtures-across-multiple-files
"""

import datetime
import json
import pathlib
import types
import typing
from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd
import pytest

from esmporium.datasets import DATASET_FACET_COLUMNS
from esmporium.db import (
    ChangeRecord,
    Dataset,
    DatasetChangeInfo,
    RunHealth,
    SearchRunLeafInfo,
    SearchSummary,
    VersionRecord,
)
from esmporium.headers import HeldBytesSource

OPT_IN_MARKERS: dict[str, str] = {
    "network": "a third-party service over the network",
    "hits_esgf_search_api": "the live ESGF search APIs",
    "downloads_data": "the live ESGF data nodes, and really downloads files",
    "reads_file_headers": "the live ESGF data nodes, reading the first bytes of files",
    "end_to_end_live": (
        "the live ESGF search APIs and data nodes, from search through to solve"
    ),
}
"""
Markers whose tests only run when they are explicitly asked for

These tests depend on somebody else's server being up and unchanged,
so they are slow, they fail for reasons which have nothing to do with a change,
and a red run does not mean what a red run usually means.
Opting in keeps `pytest tests` about this repository,
and keeps the third-party checks somewhere they can be read as what they are.

`network` is the generic one, for network access which is not worth naming.
Anything we hit often enough to want to run, skip or debug on its own
gets its own marker instead, which is why the ESGF search API has one.

`downloads_data` and `reads_file_headers` both talk to the data nodes and are still
kept apart, because what they cost and how they fail differ enough to want to run one
without the other: a download writes whole files to disk, where a header read fetches
about 64 KiB and writes nothing. When a data node is flaky, which of the two is red
says which part of the problem it is.

`end_to_end_live` is for a test which runs the whole pipeline -- search, find
parents, enrich, solve -- and so talks to the search APIs and the data nodes both. It
is its own marker rather than the two above together, for the reason the next
paragraph gives, and because when it is red the question is which step of the
pipeline broke, which the step-by-step markers' own tests answer.

Give a test exactly one of these, the most specific one which applies.
Two would mean it only runs when both flags are given,
which is not what carrying two labels looks like it should mean.

Each entry is a marker name and what its tests talk to.
Adding another means adding a line here
and a line under `markers` in `pyproject.toml`.
"""


def opt_in_flag(marker: str) -> str:
    """
    Get the command line flag which turns a marker's tests on

    Parameters
    ----------
    marker
        The marker to get the flag for

    Returns
    -------
    :
        The flag, e.g. `--run-hits-esgf-search-api`
    """
    return f"--run-{marker.replace('_', '-')}"


def pytest_addoption(parser):
    """Add a flag for each opt-in marker"""
    for marker, talks_to in OPT_IN_MARKERS.items():
        parser.addoption(
            opt_in_flag(marker),
            action="store_true",
            default=False,
            help=f"Also run the tests which talk to {talks_to}",
        )


def pytest_collection_modifyitems(config, items):
    """Skip the tests of any opt-in marker which was not asked for"""
    for marker, talks_to in OPT_IN_MARKERS.items():
        flag = opt_in_flag(marker)
        if config.getoption(flag):
            continue

        skip = pytest.mark.skip(reason=f"Needs {flag}: this test talks to {talks_to}")
        for item in items:
            if marker in item.keywords:
                item.add_marker(skip)


def get_facet_value(column):
    """
    Get a placeholder value for a facet, of the right type for its column

    The type comes from the model's own declaration of the field,
    so this doesn't have to be kept in step with the model by hand.
    We read it off `model_fields` rather than off the table,
    because the columns SQLModel builds for strings are `AutoString`,
    a `TypeDecorator` that doesn't implement `python_type`,
    so the table can't tell us what a string column holds.

    What can't be derived is what a *value* of a given type should be,
    hence the hard-coded values below.
    Adding a facet of a type we already handle needs no change here.

    Parameters
    ----------
    column
        Name of the facet column to build a value for

    Returns
    -------
    :
        A value that the column will accept.

    Raises
    ------
    NotImplementedError
        We don't know how to make a value of this column's type yet.
    """
    facet_type = Dataset.model_fields[column].annotation

    # Unwrap an optional annotation (e.g. `grid_label` is `str | None`) down to its
    # underlying type, so a nullable facet is treated like its non-null counterpart.
    if isinstance(facet_type, types.UnionType) or (
        typing.get_origin(facet_type) is typing.Union
    ):
        non_none = [arg for arg in typing.get_args(facet_type) if arg is not type(None)]
        if len(non_none) == 1:
            facet_type = non_none[0]

    if facet_type is str:
        return f"{column}-value"

    if facet_type is bool:
        return False

    msg = (
        f"No placeholder value defined for {column!r}, "
        f"which is a {facet_type.__name__}. "
        "Add a branch for this type."
    )
    raise NotImplementedError(msg)


@pytest.fixture
def get_dataset_kwargs():
    """
    Get a factory for the keyword arguments of a dataset with every facet filled in

    The facet values are built from their column names and types,
    so adding a facet to the model doesn't mean editing every test that stores one.
    Tests that care about a particular value pass it by name.
    """

    def factory(label, **facets):
        # `id` is a surrogate the database assigns, so it is not set here. The
        # `label` seeds `id_project_specific`, which (with `variable`) is the row's
        # natural identity, so distinct labels give distinct datasets.
        return {
            "id_project_specific": f"{label}_ps",
            **{column: get_facet_value(column) for column in DATASET_FACET_COLUMNS},
            **facets,
        }

    return factory


@pytest.fixture
def reads_everything():
    """
    Get a wrapper which makes a catalogue ignore `needs_facets`

    What "the same answer with every stored document read" is measured against, and
    the stand-in for a catalogue which chooses not to implement the optimisation at
    all -- which is allowed: `needs_facets` says what will be read, not what must be
    skipped.

    It takes `needs_facets` so that it still fits
    [Catalogue][esmporium.requirements.Catalogue], and throws it away.

    Lives here rather than beside either set of tests because both the solver tests
    and the database ones need it, and two copies would be free to drift.
    """

    class ReadsEverything:
        """A catalogue which forwards every lookup as though nothing had been named"""

        def __init__(self, catalogue):
            self.catalogue = catalogue

        def find(
            self,
            query,
            *,
            needs_facets=None,
            needs_time_info=False,
            **versions,
        ):
            """Find every dataset which matches a query, reading every document"""
            return self.catalogue.find(
                query, needs_time_info=needs_time_info, **versions
            )

        def resolve(self, ref):
            """Resolve a ref, as the catalogue wrapped does"""
            return self.catalogue.resolve(ref)

    return ReadsEverything


REALISTIC_FACETS: dict[str, str] = {
    "project": "CMIP7",
    "institution": "CSIRO",
    "model": "ACCESS-ESM1-6",
    "experiment": "historical",
    "variant_label": "r1i1p1f1",
    "variable": "tas",
    "reporting_interval": "mon",
    "grid_label": "gn",
    "processing_id": "Amon",
}
"""
A plausible set of dataset facets, for the scenes whose facets get rendered

Spelled out rather than derived from the column names, so that a rendered table reads
like a real one. Every key of
[DATASET_FACET_COLUMNS][esmporium.datasets.DATASET_FACET_COLUMNS] is present, which
`test_the_scenes_fill_in_every_facet_column` pins.
"""


@dataclass(frozen=True)
class SummaryScenes:
    """The vocabulary the `summary_scenes` fixture hands a test"""

    version: typing.Callable[..., VersionRecord]
    """Build one dataset version, as a summary carries it"""

    change: typing.Callable[..., ChangeRecord]
    """Build one change, as a summary carries it"""

    leaf: typing.Callable[..., SearchRunLeafInfo]
    """Build one sub-search's outcome, as a run's health carries it"""

    run: typing.Callable[..., RunHealth]
    """Build one run's health"""

    summary: typing.Callable[..., SearchSummary]
    """Build a whole summary, with the parts a test doesn't care about filled in"""

    recorded: typing.Callable[..., DatasetChangeInfo]
    """Build one *stored* change, i.e. what `collapse_changes` is given"""


@pytest.fixture
def summary_scenes():
    """
    Get builders for the pieces of a search summary

    Lives here rather than beside the tests which use them so that a scene is built
    the same way wherever it is built, and so that adding a field to a summary type
    is one edit rather than one per test module.

    Every builder fills in the parts a test is not making a point about, so that a
    test reads as the one thing it is checking.
    """

    def version(  # noqa: PLR0913 - one argument per thing a scene varies
        model="ACCESS-ESM1-6",
        experiment="historical",
        variant_label="r1i1p1f1",
        dataset_version_id=101,
        *,
        version_string="20261018",
        retracted=False,
        is_latest=True,
        data_nodes=("esgf.nci.org.au",),
        seen_in_run_id=7,
        **facets,
    ):
        """
        Build one dataset version, as a summary carries it

        Real CMIP values rather than `get_facet_value` placeholders, because these
        facets are rendered: a checked-in regression file full of
        `reporting_interval-value` is one nobody can review by eye, which is the
        whole point of having it. Pass any facet by name to vary it.
        """
        return VersionRecord(
            dataset_version_id=dataset_version_id,
            dataset_id=dataset_version_id * 10,
            id_project_specific=f"CMIP7.{model}.{experiment}.{variant_label}",
            facets={
                **REALISTIC_FACETS,
                "model": model,
                "experiment": experiment,
                "variant_label": variant_label,
                **facets,
            },
            version=version_string,
            is_latest=is_latest,
            retracted=retracted,
            data_nodes=data_nodes,
            seen_in_run_id=seen_in_run_id,
        )

    def change(change_type, of=None, *, detail=None, first_run_id=7, last_run_id=7):
        """Build one change, as a summary carries it."""
        return ChangeRecord(
            change_type=change_type,
            version=of if of is not None else version(),
            detail=detail,
            first_run_id=first_run_id,
            last_run_id=last_run_id,
        )

    def leaf(
        role="historical.tas",
        *,
        answered=True,
        n_matches=209,
        n_documents=209,
        failure=None,
    ):
        """Build one sub-search's outcome, as a run's health carries it."""
        return SearchRunLeafInfo(
            roles=(role,),
            project="CMIP7",
            answered=answered,
            host="search.east.esgf.io" if answered else None,
            n_matches=n_matches,
            n_documents=n_documents,
            failure=failure,
        )

    def run(run_id=7, *, complete=True, leaves=None):
        """Build one run's health."""
        return RunHealth(
            run_id=run_id,
            started_at=datetime.datetime(
                2026, 10, 20, 6, 2, tzinfo=datetime.timezone.utc
            ),
            finished_at=datetime.datetime(
                2026, 10, 20, 6, 4, tzinfo=datetime.timezone.utc
            ),
            complete=complete,
            leaves=(leaf(),) if leaves is None else leaves,
        )

    def summary(  # noqa: PLR0913 - one argument per field a scene fills in
        *,
        health=None,
        changes=(),
        net_unchanged=0,
        current=(),
        window_runs=(7,),
        baseline_run_id=6,
    ):
        """Build a whole summary, with the boring parts filled in."""
        return SearchSummary(
            requirement_name="pattern-effect",
            stored_requirement_id=1,
            run=health if health is not None else run(),
            baseline_run_id=baseline_run_id,
            window_runs=window_runs,
            changes=changes,
            net_unchanged=net_unchanged,
            current=current,
        )

    def recorded(
        change_type, dataset_version_id=417, *, detail=None, baseline_run_id=2
    ):
        """Build one stored change, i.e. what `collapse_changes` is given."""
        return DatasetChangeInfo(
            dataset_version_id=dataset_version_id,
            change_type=change_type,
            baseline_run_id=baseline_run_id,
            detail=detail,
        )

    return SummaryScenes(
        version=version,
        change=change,
        leaf=leaf,
        run=run,
        summary=summary,
        recorded=recorded,
    )


@pytest.fixture(scope="session", autouse=True)
def pandas_terminal_width():
    # Set pandas terminal width so that doctests don't depend on terminal width.

    # We set the display width to 120 because examples should be short,
    # anything more than this is too wide to read in the source.
    pd.set_option("display.width", 120)

    # Display as many columns as you want (i.e. let the display width do the
    # truncation)
    pd.set_option("display.max_columns", 1000)


HEADER_TEST_DATA = pathlib.Path(__file__).parent / "test-data" / "headers"
"""Where the recorded file prefixes live"""

CMIP5_FILE_SIZE = 368702896
"""
How long the whole CMIP5 file is, as its data node served it

Taken from the `Content-Range` of the response that fetched the prefix and recorded in
the `.txt` beside it. Not derivable from the fixture: the HDF5 reader needs the *whole*
file's length, not the prefix's, so these have to be carried alongside.
"""

CMIP6_FILE_SIZE = 218823170
"""How long the whole CMIP6 file is, as its data node served it"""


@pytest.fixture
def needs_h5netcdf() -> None:
    """
    Skip a test which cannot run without the optional `headers` extra

    Reading a netCDF-4/HDF5 file needs `h5netcdf`, which is the `headers` extra rather
    than a dependency, because a classic-netCDF archive needs nothing installed. CI
    runs the suite without extras to keep that true, so a test which really reads
    netCDF-4 bytes has to stand aside there rather than fail.

    Not put on [cmip6_netcdf4_prefix][(m).cmip6_netcdf4_prefix] itself, because
    recognising those bytes as netCDF-4 needs no `h5netcdf` at all -- only reading
    them does.
    """
    pytest.importorskip("h5netcdf", reason="needs the optional `headers` extra")


@pytest.fixture
def needs_cftime() -> None:
    """
    Skip a test which cannot run without the optional `calendars` extra

    Placing a dated instant on a month or a year needs `cftime`, which is the
    `calendars` extra rather than a dependency. CI runs the suite without extras, so a
    test which moves between a dated axis and a natural one has to stand aside there
    rather than fail.
    """
    pytest.importorskip("cftime", reason="needs the optional `calendars` extra")


def recorded_pieces(name: str) -> tuple[dict[int, bytes], int]:
    """
    Load a recording of the bytes a header and time-bounds read touched

    Made by `scripts/record_header_ranges.py`.

    Parameters
    ----------
    name
        The recording's file stem in `tests/test-data/headers/`

    Returns
    -------
    :
        Each piece keyed by the offset it starts at, and the whole file's size
    """
    manifest = json.loads((HEADER_TEST_DATA / f"{name}.json").read_text())
    blob = (HEADER_TEST_DATA / f"{name}.bin").read_bytes()

    pieces: dict[int, bytes] = {}
    at = 0
    for piece in manifest["pieces"]:
        pieces[piece["offset"]] = blob[at : at + piece["length"]]
        at += piece["length"]

    return pieces, manifest["file_size"]


@pytest.fixture
def recorded_source() -> Callable[[str], HeldBytesSource]:
    """
    Get a factory for a byte source replaying one recording

    Returns
    -------
    :
        A factory taking a recording's name and returning a source which holds
        exactly the bytes that recording kept, and raises for any other
    """

    def factory(name: str) -> HeldBytesSource:
        pieces, size = recorded_pieces(name)

        return HeldBytesSource(pieces, size=size)

    return factory


@pytest.fixture
def cmip5_netcdf3_header() -> bytes:
    """
    Get the whole header of a real CMIP5 file, which is classic netCDF

    Returns
    -------
    :
        The first 7,952 bytes of
        `tas_Amon_bcc-csm1-1-m_abrupt4xCO2_r1i1p1_024001-038912.nc`: its global
        attributes and every variable's attributes, which is everything a read
        that does not ask for time values needs
    """
    pieces, _ = recorded_pieces("cmip5-netcdf3-time-bounds")

    return pieces[0]


@pytest.fixture
def cmip5_netcdf3_prefix() -> bytes:
    """
    Get the first bytes of a real CMIP5 file, which is classic netCDF

    Returns
    -------
    :
        6,364 bytes of `tas_Amon_bcc-csm1-1-m_abrupt4xCO2_r1i1p1_024001-038912.nc`

        Trimmed to just past where its global attributes end (6,300 bytes), out of a
        file of 368 MB -- which is the point of reading a header rather than a file.
        Its parent facts are `piControl` / `r1i1p1` / `branch_time = 240.0`, and its
        own `model_id` is `bcc-csm1-1-m` -- which is *not* how CMIP5's search index
        spells that model, and several tests turn on the difference.
    """
    return (HEADER_TEST_DATA / "cmip5-netcdf3-prefix.bin").read_bytes()


@pytest.fixture
def cmip6_netcdf4_prefix() -> bytes:
    """
    Get the first bytes of a real CMIP6 file, which is netCDF-4/HDF5

    Returns
    -------
    :
        42,487 bytes of `tas_Amon_TaiESM1_abrupt-4xCO2_r1i1p1f1_gn_000101-015012.nc`

        Trimmed to just past the 42,231 bytes HDF5 needs to reach the attribute
        *values*. Their names are readable within 1.9 kB, which is a trap worth
        knowing about: a prefix that lists every attribute can still be too short to
        read any of them.
    """
    return (HEADER_TEST_DATA / "cmip6-netcdf4-prefix.bin").read_bytes()
