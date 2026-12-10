"""
The recorded file headers, and what each one's sources should be parsed into

Shared by the tests of every parser that reads a header or a filename, so that each
recording is described once. The recordings are in `tests/test-data/headers/`, made
by `scripts/record_header_ranges.py`, and hold a header and the first and last time
bounds of a real file.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import pytest
from tests.conftest import HEADER_TEST_DATA, recorded_pieces

from esmporium.datasets.time import total_months
from esmporium.headers import FileHeader, HeldBytesSource, read_file_header


@dataclass(frozen=True)
class RecordedHeader:
    """
    One recording, and what it should be parsed into
    """

    name: str
    """The recording's file stem"""

    project: str
    """The project of the dataset the file belongs to"""

    reporting_interval: str
    """The dataset's reporting interval"""

    model: str
    """The model as the search index spells it, which is what CMIP5 infers onto its
    parent"""

    is_netcdf4: bool
    """Whether reading it needs the optional `headers` extra"""

    calendar: str
    """The time variable's calendar"""

    units: str
    """The time variable's units, as the file writes them"""

    natural: tuple[int, int]
    """The natural range its time bounds give, in months"""

    filename_natural: tuple[int, int] | None
    """The natural range its filename gives, in months, or `None` for none"""

    branch_time_in_child: float | None
    """The `branch_time_in_child` its global attributes give"""

    first_lower_bound: float
    """Its first lower time bound, where its data starts"""

    @property
    def filename(self) -> str:
        """The recorded file's name"""
        manifest = json.loads((HEADER_TEST_DATA / f"{self.name}.json").read_text())

        return str(manifest["file"])

    def read(self) -> FileHeader:
        """
        Read the recording, header and first and last time bounds

        Returns
        -------
        :
            What the readers read out of it
        """
        if self.is_netcdf4:
            pytest.importorskip("h5netcdf", reason="needs the optional `headers` extra")

        pieces, size = recorded_pieces(self.name)

        return read_file_header(HeldBytesSource(pieces, size=size), time_bounds=True)


RECORDED_HEADERS = (
    RecordedHeader(
        name="cmip5-netcdf3-time-bounds",
        project="CMIP5",
        reporting_interval="mon",
        model="BCC-CSM1.1(m)",
        is_netcdf4=False,
        calendar="noleap",
        units="days since 0240-01-01",
        natural=(total_months(240, 1), total_months(390, 1)),
        filename_natural=(total_months(240, 1), total_months(390, 1)),
        # CMIP5 publishes no branch time in the child.
        branch_time_in_child=None,
        first_lower_bound=0.0,
    ),
    RecordedHeader(
        name="cmip6-netcdf4-time-bounds",
        project="CMIP6",
        reporting_interval="mon",
        model="TaiESM1",
        is_netcdf4=True,
        calendar="noleap",
        units="days since 0001-01-01 00:00:00",
        natural=(total_months(1, 1), total_months(151, 1)),
        filename_natural=(total_months(1, 1), total_months(151, 1)),
        branch_time_in_child=0.0,
        first_lower_bound=0.0,
    ),
    RecordedHeader(
        name="cmip7-netcdf4-time-bounds",
        project="CMIP7",
        reporting_interval="day",
        model="CanESM5-1",
        is_netcdf4=True,
        calendar="365_day",
        units="days since 1850-01-01",
        natural=(total_months(1850, 1), total_months(1861, 1)),
        # Stamped to the day, so its filename gives no range.
        filename_natural=None,
        branch_time_in_child=0.0,
        first_lower_bound=0.0,
    ),
    RecordedHeader(
        name="cmip7-netcdf4-climatology",
        project="CMIP7",
        reporting_interval="mon",
        model="UKESM1-3-LL",
        is_netcdf4=True,
        calendar="360_day",
        units="days since 1850-01-01",
        natural=(total_months(2022, 1), total_months(2050, 1)),
        filename_natural=(total_months(2022, 1), total_months(2050, 1)),
        branch_time_in_child=61920.0,
        first_lower_bound=61920.0,
    ),
)
"""Every recorded header with time bounds"""

RECORDED_HEADER_PARAMS = tuple(
    pytest.param(recording, id=recording.name) for recording in RECORDED_HEADERS
)
"""The recordings, ready for `pytest.mark.parametrize`"""
