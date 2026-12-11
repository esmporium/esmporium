"""
The enrichment tables, and the renamed parent table, against a migrated database

`create_all` builds the schema from the models, so it can only ever agree with them.
These tests build it from the migrations instead, which is what a user's database
really goes through. Two things here are invisible to the check that the migrations
match the models: the `coalesce` identity index, which alembic cannot compare on
SQLite, and the parent rows copied across by the rename, which are data.
"""

from __future__ import annotations

import json

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select
from tests.unit.enrich.recorded_headers import RECORDED_HEADER_PARAMS

from esmporium.datasets import (
    DATASET_FACET_COLUMNS,
    Assumption,
    InformationSource,
    SourcedTimeRange,
)
from esmporium.datasets.time import (
    BranchPoint,
    TimeAxis,
    TimePoint,
    TimeRange,
    TimeStep,
    TimeUnits,
    VersionTimeRange,
    total_months,
)
from esmporium.db import (
    BRANCH_POINT_IDENTITY_INDEX,
    VERSION_TIME_RANGE_IDENTITY_INDEX,
    DataNode,
    Dataset,
    DatasetParentLink,
    DatasetVersion,
    DatasetVersionBranchPoint,
    DatasetVersionParentInfo,
    DatasetVersionTimeAxis,
    DatasetVersionTimeRange,
    File,
    FileMetadataDoc,
    FileTimeRange,
    ParentResolution,
    ParentVersionChoice,
    TimeRangeStatus,
    flushed_id,
)
from esmporium.db.migrate import get_alembic_config, upgrade_to_head

REVISION_BEFORE_THE_RENAME = "1f924ceac048"
REVISION_BEFORE_ONE_SOURCE_VOCABULARY = "0cb639d37c84"
"""The last revision with `datasetversionparent`, before it became `...parentinfo`"""

MONTHLY = TimeAxis(TimeUnits(TimeStep.MONTHS))
NOLEAP = TimeAxis(TimeUnits(TimeStep.DAYS, "1850-01-01"), "noleap")


def _move_to(engine, revision: str, *, down: bool = False) -> None:
    """Upgrade or downgrade a database to one revision"""
    config = get_alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        (command.downgrade if down else command.upgrade)(config, revision)


@pytest.fixture
def migrated(engine):
    """Get an engine whose schema was built by the migrations, not by `create_all`"""
    upgrade_to_head(engine)

    return engine


def _a_version(session: Session, experiment: str) -> int:
    """Store a dataset and one version of it; give back the version's id"""
    facets = dict.fromkeys(DATASET_FACET_COLUMNS, "placeholder")
    facets.update(project="CMIP6", variable="tas", experiment=experiment)
    dataset = Dataset(id_project_specific=f"a-{experiment}", **facets)
    session.add(dataset)
    session.flush()
    version = DatasetVersion(
        dataset_id=flushed_id(dataset),
        version="20190101",
        is_latest=True,
        retracted=False,
    )
    session.add(version)
    session.flush()

    return flushed_id(version)


def _a_file(session: Session, version_id: int) -> int:
    each = File(dataset_version_id=version_id, filename="tas_185001-201412.nc")
    session.add(each)
    session.flush()

    return flushed_id(each)


