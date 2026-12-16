"""
Recording what dataset versions' files say about their time
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import httpx
import pytest
from sqlmodel import Session, col, select
from tests.conftest import HEADER_TEST_DATA, recorded_pieces

from esmporium.datasets import (
    AccessService,
    Assumption,
    ContainerFormat,
    HeaderReadOutcome,
    InformationSource,
    SourcedTimeRange,
    TimeAxis,
    TimeRange,
    TimeStep,
    TimeUnits,
    total_months,
)
from esmporium.db import (
    BranchPointOutsideParentRangeError,
    DataAccess,
    DataNode,
    DatasetParentLink,
    DatasetVersion,
    DatasetVersionBranchPoint,
    DatasetVersionParentInfo,
    DatasetVersionTimeAxis,
    DatasetVersionTimeRange,
    Download,
    DownloadStatus,
    File,
    FileMetadataDoc,
    FileTimeRange,
    HeaderReadCallRecord,
    LocalHeaderReadRecord,
    NotAnEnrichmentSourceError,
    ParentResolution,
    ParentVersionChoice,
    ReadLocation,
    TimeRangeStatus,
    UnknownDatasetVersionError,
    build_header_facts_provider,
    derive_branch_points,
    enrich_by_id,
    enrich_by_query,
    plan_enrichment,
    sources_for,
)
from esmporium.db.enrichment_to_database import _combine
from esmporium.db.results_to_database import flushed_id
from esmporium.headers import ReadBudget
from esmporium.query import QueryCMIP6
from esmporium.requirements import EnrichmentInput, MissingTimeFact, VersionFilter

if TYPE_CHECKING:
    from pathlib import Path

NODE = "esgf.example.org"

CMIP5_RECORDING = "cmip5-netcdf3-time-bounds"
"""A real CMIP5 file: its header and its first and last time bounds"""

CMIP5_MODEL = "BCC-CSM1.1(m)"
"""How the search index spells the recorded file's model"""

MONTHS = TimeAxis(TimeUnits(TimeStep.MONTHS))
NOLEAP_1850 = TimeAxis(TimeUnits(TimeStep.DAYS, "1850-01-01"), "noleap")


def _recording_as_a_file(name: str, directory: Path) -> tuple[Path, str, int]:
    """
    Write a recording out as a sparse file of the real file's size

    Returns
    -------
    :
        Where it is, the real file's name, and its size
    """
    pieces, size = recorded_pieces(name)
    manifest = json.loads((HEADER_TEST_DATA / f"{name}.json").read_text())
    path = directory / manifest["file"]
    with path.open("wb") as out:
        for offset, piece in pieces.items():
            out.seek(offset)
            out.write(piece)
        out.truncate(size)

    return path, manifest["file"], size


def _serving_file(path: Path) -> httpx.Client:
    """A client answering every range request out of a file on disk"""
    size = path.stat().st_size

    def answer(request: httpx.Request) -> httpx.Response:
        found = re.fullmatch(r"bytes=(\d+)-(\d+)", request.headers["Range"])
        assert found is not None
        start, end = int(found[1]), min(int(found[2]), size - 1)
        with path.open("rb") as each:
            each.seek(start)
            content = each.read(end - start + 1)

        return httpx.Response(
            206,
            content=content,
            headers={"Content-Range": f"bytes {start}-{end}/{size}"},
        )

    return httpx.Client(transport=httpx.MockTransport(answer))


def _refusing() -> httpx.Client:
    """A client which fails the test if anything is fetched"""

    def refuse(request: httpx.Request) -> httpx.Response:
        msg = f"nothing should have been fetched, but {request.url} was"
        raise AssertionError(msg)

    return httpx.Client(transport=httpx.MockTransport(refuse))


def _a_file(
    session: Session,
    version_id: int,
    filename: str,
    *,
    size: int | None = 1000,
    route: bool = True,
) -> int:
    """Store one file of a version, with an HTTPS route to it unless told not to"""
    each = File(dataset_version_id=version_id, filename=filename, size=size)
    session.add(each)
    session.flush()

    if route:
        node = session.exec(select(DataNode).where(DataNode.data_node == NODE)).first()
        if node is None:
            node = DataNode(data_node=NODE)
            session.add(node)
            session.flush()

        session.add(
            DataAccess(
                dataset_version_id=version_id,
                file_id=each.id,
                data_node_id=node.id,
                service=AccessService.HTTPS,
                container_format=ContainerFormat.NETCDF,
                url=f"https://{NODE}/thredds/fileServer/{filename}",
                raw_json="{}",
            )
        )
        session.flush()

    return flushed_id(each)


