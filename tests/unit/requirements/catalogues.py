"""
Catalogues the requirements tests need beyond what esmporium ships
"""

from __future__ import annotations

from collections.abc import Mapping

from esmporium.datasets import (
    BranchPoint,
    InformationSource,
    TimeAxis,
    TimePoint,
    TimeRange,
    TimeRangeRecord,
    TimeRangeStatus,
    TimeStep,
    TimeUnits,
)
from esmporium.requirements import (
    CatalogueEntry,
    InMemoryCatalogue,
    OwnBranch,
    ParentDeclaration,
    RecordedAuxLink,
)

MONTHLY_AXIS = TimeAxis(TimeUnits(TimeStep.MONTHS))
"""
The axis these catalogues record on, unless a test says otherwise

Monthly because the analyses in `use_cases.py` ask for `reporting_interval="mon"`, so
a monthly axis is what their data would really be recorded on -- and because it is the
case which exercises the one conversion that matters: a requirement stated in years,
judged against an axis counted in months.
"""

YEARLY_AXIS = TimeAxis(TimeUnits(TimeStep.YEARS))
"""
A yearly axis, for the tests whose arithmetic is easier to read a year at a time
"""


def recorded_range(
    start: int,
    end_exclusive: int,
    axis: TimeAxis = MONTHLY_AXIS,
    *,
    contiguous: bool = True,
    source: InformationSource = InformationSource.VARIABLE_VALUES,
) -> TimeRangeRecord:
    """
    Get a recorded range, for a test which does not care how it was recorded

    Parameters
    ----------
    start
        First step in the data

    end_exclusive
        First step after it

    axis
        The axis the two are positions on

    contiguous
        Whether the version's files fill the span

    source
        Where it came from

        The time bounds by default, because a range from them carries no note about
        how to check it, so a test about something else reads no note it did not ask
        for.

    Returns
    -------
    :
        The range, with a file count which is only there because a real one has one
    """
    return TimeRangeRecord(
        source=source,
        status=TimeRangeStatus.RECORDED,
        range=TimeRange.from_values(start, end_exclusive, axis),
        is_contiguous=contiguous,
        n_files=1,
    )


def branched_at(
    position: int,
    axis: TimeAxis = MONTHLY_AXIS,
    *,
    in_child: int | None = 0,
    child_axis: TimeAxis | None = None,
) -> BranchPoint:
    """
    Get a branch point, on the parent's axis and the child's

    Parameters
    ----------
    position
        Where the child branched, as a position on the parent's axis

    axis
        The parent's axis

    in_child
        Where the child branched, as a position on its own axis

        `0` by default, because the child's data in most tests starts at 0, and
        `None` for a branch point which does not say, as a CMIP5 one does not.

    child_axis
        The child's axis, or `None` for the same as `axis`

    Returns
    -------
    :
        The branch point
    """
    if in_child is None:
        return BranchPoint(in_parent=TimePoint(position, axis))

    return BranchPoint(
        in_parent=TimePoint(position, axis),
        in_child=TimePoint(in_child, axis if child_axis is None else child_axis),
    )


def catalogue_with_time_info(  # noqa: PLR0913 - one argument per thing recorded
    entries: tuple[CatalogueEntry, ...],
    parents: Mapping[int, int | None] | None = None,
    time_ranges: Mapping[int, TimeRangeRecord] | None = None,
    branch_points: Mapping[int, BranchPoint] | None = None,
    own_branches: Mapping[int, OwnBranch] | None = None,
    aux_links: Mapping[tuple[int, str], RecordedAuxLink] | None = None,
) -> InMemoryCatalogue:
    """
    Get an in-memory catalogue which knows one range and one branch point per entry

    A dataset absent from either mapping has nothing recorded, which is what "nobody
    has enriched this yet" is: leaving one out is how a test says so, and is different
    from a dataset whose range says it is not covered.

    Parameters
    ----------
    entries
        The dataset versions

    parents
        Entry ID -> the ID it branched from, as
        [InMemoryCatalogue.parents][esmporium.requirements.InMemoryCatalogue.parents]

    time_ranges
        Entry ID -> what its data spans

    branch_points
        Entry ID -> where it branched from its parent

    own_branches
        Entry ID -> what it says about where it branched, from its own header

    aux_links
        (Entry ID, aux variable) -> the aux link recorded for it

    Returns
    -------
    :
        The catalogue
    """
    return InMemoryCatalogue(
        entries=entries,
        parents=parents or {},
        time_ranges={
            entry_id: (each,) for entry_id, each in (time_ranges or {}).items()
        },
        branch_points={
            entry_id: (each,) for entry_id, each in (branch_points or {}).items()
        },
        own_branches=dict(own_branches or {}),
        aux_links=dict(aux_links or {}),
    )


def starts_at_its_branch(axis: TimeAxis = MONTHLY_AXIS) -> OwnBranch:
    """
    Get a run's own word that it branched at 0 on its own axis

    Where every child in these catalogues starts, so a check from the branch point
    passes unless a test says otherwise.
    """
    return OwnBranch(
        ParentDeclaration.PARENT,
        header_read=True,
        branch_time_in_child=0,
        axis=axis,
    )