def test_every_enrichment_table_round_trips(migrated):
    """
    One row in each new table, every link between them set, survives the migrated
    schema
    """
    with Session(migrated) as session:
        child = _a_version(session, "historical")
        parent = _a_version(session, "piControl")
        file_id = _a_file(session, child)
        node = DataNode(data_node="esgf.example.org")
        session.add(node)
        session.flush()

        filename_range = SourcedTimeRange(
            TimeRange.from_values(
                total_months(1850, 1), total_months(2015, 1), MONTHLY
            ),
            InformationSource.FILENAME,
            Assumption.LAST_STEP_IS_ONE_REPORTING_INTERVAL,
        )
        session.add(
            FileTimeRange.from_sourced(
                filename_range, file_id=file_id, start_raw="185001", end_raw="201412"
            )
        )
        session.add(
            FileMetadataDoc(
                file_id=file_id,
                global_attributes=json.dumps({"branch_time_in_parent": 36500.0}),
                variable_attributes=json.dumps({"time": {"calendar": "noleap"}}),
                layout="netcdf4_hdf5",
                file_size=3_000_000_000,
                bytes_read=65536,
                n_requests=1,
                data_node_id=flushed_id(node),
                url="https://esgf.example.org/tas_185001-201412.nc",
            )
        )
        axis = DatasetVersionTimeAxis.from_time_axis(
            NOLEAP,
            dataset_version_id=parent,
            source=InformationSource.VARIABLE_ATTRIBUTES,
            file_id=file_id,
        )
        child_range = DatasetVersionTimeRange.from_sourced(
            filename_range,
            dataset_version_id=child,
            combined=VersionTimeRange(
                filename_range.range, is_contiguous=True, n_files=1
            ),
        )
        info = DatasetVersionParentInfo(
            dataset_version_id=child,
            source=InformationSource.GLOBAL_ATTRIBUTES,
            resolution=ParentResolution.RESOLVED,
            parent_time_units="days since 1850-01-01",
            branch_time_in_parent=36500.0,
            branch_time_in_child=0.0,
            file_id=file_id,
        )
        session.add_all([axis, child_range, info])
        session.flush()
        branch_point = BranchPoint(
            in_parent=TimePoint(36500.0, NOLEAP),
            in_child=TimePoint(total_months(1850, 1), MONTHLY),
        )
        session.add(
            DatasetVersionBranchPoint.from_branch_point(
                branch_point,
                parent_info_id=flushed_id(info),
                child_dataset_version_id=child,
                parent_axis_id=flushed_id(axis),
                child_range_id=flushed_id(child_range),
            )
        )
        session.commit()

    with Session(migrated) as session:
        file_range = session.exec(select(FileTimeRange)).one()
        metadata = session.exec(select(FileMetadataDoc)).one()
        stored_axis = session.exec(select(DatasetVersionTimeAxis)).one()
        stored_range = session.exec(select(DatasetVersionTimeRange)).one()
        stored_branch = session.exec(select(DatasetVersionBranchPoint)).one()

    assert file_range.to_sourced() == filename_range
    assert file_range.end_raw == "201412"
    assert metadata.file_size == 3_000_000_000
    assert metadata.retrieved_at is not None
    assert stored_axis.to_time_axis() == NOLEAP
    assert stored_range.to_sourced() == filename_range
    assert (stored_range.is_contiguous, stored_range.n_files) == (True, 1)
    assert stored_branch.to_branch_point() == branch_point
    assert stored_branch.parent_axis_id == stored_axis.id
    assert stored_branch.child_range_id == stored_range.id


@pytest.mark.parametrize("recording", RECORDED_HEADER_PARAMS)
def test_a_recorded_header_comes_back_unchanged(migrated, recording):
    """
    Every attribute of a real file's header survives being stored as JSON

    Real headers rather than made-up ones, because what a reader hands back -- floats,
    lists of numbers, long text -- is what has to survive.
    """
    header = recording.read()
    with Session(migrated) as session:
        file_id = _a_file(session, _a_version(session, "historical"))
        session.add(
            FileMetadataDoc.from_file_header(
                header, file_id=file_id, local_path=f"/data/{recording.filename}"
            )
        )
        session.commit()

    with Session(migrated) as session:
        row = session.exec(select(FileMetadataDoc)).one()

    assert json.loads(row.global_attributes) == dict(header.global_attributes)
    assert json.loads(row.variable_attributes) == {
        name: dict(each) for name, each in header.variable_attributes.items()
    }
    assert row.layout == header.layout


def test_the_version_range_identity_index_is_on_a_migrated_database(migrated):
    """
    The `coalesce` index exists and refuses a second row with no range

    Checked here because alembic cannot compare an expression index on SQLite, so the
    check that the migrations match the models would not notice it missing.
    """
    # Asked of SQLite itself: SQLAlchemy cannot reflect an expression index either.
    with migrated.connect() as connection:
        indexes = set(
            connection.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE type = 'index' "
                    "AND tbl_name = 'datasetversiontimerange'"
                )
            ).scalars()
        )
    assert VERSION_TIME_RANGE_IDENTITY_INDEX in indexes

    with Session(migrated) as session:
        version_id = _a_version(session, "piControl-fx")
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


def _store_a_parent_before_the_rename(engine) -> tuple[int, int, int]:
    """
    Write a parent row and its link the way the previous revision held them

    Returns
    -------
    :
        The child's version id, the parent-info row's id and the link's id
    """
    with Session(engine) as session:
        child = _a_version(session, "historical")
        parent = _a_version(session, "piControl")
        dataset_id = session.exec(
            select(DatasetVersion.dataset_id).where(DatasetVersion.id == parent)
        ).one()
        session.commit()

    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO datasetversionparent (id, dataset_version_id, source, "
                "resolution, parent_experiment, parent_time_units, "
                "branch_time_in_parent, branch_time_in_child, recorded_at) VALUES "
                "(41, :child, 'global_attributes', 'resolved', 'piControl', "
                "'days since 1850-01-01', 36500.0, 0.0, '2026-11-05 00:00:00')"
            ),
            {"child": child},
        )
        connection.execute(
            text(
                "INSERT INTO datasetparentlink (id, parent_info_id, "
                "child_dataset_version_id, parent_dataset_id, "
                "parent_dataset_version_id, version_choice) VALUES "
                "(7, 41, :child, :dataset, :parent, 'only_version')"
            ),
            {"child": child, "dataset": dataset_id, "parent": parent},
        )

    return child, 41, 7