def _downloaded(session: Session, file_id: int, path: Path) -> None:
    """Record a file as downloaded to `path`"""
    session.add(Download(file_id=file_id, status=DownloadStatus.DONE, path=str(path)))
    session.flush()


def _a_cmip6_version(session: Session, a_dataset_version, **facets) -> int:
    return a_dataset_version(
        session,
        project="CMIP6",
        model="M",
        processing_id="Amon",
        grid_label="gn",
        variant_label="r1i1p1f1",
        **facets,
    )


def _a_cmip5_version(session: Session, a_dataset_version) -> int:
    return a_dataset_version(
        session,
        project="CMIP5",
        model=CMIP5_MODEL,
        experiment="abrupt4xCO2",
        variant_label="r1i1p1",
        grid_label=None,
        processing_id="Amon",
    )


class _CountingExecutor(ThreadPoolExecutor):
    """A thread pool which counts what it is handed"""

    def __init__(self) -> None:
        super().__init__(max_workers=2)
        self.submitted = 0

    def submit(self, *args, **kwargs):
        self.submitted += 1
        return super().submit(*args, **kwargs)


def _rows(session: Session, table, **where):
    statement = select(table)
    for column, value in where.items():
        statement = statement.where(col(getattr(table, column)) == value)

    return session.exec(statement).all()


class TestWhichSources:
    def test_each_missing_fact_asks_for_the_cheapest_source(self):
        """A range is read off the filenames, a calendar needs a header"""
        wanted = sources_for(
            [
                EnrichmentInput(1, MissingTimeFact.TIME_RANGE),
                EnrichmentInput(2, MissingTimeFact.CALENDAR),
                3,
            ]
        )

        assert wanted[1] == {InformationSource.FILENAME}
        assert wanted[2] == {InformationSource.VARIABLE_ATTRIBUTES}
        assert wanted[3] == {
            InformationSource.FILENAME,
            InformationSource.GLOBAL_ATTRIBUTES,
            InformationSource.VARIABLE_ATTRIBUTES,
        }

    def test_stated_sources_apply_to_every_version(self):
        wanted = sources_for(
            [EnrichmentInput(1, MissingTimeFact.TIME_RANGE), 2],
            {InformationSource.VARIABLE_VALUES},
        )

        assert set(wanted.values()) == {frozenset({InformationSource.VARIABLE_VALUES})}

    @pytest.mark.parametrize(
        "source", (InformationSource.SEARCH_RECORD, InformationSource.FIX)
    )
    def test_a_source_not_retrieved_here_is_refused(self, source):
        with pytest.raises(NotAnEnrichmentSourceError, match=source.value):
            sources_for([1], {source})

    def test_an_unknown_version_is_refused(self, engine):
        with Session(engine) as session, pytest.raises(UnknownDatasetVersionError):
            enrich_by_id(session, [99], client=_refusing())


