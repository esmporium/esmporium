"""
Tests of telling which attribute of a time variable names its bounds
"""

from __future__ import annotations

import pytest

from esmporium.headers import BoundsAttribute, bounds_named_by


@pytest.mark.parametrize(
    ("attributes", "expected"),
    [
        pytest.param(
            {"bounds": "time_bnds"},
            (BoundsAttribute.BOUNDS, "time_bnds"),
            id="bounds",
        ),
        pytest.param(
            {"climatology": "climatology_bnds"},
            (BoundsAttribute.CLIMATOLOGY, "climatology_bnds"),
            id="climatology",
        ),
        pytest.param(
            {"bounds": "time_bnds", "climatology": "climatology_bnds"},
            (BoundsAttribute.CLIMATOLOGY, "climatology_bnds"),
            id="both, which CF does not allow, are read by their climatology bounds",
        ),
    ],
)
def test_which_attribute_names_the_bounds(attributes, expected):
    assert bounds_named_by({"units": "days since 1850-01-01", **attributes}) == expected


def test_a_time_variable_with_no_bounds_names_none():
    """
    Usual for data reported at instants rather than over intervals
    """
    assert bounds_named_by({"units": "days since 1850-01-01", "axis": "T"}) is None