def _check_the_parent_survived(engine, child: int, info_id: int, link_id: int) -> None:
    with Session(engine) as session:
        info = session.exec(select(DatasetVersionParentInfo)).one()
        link = session.exec(select(DatasetParentLink)).one()

    assert info.id == info_id
    assert info.dataset_version_id == child
    assert info.branch_time_in_parent == 36500.0
    assert info.branch_time_in_child == 0.0
    assert info.parent_time_units == "days since 1850-01-01"
    assert (link.id, link.parent_info_id) == (link_id, info_id)
    assert link.version_choice == ParentVersionChoice.ONLY_VERSION


def test_parent_rows_survive_the_rename(engine):
    """
    A parent recorded before the rename is still there after it, under the same id,
    and the link which resolves it still points at it
    """
    _move_to(engine, REVISION_BEFORE_THE_RENAME)
    child, info_id, link_id = _store_a_parent_before_the_rename(engine)

    upgrade_to_head(engine)

    assert "datasetversionparent" not in inspect(engine).get_table_names()
    _check_the_parent_survived(engine, child, info_id, link_id)


def test_parent_rows_survive_a_downgrade_and_upgrade(engine):
    """Undoing the migration copies the rows back, so doing it again loses nothing"""
    _move_to(engine, REVISION_BEFORE_THE_RENAME)
    child, info_id, link_id = _store_a_parent_before_the_rename(engine)
    upgrade_to_head(engine)

    _move_to(engine, REVISION_BEFORE_THE_RENAME, down=True)
    assert "datasetversionparentinfo" not in inspect(engine).get_table_names()
    upgrade_to_head(engine)

    _check_the_parent_survived(engine, child, info_id, link_id)


def test_the_branch_point_identity_index_is_on_a_migrated_database(migrated):
    """
    One branch point per parent-info row per pair of axes, and a CMIP5 one, whose
    child end is not placed, cannot be written twice
    """
    with migrated.connect() as connection:
        indexes = set(
            connection.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE type = 'index' "
                    "AND tbl_name = 'datasetversionbranchpoint'"
                )
            ).scalars()
        )
    assert BRANCH_POINT_IDENTITY_INDEX in indexes

    with Session(migrated) as session:
        child = _a_version(session, "historical")
        info = DatasetVersionParentInfo(
            dataset_version_id=child,
            source=InformationSource.GLOBAL_ATTRIBUTES,
            resolution=ParentResolution.RESOLVED,
        )
        session.add(info)
        session.flush()

        def a_branch_point(in_parent: TimePoint) -> DatasetVersionBranchPoint:
            return DatasetVersionBranchPoint.from_branch_point(
                BranchPoint(in_parent=in_parent),
                parent_info_id=flushed_id(info),
                child_dataset_version_id=child,
                assumption=Assumption.BRANCH_TIME_IN_CHILD_IS_FIRST_TIME_BOUND,
            )

        # Two axes, two rows.
        session.add(a_branch_point(TimePoint(22189, MONTHLY)))
        session.add(a_branch_point(TimePoint(0.0, NOLEAP)))
        session.commit()

        session.add(a_branch_point(TimePoint(22190, MONTHLY)))
        with pytest.raises(IntegrityError):
            session.commit()


def test_a_parent_from_the_search_index_is_renamed_search_record(engine):
    """The one stored value the merged source vocabulary changes"""
    _move_to(engine, REVISION_BEFORE_ONE_SOURCE_VOCABULARY)
    with Session(engine) as session:
        child = _a_version(session, "historical")
        session.commit()

    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO datasetversionparentinfo (id, dataset_version_id, source, "
                "resolution, recorded_at) VALUES "
                "(5, :child, 'search_metadata', 'no_parent_declared', "
                "'2026-12-01 00:00:00')"
            ),
            {"child": child},
        )

    upgrade_to_head(engine)

    with Session(engine) as session:
        info = session.exec(select(DatasetVersionParentInfo)).one()

    assert info.source == InformationSource.SEARCH_RECORD