class TestFilenames:
    def test_files_meeting_end_to_end_give_one_contiguous_range(
        self, engine, a_dataset_version
    ):
        with Session(engine) as session:
            version_id = _a_cmip6_version(session, a_dataset_version)
            _a_file(
                session,
                version_id,
                "tas_Amon_M_historical_r1i1p1f1_gn_185001-194912.nc",
            )
            _a_file(
                session,
                version_id,
                "tas_Amon_M_historical_r1i1p1f1_gn_195001-201412.nc",
            )
            session.commit()

            report = enrich_by_id(
                session,
                [EnrichmentInput(version_id, MissingTimeFact.TIME_RANGE)],
                client=_refusing(),
            )

            files = _rows(session, FileTimeRange, source=InformationSource.FILENAME)
            (version,) = _rows(
                session, DatasetVersionTimeRange, source=InformationSource.FILENAME
            )

        assert len(files) == 2
        assert (version.start, version.end_exclusive) == (
            total_months(1850, 1),
            total_months(2015, 1),
        )
        assert version.units == "months"
        assert version.is_contiguous is True
        assert version.n_files == 2
        assert version.assumption == Assumption.LAST_STEP_IS_ONE_REPORTING_INTERVAL
        assert report.cannot_enrich == ()

    def test_a_query_enriches_the_versions_it_finds(self, engine, a_dataset_version):
        """`enrich_by_query` is `find_datasets`, then `enrich_by_id` on what it found"""
        with Session(engine) as session:
            ids = {}
            for experiment in ("historical", "ssp245"):
                ids[experiment] = _a_cmip6_version(
                    session, a_dataset_version, experiment=experiment
                )
                _a_file(
                    session,
                    ids[experiment],
                    f"tas_Amon_M_{experiment}_r1i1p1f1_gn_185001-194912.nc",
                )
            session.commit()

            enrich_by_query(
                session,
                QueryCMIP6(experiment_id="historical", variable_id="tas"),
                sources={InformationSource.FILENAME},
                client=_refusing(),
            )

            rows = _rows(
                session, DatasetVersionTimeRange, source=InformationSource.FILENAME
            )

        assert [row.dataset_version_id for row in rows] == [ids["historical"]]

    def test_a_query_takes_the_version_filter(self, engine, a_dataset_version):
        """The filter chooses which version a query enriches, as it does for `find`"""
        with Session(engine) as session:
            old_id = _a_cmip6_version(
                session, a_dataset_version, experiment="historical"
            )
            old = session.get(DatasetVersion, old_id)
            new = DatasetVersion(
                dataset_id=old.dataset_id,
                version="20271008",
                is_latest=True,
                retracted=True,
            )
            session.add(new)
            session.flush()
            new_id = flushed_id(new)
            for version_id in (old_id, new_id):
                _a_file(
                    session,
                    version_id,
                    "tas_Amon_M_historical_r1i1p1f1_gn_185001-194912.nc",
                )
            session.commit()

            query = QueryCMIP6(experiment_id="historical", variable_id="tas")
            by_default = enrich_by_query(
                session, query, sources={InformationSource.FILENAME}, client=_refusing()
            )
            by_any = enrich_by_query(
                session,
                query,
                versions=VersionFilter.ANY,
                sources={InformationSource.FILENAME},
                client=_refusing(),
            )

        assert by_default.dataset_version_ids == (old_id,)
        assert by_any.dataset_version_ids == (new_id,)

    def test_a_query_matching_nothing_enriches_nothing(self, engine, a_dataset_version):
        with Session(engine) as session:
            _a_cmip6_version(session, a_dataset_version, experiment="historical")
            session.commit()

            report = enrich_by_query(
                session,
                QueryCMIP6(experiment_id="ssp585", variable_id="tas"),
                client=_refusing(),
            )

            rows = _rows(session, DatasetVersionTimeRange)

        assert report.dataset_version_ids == ()
        assert rows == []

    def test_a_missing_file_shows_as_a_gap(self, engine, a_dataset_version):
        with Session(engine) as session:
            version_id = _a_cmip6_version(session, a_dataset_version)
            _a_file(
                session,
                version_id,
                "tas_Amon_M_historical_r1i1p1f1_gn_185001-189912.nc",
            )
            _a_file(
                session,
                version_id,
                "tas_Amon_M_historical_r1i1p1f1_gn_195001-201412.nc",
            )
            session.commit()

            enrich_by_id(
                session, [EnrichmentInput(version_id, MissingTimeFact.TIME_RANGE)]
            )
            (version,) = _rows(session, DatasetVersionTimeRange)

        assert version.is_contiguous is False
        assert version.end_exclusive == total_months(2015, 1)

    def test_daily_filenames_keep_their_stamps_and_need_a_calendar(
        self, engine, a_dataset_version
    ):
        with Session(engine) as session:
            version_id = _a_cmip6_version(
                session, a_dataset_version, reporting_interval="day"
            )
            _a_file(
                session,
                version_id,
                "tas_day_M_historical_r1i1p1f1_gn_18500101-18991231.nc",
            )
            session.commit()

            enrich_by_id(
                session, [EnrichmentInput(version_id, MissingTimeFact.TIME_RANGE)]
            )
            (file,) = _rows(session, FileTimeRange)
            (version,) = _rows(session, DatasetVersionTimeRange)

        assert (file.start_raw, file.end_raw, file.start) == (
            "18500101",
            "18991231",
            None,
        )
        assert version.status == TimeRangeStatus.NEEDS_A_CALENDAR

    def test_fixed_fields_have_no_time_axis(self, engine, a_dataset_version):
        with Session(engine) as session:
            version_id = _a_cmip6_version(
                session, a_dataset_version, reporting_interval="fx"
            )
            session.commit()

            enrich_by_id(session, [version_id], client=_refusing())
            (version,) = _rows(session, DatasetVersionTimeRange)

        assert version.status == TimeRangeStatus.NO_TIME_AXIS

    def test_a_version_with_no_files_cannot_be_enriched_yet(
        self, engine, a_dataset_version
    ):
        with Session(engine) as session:
            version_id = _a_cmip6_version(session, a_dataset_version)
            session.commit()

            report = enrich_by_id(
                session, [EnrichmentInput(version_id, MissingTimeFact.TIME_RANGE)]
            )
            rows = _rows(session, DatasetVersionTimeRange)

        assert rows == []
        assert [
            (each.dataset_version_id, each.source) for each in report.cannot_enrich
        ] == [(version_id, InformationSource.FILENAME)]

    def test_a_second_run_has_nothing_left_to_do(self, engine, a_dataset_version):
        with Session(engine) as session:
            version_id = _a_cmip6_version(session, a_dataset_version)
            _a_file(
                session,
                version_id,
                "tas_Amon_M_historical_r1i1p1f1_gn_185001-201412.nc",
            )
            session.commit()

            wanted = {version_id: {InformationSource.FILENAME}}
            enrich_by_id(session, [version_id], sources=wanted[version_id])

            assert plan_enrichment(session, wanted) == {}


