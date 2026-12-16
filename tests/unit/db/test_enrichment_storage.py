"""
The tables enrichment records what it finds in

What is tested here is the shape: which rows count as the same
row, which columns may be empty, and that a value type survives being written and read
back.
"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from esmporium.datasets import (
    AccessService,
    Assumption,
    ContainerFormat,
    HeaderLayout,
    InformationSource,
    SourcedTimeRange,
)
from esmporium.datasets.time import (
    BranchPoint,
    NotAWholeStepError,
    TimeAxis,
    TimePoint,
    TimeRange,
    TimeStep,
    TimeUnits,
    VersionTimeRange,
    total_months,
)
from esmporium.db import (
    DataNode,
    DatasetVersionBranchPoint,
    DatasetVersionParentInfo,
    DatasetVersionTimeAxis,
    DatasetVersionTimeRange,
    File,
    FileMetadataDoc,
    FileTimeRange,
    ParentResolution,
    TimeRangeStatus,
    flushed_id,
)
from esmporium.downloads import Route
from esmporium.headers import FileHeader

MONTHLY = TimeAxis(TimeUnits(TimeStep.MONTHS))
YEARLY = TimeAxis(TimeUnits(TimeStep.YEARS))
NOLEAP = TimeAxis(TimeUnits(TimeStep.DAYS, "1850-01-01"), "noleap")

HISTORICAL_MONTHS = TimeRange.from_values(
    total_months(1850, 1), total_months(2015, 1), MONTHLY
)
"""January 1850 up to, not including, January 2015"""

HISTORICAL_DAYS = TimeRange.from_values(0.0, 60225.0, NOLEAP)
"""The same run, read off its time bounds"""


def _a_file(session: Session, version_id: int, filename: str = "tas.nc") -> int:
    each = File(dataset_version_id=version_id, filename=filename)
    session.add(each)
    session.flush()

    return flushed_id(each)


def _a_parent_info(session: Session, version_id: int) -> int:
    info = DatasetVersionParentInfo(
        dataset_version_id=version_id,
        source=InformationSource.GLOBAL_ATTRIBUTES,
        resolution=ParentResolution.UNRESOLVED,
        parent_experiment="piControl",
        parent_time_units="days since 1850-01-01",
        branch_time_in_parent=36500.0,
        branch_time_in_child=0.0,
    )
    session.add(info)
    session.flush()

    return flushed_id(info)


def _a_header(route: Route | None) -> FileHeader:
    return FileHeader(
        layout=HeaderLayout.NETCDF4_HDF5,
        global_attributes={"parent_experiment_id": "piControl", "branch_time": 0.0},
        variable_attributes={
            "time": {"units": "days since 1850-01-01", "calendar": "noleap"},
            "tas": {},
        },
        time_bounds=None,
        file_size=3_000_000_000,
        bytes_read=65536,
        n_requests=1,
        route=route,
    )


ROUTE = Route(
    url="https://esgf.example.org/thredds/fileServer/tas.nc",
    data_node="esgf.example.org",
    service=AccessService.HTTPS,
    container_format=ContainerFormat.NETCDF,
    data_access_id=None,
)


# ---------------------------------------------------------------------------------
# Which rows count as the same row
# ---------------------------------------------------------------------------------


def test_file_metadata_doc_is_unique_per_file(engine, a_dataset_version):
    """A file has one record of what reading it found: a re-read replaces it"""
    with Session(engine) as session:
        file_id = _a_file(session, a_dataset_version(session))
        for _ in range(2):
            session.add(
                FileMetadataDoc.from_file_header(
                    _a_header(None), file_id=file_id, local_path="/data/tas.nc"
                )
            )

        with pytest.raises(IntegrityError):
            session.commit()


def test_file_time_range_is_unique_per_file_and_source(engine, a_dataset_version):
    """
    A filename row and a time-values row for one file are both kept, two filename
    rows are not
    """
    filename = SourcedTimeRange(
        HISTORICAL_MONTHS,
        InformationSource.FILENAME,
        Assumption.LAST_STEP_IS_ONE_REPORTING_INTERVAL,
    )
    values = SourcedTimeRange(HISTORICAL_DAYS, InformationSource.VARIABLE_VALUES)
    with Session(engine) as session:
        file_id = _a_file(session, a_dataset_version(session))
        session.add(
            FileTimeRange.from_sourced(
                filename, file_id=file_id, start_raw="185001", end_raw="201412"
            )
        )
        session.add(
            FileTimeRange.from_sourced(
                values, file_id=file_id, start_raw="0.0", end_raw="60225.0"
            )
        )
        session.commit()

        session.add(
            FileTimeRange.from_sourced(
                filename, file_id=file_id, start_raw="185001", end_raw="201412"
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_time_axis_is_unique_per_version_and_source(engine, a_dataset_version):
    """One axis per source; a fix sits beside the file's attributes, not over them"""
    with Session(engine) as session:
        version_id = a_dataset_version(session)
        for source in (InformationSource.VARIABLE_ATTRIBUTES, InformationSource.FIX):
            session.add(
                DatasetVersionTimeAxis.from_time_axis(
                    NOLEAP, dataset_version_id=version_id, source=source
                )
            )
        session.commit()

        session.add(
            DatasetVersionTimeAxis.from_time_axis(
                NOLEAP,
                dataset_version_id=version_id,
                source=InformationSource.VARIABLE_ATTRIBUTES,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_one_source_can_give_a_natural_and_a_dated_version_range(
    engine, a_dataset_version
):
    """Time values give a dated range exactly and a natural one derived from it"""
    with Session(engine) as session:
        version_id = a_dataset_version(session)
        for time_range in (HISTORICAL_MONTHS, HISTORICAL_DAYS):
            session.add(
                DatasetVersionTimeRange.from_sourced(
                    SourcedTimeRange(time_range, InformationSource.VARIABLE_VALUES),
                    dataset_version_id=version_id,
                )
            )
        session.commit()

        rows = session.exec(select(DatasetVersionTimeRange)).all()

    assert sorted(row.units for row in rows) == ["days since 1850-01-01", "months"]


def test_a_second_version_range_on_the_same_units_is_refused(engine, a_dataset_version):
    """One source, one version, one set of units: one row"""
    sourced = SourcedTimeRange(HISTORICAL_MONTHS, InformationSource.FILENAME)
    with Session(engine) as session:
        version_id = a_dataset_version(session)
        session.add(
            DatasetVersionTimeRange.from_sourced(sourced, dataset_version_id=version_id)
        )
        session.commit()

        session.add(
            DatasetVersionTimeRange.from_sourced(sourced, dataset_version_id=version_id)
        )
        with pytest.raises(IntegrityError):
            session.commit()


def test_a_second_row_with_no_range_is_refused(engine, a_dataset_version):
    """
    Two "no time axis" rows for one version and source collide

    Such a row has no units, and SQLite treats NULLs as distinct in a plain UNIQUE, so
    without the `coalesce` in the identity index the second row would be let in -- and
    an `fx` version fetched again every run.
    """
    with Session(engine) as session:
        version_id = a_dataset_version(session)
        for _ in range(2):
            session.add(
                DatasetVersionTimeRange(
                    dataset_version_id=version_id,
                    source=InformationSource.FILENAME,
                    status=TimeRangeStatus.NO_TIME_AXIS,
                )
            )

        with pytest.raises(IntegrityError):
            session.commit()


def test_branch_point_is_unique_per_parent_info(engine, a_dataset_version):
    """One published branch point, one derived one"""
    branch_point = BranchPoint(in_parent=TimePoint(total_months(1950, 1), MONTHLY))
    with Session(engine) as session:
        version_id = a_dataset_version(session)
        parent_info_id = _a_parent_info(session, version_id)
        for _ in range(2):
            session.add(
                DatasetVersionBranchPoint.from_branch_point(
                    branch_point,
                    parent_info_id=parent_info_id,
                    child_dataset_version_id=version_id,
                )
            )

        with pytest.raises(IntegrityError):
            session.commit()


# ---------------------------------------------------------------------------------
# Which columns may be empty
# ---------------------------------------------------------------------------------


def test_a_daily_filename_row_holds_only_its_raw_stamps(engine, a_dataset_version):
    """
    A daily filename's dates are a length only once the calendar is known, so the row
    keeps the stamps and no range
    """
    with Session(engine) as session:
        file_id = _a_file(session, a_dataset_version(session, reporting_interval="day"))
        session.add(
            FileTimeRange(
                file_id=file_id,
                source=InformationSource.FILENAME,
                start_raw="18500101",
                end_raw="18691231",
            )
        )
        session.commit()

        row = session.exec(select(FileTimeRange)).one()

    assert (row.start_raw, row.end_raw) == ("18500101", "18691231")
    assert row.to_sourced() is None


def test_a_file_range_keeps_the_calendar_as_published(engine, a_dataset_version):
    """
    The row holds the canonical name to compare on, and what the file said beside it
    """
    published = TimeRange.from_values(
        0.0, 60225.0, TimeAxis(TimeUnits(TimeStep.DAYS, "1850-01-01"), "365_day")
    )
    with Session(engine) as session:
        file_id = _a_file(session, a_dataset_version(session))
        session.add(
            FileTimeRange.from_sourced(
                SourcedTimeRange(published, InformationSource.VARIABLE_VALUES),
                file_id=file_id,
                start_raw="0.0",
                end_raw="60225.0",
                calendar_raw="365_day",
            )
        )
        session.commit()

        row = session.exec(select(FileTimeRange)).one()
        sourced = row.to_sourced()

    assert (row.calendar, row.calendar_raw) == ("noleap", "365_day")
    assert sourced is not None
    assert sourced.range == HISTORICAL_DAYS


def test_a_version_with_no_time_axis_records_no_range(engine, a_dataset_version):
    """An `fx` version is recorded as such, so nothing fetches for it again"""
    with Session(engine) as session:
        version_id = a_dataset_version(session, reporting_interval="fx")
        session.add(
            DatasetVersionTimeRange(
                dataset_version_id=version_id,
                source=InformationSource.FILENAME,
                status=TimeRangeStatus.NO_TIME_AXIS,
            )
        )
        session.commit()

        row = session.exec(select(DatasetVersionTimeRange)).one()

    assert row.status == TimeRangeStatus.NO_TIME_AXIS
    assert row.to_sourced() is None


def test_a_search_record_range_says_nothing_about_files(engine, a_dataset_version):
    """A search record cannot see files, so it has no contiguity and no file count"""
    with Session(engine) as session:
        version_id = a_dataset_version(session)
        session.add(
            DatasetVersionTimeRange.from_sourced(
                SourcedTimeRange(
                    HISTORICAL_MONTHS,
                    InformationSource.SEARCH_RECORD,
                    Assumption.POINTS_LIE_IN_STEPS_OF_THE_REPORTING_INTERVAL,
                ),
                dataset_version_id=version_id,
            )
        )
        session.commit()

        row = session.exec(select(DatasetVersionTimeRange)).one()

    assert row.is_contiguous is None
    assert row.n_files is None


# ---------------------------------------------------------------------------------
# Value types survive being written and read back
# ---------------------------------------------------------------------------------


ROUND_TRIP_RANGES = (
    pytest.param(
        SourcedTimeRange(
            HISTORICAL_MONTHS,
            InformationSource.FILENAME,
            Assumption.LAST_STEP_IS_ONE_REPORTING_INTERVAL,
        ),
        id="natural-monthly",
    ),
    pytest.param(
        SourcedTimeRange(
            TimeRange.from_values(0.125, 365.0, NOLEAP),
            InformationSource.VARIABLE_VALUES,
        ),
        id="dated-noleap-fraction",
    ),
    pytest.param(
        SourcedTimeRange(
            TimeRange.from_values(1850, 1851, YEARLY), InformationSource.FILENAME
        ),
        id="single-step",
    ),
)


@pytest.mark.parametrize("sourced", ROUND_TRIP_RANGES)
def test_a_file_range_survives_the_database(engine, a_dataset_version, sourced):
    """What goes in comes out: range, axis, source and assumption"""
    with Session(engine) as session:
        file_id = _a_file(session, a_dataset_version(session))
        session.add(
            FileTimeRange.from_sourced(
                sourced, file_id=file_id, start_raw="a", end_raw="b"
            )
        )
        session.commit()

    with Session(engine) as session:
        read_back = session.exec(select(FileTimeRange)).one().to_sourced()

    assert read_back == sourced


@pytest.mark.parametrize("sourced", ROUND_TRIP_RANGES)
def test_a_version_range_survives_the_database(engine, a_dataset_version, sourced):
    """What goes in comes out, with the contiguity and file count beside it"""
    combined = VersionTimeRange(sourced.range, is_contiguous=False, n_files=3)
    with Session(engine) as session:
        version_id = a_dataset_version(session)
        session.add(
            DatasetVersionTimeRange.from_sourced(
                sourced, dataset_version_id=version_id, combined=combined
            )
        )
        session.commit()

    with Session(engine) as session:
        row = session.exec(select(DatasetVersionTimeRange)).one()

    assert row.to_sourced() == sourced
    assert row.status == TimeRangeStatus.RECORDED
    assert (row.is_contiguous, row.n_files) == (False, 3)


def test_a_single_step_range_keeps_an_extent_of_one(engine, a_dataset_version):
    """
    The half-open end survives, so a one-year dataset is one year long

    The case that catches a conversion which stored the published end rather than the
    first step after it.
    """
    single = SourcedTimeRange(
        TimeRange.from_values(1850, 1851, YEARLY), InformationSource.FILENAME
    )
    with Session(engine) as session:
        version_id = a_dataset_version(session)
        session.add(
            DatasetVersionTimeRange.from_sourced(single, dataset_version_id=version_id)
        )
        session.commit()

    with Session(engine) as session:
        read_back = session.exec(select(DatasetVersionTimeRange)).one().to_sourced()

    assert read_back is not None
    assert str(read_back.range.extent) == "1 year"


def test_a_natural_row_which_is_not_whole_is_refused_on_reading(
    engine, a_dataset_version
):
    """A natural range is a count of steps, so a fraction on one is caught"""
    with Session(engine) as session:
        session.add(
            DatasetVersionTimeRange(
                dataset_version_id=a_dataset_version(session),
                source=InformationSource.FIX,
                status=TimeRangeStatus.RECORDED,
                start=22189.5,
                end_exclusive=22321.0,
                units="months",
            )
        )
        session.commit()

        row = session.exec(select(DatasetVersionTimeRange)).one()

    with pytest.raises(NotAWholeStepError):
        row.to_sourced()


def test_a_combined_range_must_be_the_range_recorded():
    """The contiguity and file count are about the range on the row, not another"""
    other = VersionTimeRange(
        TimeRange.from_values(1, 2, MONTHLY), is_contiguous=True, n_files=1
    )
    with pytest.raises(ValueError, match="is not the range being recorded"):
        DatasetVersionTimeRange.from_sourced(
            SourcedTimeRange(HISTORICAL_MONTHS, InformationSource.FILENAME),
            dataset_version_id=1,
            combined=other,
        )


def test_a_time_axis_survives_the_database(engine, a_dataset_version):
    """Units and calendar come back as the same axis"""
    with Session(engine) as session:
        session.add(
            DatasetVersionTimeAxis.from_time_axis(
                NOLEAP,
                dataset_version_id=a_dataset_version(session),
                source=InformationSource.VARIABLE_ATTRIBUTES,
            )
        )
        session.commit()

    with Session(engine) as session:
        row = session.exec(select(DatasetVersionTimeAxis)).one()

    assert row.to_time_axis() == NOLEAP


BRANCH_POINTS = (
    pytest.param(
        BranchPoint(
            in_parent=TimePoint(total_months(1950, 1), MONTHLY),
            in_child=TimePoint(total_months(1850, 1), MONTHLY),
        ),
        None,
        id="both-ends-published",
    ),
    pytest.param(
        BranchPoint(in_parent=TimePoint(36500.0, NOLEAP)),
        None,
        id="no-child-end",
    ),
    pytest.param(
        BranchPoint(
            in_parent=TimePoint(total_months(240, 1), MONTHLY),
            in_child=TimePoint(total_months(240, 1), MONTHLY),
        ),
        Assumption.BRANCH_TIME_IN_CHILD_IS_FIRST_TIME_BOUND,
        id="cmip5-assumed-child-end",
    ),
)


@pytest.mark.parametrize(("branch_point", "assumption"), BRANCH_POINTS)
def test_a_branch_point_survives_the_database(
    engine, a_dataset_version, branch_point, assumption
):
    """Each end comes back on its own axis, with the assumption it rests on"""
    with Session(engine) as session:
        version_id = a_dataset_version(session)
        session.add(
            DatasetVersionBranchPoint.from_branch_point(
                branch_point,
                parent_info_id=_a_parent_info(session, version_id),
                child_dataset_version_id=version_id,
                assumption=assumption,
            )
        )
        session.commit()

    with Session(engine) as session:
        row = session.exec(select(DatasetVersionBranchPoint)).one()

    assert row.to_branch_point() == branch_point
    assert row.assumption == assumption


def test_a_branch_point_names_the_rows_it_was_derived_from(engine, a_dataset_version):
    """
    The axis and range rows each end was placed with are kept, so a better one
    arriving can find the branch points it makes stale
    """
    with Session(engine) as session:
        child = a_dataset_version(session, experiment="historical")
        parent = a_dataset_version(session, experiment="piControl")
        axis = DatasetVersionTimeAxis.from_time_axis(
            NOLEAP,
            dataset_version_id=parent,
            source=InformationSource.VARIABLE_ATTRIBUTES,
        )
        parent_range = DatasetVersionTimeRange.from_sourced(
            SourcedTimeRange(HISTORICAL_MONTHS, InformationSource.FILENAME),
            dataset_version_id=parent,
        )
        session.add_all([axis, parent_range])
        session.flush()
        session.add(
            DatasetVersionBranchPoint.from_branch_point(
                BranchPoint(in_parent=TimePoint(total_months(1950, 1), MONTHLY)),
                parent_info_id=_a_parent_info(session, child),
                child_dataset_version_id=child,
                parent_axis_id=flushed_id(axis),
                parent_range_id=flushed_id(parent_range),
            )
        )
        session.commit()

        stale = session.exec(
            select(DatasetVersionBranchPoint).where(
                DatasetVersionBranchPoint.parent_axis_id == flushed_id(axis)
            )
        ).all()

    assert [each.child_dataset_version_id for each in stale] == [child]


# ---------------------------------------------------------------------------------
# Enums, and where a header read came from
# ---------------------------------------------------------------------------------


def test_enums_come_back_as_their_values(engine, a_dataset_version):
    """Stored as values, read back as plain strings which equal the members"""
    with Session(engine) as session:
        session.add(
            DatasetVersionTimeRange.from_sourced(
                SourcedTimeRange(
                    HISTORICAL_MONTHS,
                    InformationSource.FILENAME,
                    Assumption.LAST_STEP_IS_ONE_REPORTING_INTERVAL,
                ),
                dataset_version_id=a_dataset_version(session),
            )
        )
        session.commit()

    with Session(engine) as session:
        row = session.exec(select(DatasetVersionTimeRange)).one()

    assert row.source == InformationSource.FILENAME
    assert row.status == TimeRangeStatus.RECORDED
    assert row.assumption == Assumption.LAST_STEP_IS_ONE_REPORTING_INTERVAL


def test_a_bad_status_is_refused_on_construction():
    """A typo in a status is caught where it is made, not at commit"""
    with pytest.raises(ValidationError):
        DatasetVersionTimeRange(
            dataset_version_id=1,
            source=InformationSource.FILENAME,
            status="measured",
        )


def test_a_header_read_from_a_data_node_records_the_node_and_url(
    engine, a_dataset_version
):
    """The route's URL is kept, and every attribute goes in as JSON"""
    with Session(engine) as session:
        file_id = _a_file(session, a_dataset_version(session))
        node = DataNode(data_node=ROUTE.data_node)
        session.add(node)
        session.flush()
        session.add(
            FileMetadataDoc.from_file_header(
                _a_header(ROUTE), file_id=file_id, data_node_id=flushed_id(node)
            )
        )
        session.commit()

    with Session(engine) as session:
        row = session.exec(select(FileMetadataDoc)).one()

    assert row.url == ROUTE.url
    assert row.local_path is None
    assert row.layout == HeaderLayout.NETCDF4_HDF5
    assert row.file_size == 3_000_000_000
    assert json.loads(row.variable_attributes)["time"]["calendar"] == "noleap"


def test_a_header_read_locally_records_the_path(engine, a_dataset_version):
    """A local read has no node and no URL"""
    with Session(engine) as session:
        session.add(
            FileMetadataDoc.from_file_header(
                _a_header(None),
                file_id=_a_file(session, a_dataset_version(session)),
                local_path="/data/tas.nc",
            )
        )
        session.commit()

        row = session.exec(select(FileMetadataDoc)).one()

    assert (row.url, row.data_node_id, row.local_path) == (None, None, "/data/tas.nc")


@pytest.mark.parametrize(
    ("route", "local_path", "data_node_id", "match"),
    (
        pytest.param(None, None, None, "exactly once", id="neither"),
        pytest.param(ROUTE, "/data/tas.nc", 1, "exactly once", id="both"),
        pytest.param(ROUTE, None, None, "data_node_id", id="node-row-missing"),
    ),
)
def test_where_a_header_came_from_is_said_exactly_once(
    route: Route | None,
    local_path: str | None,
    data_node_id: int | None,
    match: str,
):
    """A header row which could not say where its bytes came from is refused"""
    with pytest.raises(ValueError, match=match):
        FileMetadataDoc.from_file_header(
            _a_header(route),
            file_id=1,
            data_node_id=data_node_id,
            local_path=local_path,
        )
