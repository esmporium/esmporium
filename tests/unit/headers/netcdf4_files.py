"""
Building small netCDF-4 files in memory, for testing the netCDF-4 reader

The netCDF-4 counterpart of `classic_netcdf.py`. It writes with `h5netcdf`, so a test
using it needs the `needs_h5netcdf` fixture.
"""

from __future__ import annotations

import io

from esmporium.headers import HeldBytesSource


def monthly_time_file(
    n_steps: int,
    *,
    steps_per_chunk: int,
    time_attributes: dict[str, str],
) -> HeldBytesSource:
    """
    Build a netCDF-4 file holding a monthly time coordinate and two bounds variables

    Parameters
    ----------
    n_steps
        How many months

    steps_per_chunk
        How many steps each chunk of the time and bounds variables holds

        `n_steps` or more stores each in one piece; fewer splits it along time, as
        CMOR does with one step per chunk.

    time_attributes
        The time variable's attributes, which say which bounds variable it follows

    Returns
    -------
    :
        The whole file

        Its time values are mid-month on a 360-day calendar counting days from
        1850-01-01. `time_bnds` and `climatology_bnds` both hold each month's start
        and end, except that `climatology_bnds`' lower bounds are 1000 days earlier,
        so a test can tell which of the two was read.
    """
    import h5netcdf  # noqa: PLC0415 - the optional `headers` extra
    import numpy as np  # noqa: PLC0415 - comes with it

    starts = np.arange(n_steps) * 30.0
    held = io.BytesIO()
    with h5netcdf.File(held, "w") as handle:
        handle.dimensions = {"time": n_steps, "bnds": 2}

        time = handle.create_variable(
            "time", ("time",), "f8", chunks=(steps_per_chunk,)
        )
        time[:] = starts + 15
        for name, value in time_attributes.items():
            time.attrs[name] = value

        for name, earlier_by in (("time_bnds", 0.0), ("climatology_bnds", 1000.0)):
            bounds = handle.create_variable(
                name, ("time", "bnds"), "f8", chunks=(steps_per_chunk, 2)
            )
            bounds[:] = np.stack([starts - earlier_by, starts + 30], axis=1)

    raw = held.getvalue()

    return HeldBytesSource(raw, size=len(raw))