class TestHeaders:
    def test_a_downloaded_copy_is_read_without_any_request(
        self, engine, a_dataset_version, tmp_path
    ):
        """One read gives the parent and the time axis, and both are kept"""
        path, filename, size = _recording_as_a_file(CMIP5_RECORDING, tmp_path)
        with Session(engine) as session:
            version_id = _a_cmip5_version(session, a_dataset_version)
            file_id = _a_file(session, version_id, filename, size=size)
            _downloaded(session, file_id, path)
            session.commit()

            enrich_by_id(
                session,
                [version_id],
                sources={
                    InformationSource.GLOBAL_ATTRIBUTES,
                    InformationSource.VARIABLE_ATTRIBUTES,
                },
                client=_refusing(),
            )

            (doc,) = _rows(session, FileMetadataDoc)
            (axis,) = _rows(session, DatasetVersionTimeAxis)
            (parent,) = _rows(session, DatasetVersionParentInfo)

        assert (doc.local_path, doc.url) == (str(path), None)
        assert (axis.units, axis.calendar, axis.file_id) == (
            "days since 0240-01-01",
            "noleap",
            file_id,
        )
        assert parent.source == InformationSource.GLOBAL_ATTRIBUTES
        assert parent.parent_experiment == "piControl"

    def test_a_data_node_is_read_when_there_is_no_copy(
        self, engine, a_dataset_version, tmp_path
    ):
        path, filename, size = _recording_as_a_file(CMIP5_RECORDING, tmp_path)
        with Session(engine) as session:
            version_id = _a_cmip5_version(session, a_dataset_version)
            _a_file(session, version_id, filename, size=size)
            session.commit()

            with _serving_file(path) as client:
                enrich_by_id(
                    session,
                    [EnrichmentInput(version_id, MissingTimeFact.CALENDAR)],
                    client=client,
                )

            (doc,) = _rows(session, FileMetadataDoc)
            (axis,) = _rows(session, DatasetVersionTimeAxis)

        assert doc.url == f"https://{NODE}/thredds/fileServer/{filename}"
        assert doc.data_node_id is not None
        assert axis.calendar == "noleap"

    def test_a_header_read_for_a_parent_is_not_read_again_for_the_calendar(
        self, engine, a_dataset_version, tmp_path
    ):
        """Reading for a parent and reading for a calendar are the same read"""
        path, filename, size = _recording_as_a_file(CMIP5_RECORDING, tmp_path)
        with Session(engine) as session:
            version_id = _a_cmip5_version(session, a_dataset_version)
            _a_file(session, version_id, filename, size=size)
            session.commit()

            with _serving_file(path) as client:
                build_header_facts_provider(client=client, record_health=False)(
                    session, [version_id]
                )
            # The parent read kept the whole header, time axis included.
            assert len(_rows(session, FileMetadataDoc)) == 1
            session.delete(_rows(session, DatasetVersionTimeAxis)[0])
            session.commit()

            enrich_by_id(
                session,
                [EnrichmentInput(version_id, MissingTimeFact.CALENDAR)],
                client=_refusing(),
            )
            (axis,) = _rows(session, DatasetVersionTimeAxis)

        assert axis.units == "days since 0240-01-01"

    def test_one_read_answers_for_every_variable_of_a_simulation(
        self, engine, a_dataset_version, tmp_path
    ):
        path, filename, size = _recording_as_a_file(CMIP5_RECORDING, tmp_path)
        with Session(engine) as session:
            tas = _a_cmip5_version(session, a_dataset_version)
            rsut = a_dataset_version(
                session,
                project="CMIP5",
                model=CMIP5_MODEL,
                experiment="abrupt4xCO2",
                variant_label="r1i1p1",
                variable="rsut",
                grid_label=None,
                processing_id="Amon",
            )
            _a_file(session, tas, filename, size=size)
            _a_file(session, rsut, "rsut_Amon.nc", size=size + 1, route=False)
            session.commit()

            with _serving_file(path) as client:
                enrich_by_id(
                    session,
                    [tas, rsut],
                    sources={InformationSource.VARIABLE_ATTRIBUTES},
                    client=client,
                )
            axes = _rows(session, DatasetVersionTimeAxis)

        # Both versions' axes name the one file that was read.
        assert {axis.dataset_version_id for axis in axes} == {tas, rsut}
        assert len({axis.file_id for axis in axes}) == 1


