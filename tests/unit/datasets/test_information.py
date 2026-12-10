"""
Tests of where a piece of information came from, and how far it is trusted
"""

from __future__ import annotations

import pytest

from esmporium.datasets import (
    InformationSource,
    SourcedTimeRange,
    TimeAxis,
    TimeRange,
    TimeStep,
    TimeUnits,
)
from esmporium.datasets.information import (
    TIME_RANGE_TRUST_ORDER,
    NotATimeRangeSourceError,
    time_range_trust_rank,
)


def test_a_fix_beats_the_data_which_beats_what_was_published():
    """
    And the filename beats the search record, because it can see a gap between files
    """
    assert TIME_RANGE_TRUST_ORDER == (
        InformationSource.FIX,
        InformationSource.VARIABLE_VALUES,
        InformationSource.FILENAME,
        InformationSource.SEARCH_RECORD,
    )
    assert [time_range_trust_rank(each) for each in TIME_RANGE_TRUST_ORDER] == [
        0,
        1,
        2,
        3,
    ]


@pytest.mark.parametrize(
    "source",
    [InformationSource.GLOBAL_ATTRIBUTES, InformationSource.VARIABLE_ATTRIBUTES],
)
def test_a_source_which_says_nothing_about_a_range_has_no_rank(source):
    """
    The message lists the sources which do, so whoever reads it can pick one
    """
    with pytest.raises(NotATimeRangeSourceError) as caught:
        time_range_trust_rank(source)

    assert caught.value.source is source
    for ranked in TIME_RANGE_TRUST_ORDER:
        assert ranked.value in str(caught.value)


def test_a_range_rests_on_no_assumption_unless_it_says_so():
    monthly = TimeAxis(TimeUnits(TimeStep.MONTHS))

    sourced = SourcedTimeRange(
        TimeRange.from_values(22189, 24169, monthly), InformationSource.FIX
    )

    assert sourced.assumption is None