class TestExecutors:
    """
    Reads run where the caller says, one executor per place the bytes come from
    """

    def test_a_downloaded_copy_is_read_through_the_local_executor_and_recorded(
        self, engine, a_dataset_version, tmp_path
    ):
        path, filename, size = _recording_as_a_file(CMIP5_RECORDING, tmp_path)
        with Session(engine) as session, _CountingExecutor() as local:
            version_id = _a_cmip5_version(session, a_dataset_version)
            file_id = _a_file(session, version_id, filename, size=size)
            _downloaded(session, file_id, path)
            session.commit()

            enrich_by_id(
                session,
                [EnrichmentInput(version_id, MissingTimeFact.CALENDAR)],
                client=_refusing(),
                executors={ReadLocation.LOCAL: local},
            )
            (read,) = _rows(session, LocalHeaderReadRecord)

        assert local.submitted == 1
        assert (read.file_id, read.local_path) == (file_id, str(path))
        assert read.outcome == HeaderReadOutcome.SUCCESS
        assert read.error is None
        assert read.bytes_read > 0
        assert read.n_reads >= 1
        assert read.seconds >= 0

    def test_a_copy_which_does_not_read_is_recorded_with_why(
        self, engine, a_dataset_version, tmp_path
    ):
        path = tmp_path / "tas_Amon_bcc-csm1-1-m_abrupt4xCO2_r1i1p1_024001-038912.nc"
        path.write_bytes(b"GRIB" + bytes(60))
        with Session(engine) as session:
            version_id = _a_cmip5_version(session, a_dataset_version)
            file_id = _a_file(
                session, version_id, path.name, size=path.stat().st_size, route=False
            )
            _downloaded(session, file_id, path)
            session.commit()

            report = enrich_by_id(
                session,
                [EnrichmentInput(version_id, MissingTimeFact.CALENDAR)],
                client=_refusing(),
            )
            (read,) = _rows(session, LocalHeaderReadRecord)

        assert read.outcome == HeaderReadOutcome.UNSUPPORTED_FORMAT
        assert read.error is not None
        assert "UnsupportedHeaderFormatError" in read.error
        assert report.cannot_enrich

    def test_a_data_node_is_read_through_the_remote_executor(
        self, engine, a_dataset_version, tmp_path
    ):
        path, filename, size = _recording_as_a_file(CMIP5_RECORDING, tmp_path)
        with Session(engine) as session, _CountingExecutor() as remote:
            version_id = _a_cmip5_version(session, a_dataset_version)
            _a_file(session, version_id, filename, size=size)
            session.commit()

            with _serving_file(path) as client:
                enrich_by_id(
                    session,
                    [EnrichmentInput(version_id, MissingTimeFact.CALENDAR)],
                    client=client,
                    executors={ReadLocation.REMOTE: remote},
                )
            (axis,) = _rows(session, DatasetVersionTimeAxis)

            assert _rows(session, HeaderReadCallRecord)
            assert not _rows(session, LocalHeaderReadRecord)

        assert remote.submitted == 1
        assert axis.calendar == "noleap"


class TestBudgets:
    """
    A read which runs out of budget says which argument would give it more
    """

    def test_a_header_over_its_budget_names_header_budget(
        self, engine, a_dataset_version, tmp_path
    ):
        path, filename, size = _recording_as_a_file(CMIP5_RECORDING, tmp_path)
        with Session(engine) as session:
            version_id = _a_cmip5_version(session, a_dataset_version)
            file_id = _a_file(session, version_id, filename, size=size, route=False)
            _downloaded(session, file_id, path)
            session.commit()

            report = enrich_by_id(
                session,
                [EnrichmentInput(version_id, MissingTimeFact.CALENDAR)],
                client=_refusing(),
                header_budget=ReadBudget(
                    max_requests=1, max_bytes=1 << 20, block_bytes=64
                ),
            )

        (cannot,) = report.cannot_enrich
        assert cannot.source == InformationSource.VARIABLE_ATTRIBUTES
        assert "`header_budget`" in cannot.reason

    def test_time_bounds_over_their_budget_name_time_bounds_budget(
        self, engine, a_dataset_version, tmp_path
    ):
        """The recording's last time bounds take a second request; one is allowed"""
        path, filename, size = _recording_as_a_file(CMIP5_RECORDING, tmp_path)
        with Session(engine) as session:
            version_id = _a_cmip5_version(session, a_dataset_version)
            file_id = _a_file(session, version_id, filename, size=size, route=False)
            _downloaded(session, file_id, path)
            session.commit()

            report = enrich_by_id(
                session,
                [version_id],
                sources={InformationSource.VARIABLE_VALUES},
                client=_refusing(),
                time_bounds_budget=ReadBudget(max_requests=1, max_bytes=1 << 20),
            )

        (cannot,) = report.cannot_enrich
        assert cannot.source == InformationSource.VARIABLE_VALUES
        assert cannot.reason.startswith("1 of 1 files could not be read, 1 of them")
        assert "`time_bounds_budget`" in cannot.reason

    def test_a_data_node_read_over_its_budget_names_it_too(
        self, engine, a_dataset_version, tmp_path
    ):
        path, filename, size = _recording_as_a_file(CMIP5_RECORDING, tmp_path)
        with Session(engine) as session:
            version_id = _a_cmip5_version(session, a_dataset_version)
            _a_file(session, version_id, filename, size=size)
            session.commit()

            with _serving_file(path) as client:
                report = enrich_by_id(
                    session,
                    [version_id],
                    sources={InformationSource.VARIABLE_VALUES},
                    client=client,
                    time_bounds_budget=ReadBudget(max_requests=1, max_bytes=1 << 20),
                )

        (cannot,) = report.cannot_enrich
        assert "`time_bounds_budget`" in cannot.reason


@pytest.mark.usefixtures("needs_cftime")
class TestTimeValues:
    def test_the_bounds_give_a_dated_and_a_natural_range(
        self, engine, a_dataset_version, tmp_path
    ):
        path, filename, size = _recording_as_a_file(CMIP5_RECORDING, tmp_path)
        with Session(engine) as session:
            version_id = _a_cmip5_version(session, a_dataset_version)
            file_id = _a_file(session, version_id, filename, size=size)
            _downloaded(session, file_id, path)
            session.commit()

            report = enrich_by_id(
                session,
                [version_id],
                sources={InformationSource.FILENAME, InformationSource.VARIABLE_VALUES},
                client=_refusing(),
            )
            (file,) = _rows(
                session, FileTimeRange, source=InformationSource.VARIABLE_VALUES
            )
            (from_filename,) = _rows(
                session, FileTimeRange, source=InformationSource.FILENAME
            )
            ranges = {
                row.units: row
                for row in _rows(
                    session,
                    DatasetVersionTimeRange,
                    source=InformationSource.VARIABLE_VALUES,
                )
            }

        assert file.calendar == "noleap"
        assert file.calendar_raw == "noleap"
        # A filename says nothing about the calendar.
        assert from_filename.calendar_raw is None
        assert set(ranges) == {"months", "days since 0240-01-01"}
        natural = ranges["months"]
        assert (natural.start, natural.end_exclusive) == (
            total_months(240, 1),
            total_months(390, 1),
        )
        assert natural.n_files == 1
        # The filename and the bounds agree, so nothing is reported.
        assert report.disagreements == ()

    def test_asking_for_the_bounds_adds_rows_and_removes_none(
        self, engine, a_dataset_version, tmp_path
    ):
        path, filename, size = _recording_as_a_file(CMIP5_RECORDING, tmp_path)
        with Session(engine) as session:
            version_id = _a_cmip5_version(session, a_dataset_version)
            file_id = _a_file(session, version_id, filename, size=size)
            _downloaded(session, file_id, path)
            session.commit()

            enrich_by_id(session, [version_id], client=_refusing())
            before = {
                (row.source, row.units)
                for row in _rows(session, DatasetVersionTimeRange)
            }
            enrich_by_id(
                session,
                [version_id],
                sources={InformationSource.VARIABLE_VALUES},
                client=_refusing(),
            )
            after = {
                (row.source, row.units)
                for row in _rows(session, DatasetVersionTimeRange)
            }

        assert before < after


def _a_parent_and_child(  # noqa: PLR0913 - one argument per published fact
    session: Session,
    a_dataset_version,
    *,
    child_project: str = "CMIP6",
    source: InformationSource = InformationSource.GLOBAL_ATTRIBUTES,
    parent_time_units: str | None = "days since 1850-01-01",
    branch_time_in_parent: float | None = 3650.0,
    branch_time_in_child: float | None = 0.0,
) -> tuple[int, int, int]:
    """
    Store a resolved parent and child, each on a noleap axis with a monthly range

    The parent runs 1850 to 2350 and the child 1850 to 2015.

    Returns
    -------
    :
        The parent's version id, the child's, and the parent-info row's id
    """
    parent = a_dataset_version(
        session, project=child_project, experiment="piControl", processing_id="Amon"
    )
    child = a_dataset_version(
        session, project=child_project, experiment="historical", processing_id="Amon"
    )
    info = DatasetVersionParentInfo(
        dataset_version_id=child,
        source=source,
        resolution=ParentResolution.RESOLVED,
        parent_time_units=parent_time_units,
        branch_time_in_parent=branch_time_in_parent,
        branch_time_in_child=branch_time_in_child,
    )
    session.add(info)
    session.flush()
    parent_dataset_id = session.exec(
        select(DatasetVersion.dataset_id).where(DatasetVersion.id == parent)
    ).one()
    session.add(
        DatasetParentLink(
            parent_info_id=flushed_id(info),
            child_dataset_version_id=child,
            parent_dataset_id=parent_dataset_id,
            parent_dataset_version_id=parent,
            version_choice=ParentVersionChoice.ONLY_VERSION,
        )
    )
    for version_id, end in ((parent, 2350), (child, 2015)):
        session.add(
            DatasetVersionTimeAxis.from_time_axis(
                NOLEAP_1850,
                dataset_version_id=version_id,
                source=InformationSource.VARIABLE_ATTRIBUTES,
            )
        )
        session.add(
            DatasetVersionTimeRange(
                dataset_version_id=version_id,
                source=InformationSource.FILENAME,
                status=TimeRangeStatus.RECORDED,
                start=total_months(1850, 1),
                end_exclusive=total_months(end, 1),
                units="months",
            )
        )
    session.flush()

    return parent, child, flushed_id(info)


@pytest.mark.usefixtures("needs_cftime")
class TestBranchPoints:
    def test_both_ends_are_placed_on_the_runs_month_axes(
        self, engine, a_dataset_version
    ):
        with Session(engine) as session:
            _, child, info_id = _a_parent_and_child(session, a_dataset_version)

            (row,) = derive_branch_points(session, child)

        assert row.parent_info_id == info_id
        # Ten noleap years after 1850-01-01 is January 1860.
        assert (row.in_parent, row.in_parent_units) == (total_months(1860, 1), "months")
        assert (row.in_child, row.in_child_units) == (total_months(1850, 1), "months")
        assert row.assumption is None

    def test_one_row_per_pair_of_axes(self, engine, a_dataset_version):
        """A dated range on both runs adds a dated branch point beside a monthly one"""
        with Session(engine) as session:
            parent, child, _ = _a_parent_and_child(session, a_dataset_version)
            for version_id in (parent, child):
                session.add(
                    DatasetVersionTimeRange(
                        dataset_version_id=version_id,
                        source=InformationSource.VARIABLE_VALUES,
                        status=TimeRangeStatus.RECORDED,
                        start=0.0,
                        end_exclusive=365.0 * 165,
                        units=str(NOLEAP_1850.units),
                        calendar="noleap",
                    )
                )
            session.flush()

            rows = derive_branch_points(session, child)

        assert {(row.in_parent_units, row.in_child_units) for row in rows} == {
            ("months", "months"),
            ("days since 1850-01-01", "days since 1850-01-01"),
        }
        dated = next(row for row in rows if row.in_parent_units != "months")
        assert (dated.in_parent, dated.in_child) == (3650.0, 0.0)

    def test_cmip5_needs_a_fix_before_it_has_a_branch_point(
        self, engine, a_dataset_version
    ):
        with Session(engine) as session:
            _, child, _ = _a_parent_and_child(
                session,
                a_dataset_version,
                child_project="CMIP5",
                parent_time_units=None,
                branch_time_in_child=None,
            )

            assert derive_branch_points(session, child) == []

    def test_a_cmip5_fix_gives_a_branch_point_resting_on_an_assumption(
        self, engine, a_dataset_version
    ):
        with Session(engine) as session:
            _, child, _ = _a_parent_and_child(
                session,
                a_dataset_version,
                child_project="CMIP5",
                source=InformationSource.FIX,
                branch_time_in_child=None,
            )

            (row,) = derive_branch_points(session, child)

        assert row.in_child is None
        assert row.assumption == Assumption.BRANCH_TIME_IN_CHILD_IS_FIRST_TIME_BOUND

    def test_a_fix_branching_outside_the_parents_data_is_refused(
        self, engine, a_dataset_version
    ):
        with Session(engine) as session:
            _, child, _ = _a_parent_and_child(
                session,
                a_dataset_version,
                source=InformationSource.FIX,
                # 600 noleap years after 1850: past the parent's end in 2350.
                branch_time_in_parent=365.0 * 600,
            )

            with pytest.raises(BranchPointOutsideParentRangeError):
                derive_branch_points(session, child)

    def test_a_published_branch_outside_the_parents_data_is_kept(
        self, engine, a_dataset_version
    ):
        """What a file says is recorded; only a fix of ours is refused"""
        with Session(engine) as session:
            _, child, _ = _a_parent_and_child(
                session, a_dataset_version, branch_time_in_parent=365.0 * 600
            )

            assert len(derive_branch_points(session, child)) == 1

    def test_enriching_derives_the_branch_points_it_touches(
        self, engine, a_dataset_version
    ):
        with Session(engine) as session:
            parent, child, _ = _a_parent_and_child(session, a_dataset_version)
            session.commit()

            report = enrich_by_id(
                session,
                [EnrichmentInput(parent, MissingTimeFact.TIME_RANGE)],
                client=_refusing(),
            )
            rows = _rows(session, DatasetVersionBranchPoint)

        assert [row.child_dataset_version_id for row in rows] == [child]
        assert report.rows_written["datasetversionbranchpoint"] == 1

    def test_a_branch_point_input_brings_in_the_parent(self, engine, a_dataset_version):
        with Session(engine) as session:
            parent, child, _ = _a_parent_and_child(session, a_dataset_version)
            session.commit()

            report = enrich_by_id(
                session,
                [EnrichmentInput(child, MissingTimeFact.BRANCH_POINT)],
                client=_refusing(),
            )

        assert set(report.dataset_version_ids) == {parent, child}


def test_a_version_whose_files_name_one_calendar_two_ways_combines():
    """
    CESM2 abrupt-4xCO2 tas v20190927: `000101-015012` says `noleap`, `015101-019912`
    says `365_day`, both counted from 0001-01-01
    """
    epoch = TimeUnits(TimeStep.DAYS, "0001-01-01")
    first = TimeRange.from_values(0, 150 * 365, TimeAxis(epoch, "noleap"))
    second = TimeRange.from_values(150 * 365, 199 * 365, TimeAxis(epoch, "365_day"))

    combined = _combine(
        [
            SourcedTimeRange(first, InformationSource.VARIABLE_VALUES),
            SourcedTimeRange(second, InformationSource.VARIABLE_VALUES),
        ]
    )

    assert combined is not None
    assert combined.is_contiguous
    assert combined.range == TimeRange.from_values(
        0, 199 * 365, TimeAxis(epoch, "noleap")
    )
