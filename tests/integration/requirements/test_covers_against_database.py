"""
`Covers` solved against a migrated database, through every step that feeds it

The loop the enrichment step was built for, offline:

```text
solve ─► NEEDS_FIND_PARENTS ─► find_parents_by_id(result.find_parents_by_id_inputs)
solve ─► NEEDS_ENRICHMENT   ─► enrich_by_id(result.enrich_by_id_inputs)   (repeated)
solve ─► satisfied / unsatisfied
```

The child is a real CMIP6 file: the recorded TaiESM1 `abrupt-4xCO2` `tas` header and
time bounds in `tests/test-data/headers/`, stored as a downloaded copy, so finding its
parent and reading its calendar make no request. Its control has no recording of its
own, so its downloaded copy holds the same bytes. Only the control's time axis is read
from it (TaiESM1's `piControl` counts days in the same `noleap` calendar), and its range
comes from its own filename, which is what the tests vary.

The search is the one step left out: the datasets are stored as a search would have
stored them, and a searcher which finds nothing stands in for ESGF when the parent is
looked for, which it does not need to be, being stored already.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import httpx
import pytest
from sqlmodel import Session
from tests.conftest import HEADER_TEST_DATA, recorded_pieces

from esmporium.datasets import (
    AccessService,
    ContainerFormat,
    InformationSource,
    TimeAxis,
    TimeDelta,
    TimeStep,
    TimeUnits,
)
from esmporium.db import (
    DataAccess,
    DatabaseCatalogue,
    DataNode,
    Dataset,
    DatasetParentLink,
    DatasetVersion,
    DatasetVersionParentInfo,
    DatasetVersionTimeAxis,
    Download,
    DownloadStatus,
    File,
    ParentResolution,
    ParentVersionChoice,
    build_header_facts_provider,
    enrich_by_id,
    find_parents_by_id,
    plan_enrichment,
    sources_for,
)
from esmporium.db.migrate import upgrade_to_head
from esmporium.db.results_to_database import flushed_id
from esmporium.query import Query
from esmporium.requirements import (
    Ancestors,
    Covers,
    EnrichmentInput,
    ExplanationStatusNotOk,
    InMemoryCatalogue,
    MissingTimeFact,
    Requirement,
    leaf,
    requirement,
    solve,
)

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy import Engine

pytestmark = pytest.mark.usefixtures("needs_cftime")

RECORDING = "cmip6-netcdf4-time-bounds"
"""The child's file: TaiESM1 `abrupt-4xCO2`, 0001-01 to 0150-12, `noleap`"""

NODE = "esgf.example.org"
"""A data node nothing here asks, because every file has a downloaded copy"""

FACETS = {
    "project": "CMIP6",
    "model": "TaiESM1",
    "institution": "AS-RCEC",
    "variant_label": "r1i1p1f1",
    "variable": "tas",
    "reporting_interval": "mon",
    "grid_label": "gn",
    "processing_id": "Amon",
}
"""What the two datasets share, as the recorded file's header says"""

CONTROL_COVERS_THE_CHILD = "tas_Amon_TaiESM1_piControl_r1i1p1f1_gn_020101-220012.nc"
"""
A control reaching well past where the child ends on its axis

The child branched at 1901-01-01 of its control (`branch_time_in_parent` 438000 days
since 0701-01-01) and runs 150 years, so it ends at 2051-01-01 on the control's axis.
"""

CONTROL_STOPS_SHORT = "tas_Amon_TaiESM1_piControl_r1i1p1f1_gn_020101-200012.nc"
"""A control which stops at 2001-01-01, fifty years before the child ends"""

NO_PAD = (TimeDelta(0, TimeStep.YEARS), TimeDelta(0, TimeStep.YEARS))


def refusing() -> httpx.Client:
    """A client which fails the test if anything is fetched"""

    def refuse(request: httpx.Request) -> httpx.Response:
        msg = f"nothing should have been fetched, but {request.url} was"
        raise AssertionError(msg)

    return httpx.Client(transport=httpx.MockTransport(refuse))


def no_search(session, item) -> None:
    """Stand in for a search, which finds nothing: the parent is stored already"""


def recording_as_a_file(directory: Path) -> tuple[Path, str, int]:
    """Write the recording out as a sparse file of the real file's size"""
    pieces, size = recorded_pieces(RECORDING)
    manifest = json.loads((HEADER_TEST_DATA / f"{RECORDING}.json").read_text())
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / manifest["file"]
    with path.open("wb") as out:
        for offset, piece in pieces.items():
            out.seek(offset)
            out.write(piece)
        out.truncate(size)

    return path, manifest["file"], size


def store_version(session: Session, experiment: str) -> int:
    """Store one dataset and one version of it, as a search would have"""
    dataset = Dataset(
        id_project_specific=(
            f"CMIP6.CMIP.AS-RCEC.TaiESM1.{experiment}.r1i1p1f1.Amon.tas.gn"
        ),
        experiment=experiment,
        **FACETS,
    )
    session.add(dataset)
    session.flush()
    version = DatasetVersion(
        dataset_id=flushed_id(dataset),
        version="20200310",
        is_latest=True,
        retracted=False,
    )
    session.add(version)
    session.flush()

    return flushed_id(version)


def store_downloaded_file(
    session: Session, version_id: int, filename: str, path: Path, size: int
) -> None:
    """Store one file of a version, with a route to it and a downloaded copy"""
    each = File(dataset_version_id=version_id, filename=filename, size=size)
    session.add(each)
    session.flush()
    node = session.get(DataNode, 1) or DataNode(data_node=NODE)
    session.add(node)
    session.flush()
    session.add(
        DataAccess(
            dataset_version_id=version_id,
            file_id=flushed_id(each),
            data_node_id=flushed_id(node),
            service=AccessService.HTTPS,
            container_format=ContainerFormat.NETCDF,
            url=f"https://{NODE}/thredds/fileServer/{filename}",
            raw_json="{}",
        )
    )
    session.add(
        Download(file_id=flushed_id(each), status=DownloadStatus.DONE, path=str(path))
    )
    session.flush()


@pytest.fixture
def migrated(engine) -> Engine:
    """A migrated, file-backed database, which is what a real caller has"""
    upgrade_to_head(engine)

    return engine


@pytest.fixture
def stored(migrated, tmp_path):
    """
    Get a factory storing the child and a control whose file is named `control_file`

    Gives back the engine, the child's version id and the control's.
    """

    def factory(control_file: str) -> tuple[Engine, int, int]:
        child_path, child_file, size = recording_as_a_file(tmp_path / "child")
        control_path, _, _ = recording_as_a_file(tmp_path / "control")
        with Session(migrated) as session:
            child = store_version(session, "abrupt-4xCO2")
            control = store_version(session, "piControl")
            store_downloaded_file(session, child, child_file, child_path, size)
            store_downloaded_file(session, control, control_file, control_path, size)
            session.commit()

        return migrated, child, control

    return factory


def control_covers() -> Requirement:
    """The control has to cover every year of the forced run, and nothing more"""
    return requirement(
        name="tcr-control-covers",
        tree=leaf(
            Query(
                project="CMIP6",
                experiment="abrupt-4xCO2",
                variable="tas",
                reporting_interval="mon",
            ),
            "tas",
        )
        .with_lineage(Ancestors(until=Query(experiment="piControl"), role="control"))
        .with_constraints(Covers(role="control", mode="containment", pad=NO_PAD)),
        group_by=("model", "variant_label"),
    )


def statuses(result) -> dict[str, list[ExplanationStatusNotOk | str]]:
    """Get which mapping each group of a solve landed in, and why"""
    return {
        "satisfied": ["satisfied" for _ in result.satisfied],
        "unsatisfied": [each.status for each in result.unsatisfied.values()],
        "couldnt_answer": [each.status for each in result.couldnt_answer.values()],
    }


def run_the_loop(engine: Engine, child: int) -> list:
    """
    Solve, and do what each answer asks, until it stops asking

    Returns every solve's result, in order.
    """
    catalogue = DatabaseCatalogue(engine)
    results = [solve(control_covers(), catalogue)]
    for _ in range(5):
        result = results[-1]
        if result.find_parents_by_id_inputs:
            with Session(engine) as session:
                find_parents_by_id(
                    session,
                    result.find_parents_by_id_inputs,
                    until_experiment=("piControl",),
                    check_until_exists=False,
                    searcher=no_search,
                    facts_provider=build_header_facts_provider(
                        client=refusing(), record_health=False
                    ),
                )
                session.commit()
        elif result.enrich_by_id_inputs:
            with Session(engine) as session:
                enrich_by_id(
                    session,
                    result.enrich_by_id_inputs,
                    client=refusing(),
                    record_health=False,
                )
        else:
            return results

        results.append(solve(control_covers(), catalogue))

    msg = f"the loop did not settle: {[statuses(each) for each in results]}"
    raise AssertionError(msg)


def test_a_control_which_covers_the_run_is_found_to(stored):
    engine, child, _ = stored(CONTROL_COVERS_THE_CHILD)

    first, *between, last = run_the_loop(engine, child)

    assert statuses(first)["couldnt_answer"] == [
        ExplanationStatusNotOk.NEEDS_FIND_PARENTS
    ]
    assert first.find_parents_by_id_inputs == (child,)
    # Every answer between was "not yet", never "no": an unenriched dataset is not one
    # with no data.
    assert all(
        statuses(each)["couldnt_answer"] and not each.unsatisfied for each in between
    )
    assert ExplanationStatusNotOk.NEEDS_ENRICHMENT in {
        status for each in between for status in statuses(each)["couldnt_answer"]
    }
    assert len(last.satisfied) == 1
    (solution,) = last.satisfied.values()
    assert any("come from filenames only" in note for note in solution.notes)


def test_a_control_which_stops_short_is_found_not_to(stored):
    engine, child, _ = stored(CONTROL_STOPS_SHORT)

    *_, last = run_the_loop(engine, child)

    (group,) = last.unsatisfied.values()
    assert "needs [" in group.explanation.render()


def test_the_first_enrichment_asks_for_both_ranges(stored):
    # The ranges come first and cost nothing; the branch point needs both runs' axes
    # and is asked for once the ranges are recorded.
    engine, child, control = stored(CONTROL_COVERS_THE_CHILD)

    results = run_the_loop(engine, child)
    first_enrichment = next(each for each in results if each.enrich_by_id_inputs)

    assert set(first_enrichment.enrich_by_id_inputs) == {
        EnrichmentInput(child, MissingTimeFact.TIME_RANGE),
        EnrichmentInput(control, MissingTimeFact.TIME_RANGE),
    }


def test_once_answered_there_is_nothing_left_to_enrich(stored):
    engine, child, _ = stored(CONTROL_COVERS_THE_CHILD)
    results = run_the_loop(engine, child)
    asked = [input_ for each in results for input_ in each.enrich_by_id_inputs]

    with Session(engine) as session:
        assert plan_enrichment(session, sources_for(asked, None)) == {}


def test_reading_the_time_bounds_adds_rows_and_keeps_the_answer(stored):
    """
    Asking for a more trusted source adds to what is recorded, and checks it

    The child's range now comes off its time bounds, so only the control's still rests
    on its filename, and the answer says so.
    """
    engine, child, control = stored(CONTROL_COVERS_THE_CHILD)
    *_, before = run_the_loop(engine, child)

    with Session(engine) as session:
        enrich_by_id(
            session,
            [child],
            sources={InformationSource.VARIABLE_VALUES},
            client=refusing(),
            record_health=False,
        )

    after = solve(control_covers(), DatabaseCatalogue(engine))

    (noted_before,) = (each.notes for each in before.satisfied.values())
    (noted_after,) = (each.notes for each in after.satisfied.values())
    assert any(
        f"The ranges of #{child} and #{control} come from filenames only" in note
        for note in noted_before
    )
    assert any(
        f"The range of #{control} comes from filenames only" in note
        for note in noted_after
    )


@pytest.mark.parametrize(
    "control_file", [CONTROL_COVERS_THE_CHILD, CONTROL_STOPS_SHORT]
)
def test_the_database_and_the_in_memory_catalogue_agree(stored, control_file):
    """
    The same facts, held in memory, give the same answer

    `InMemoryCatalogue` is what every `Covers` unit test runs against, so this is what
    makes those tests say something about the database.
    """
    engine, child, _ = stored(control_file)
    *_, from_the_database = run_the_loop(engine, child)

    catalogue = DatabaseCatalogue(engine)
    (entry,) = catalogue.find(Query(experiment="abrupt-4xCO2"), needs_time_info=True)
    lookup = catalogue.parent_of(entry, needs_time_info=True)
    parent = lookup.parent
    assert parent is not None
    in_memory = InMemoryCatalogue(
        entries=(entry, parent),
        parents={entry.id: parent.id, parent.id: None},
        time_ranges={each.id: each.recorded_time_ranges() for each in (entry, parent)},
        branch_points={entry.id: lookup.branch_points or ()},
    )

    from_memory = solve(control_covers(), in_memory)

    assert statuses(from_memory) == statuses(from_the_database)
    assert [each.notes for each in from_memory.satisfied.values()] == [
        each.notes for each in from_the_database.satisfied.values()
    ]


def store_yearly(session: Session, experiment: str, filename: str) -> int:
    """
    Store a yearly version with one file, and the time axis a header read records

    The axis is stored as a header read would have recorded it, which is what the
    loop this guards against turned on: the solve asked for the calendar, got it, and
    could still place nothing.
    """
    dataset = Dataset(
        id_project_specific=f"CMIP6.AS-RCEC.TaiESM1.{experiment}.r1i1p1f1.Eyr.cVeg.gn",
        experiment=experiment,
        **{
            **FACETS,
            "variable": "cVeg",
            "reporting_interval": "yr",
            "processing_id": "Eyr",
        },
    )
    session.add(dataset)
    session.flush()
    version = DatasetVersion(
        dataset_id=flushed_id(dataset),
        version="20200310",
        is_latest=True,
        retracted=False,
    )
    session.add(version)
    session.flush()
    session.add(File(dataset_version_id=flushed_id(version), filename=filename, size=1))
    session.add(
        DatasetVersionTimeAxis.from_time_axis(
            TimeAxis(TimeUnits(TimeStep.DAYS, "1850-01-01"), "noleap"),
            dataset_version_id=flushed_id(version),
            source=InformationSource.VARIABLE_ATTRIBUTES,
        )
    )
    session.flush()

    return flushed_id(version)


def test_months_of_padding_on_yearly_data_asks_for_something_new_each_time(migrated):
    """
    The solve and the enricher cannot go round in a circle on yearly data

    Six months does not fit on a count of years. Before `wanted`, the solve asked for
    the calendar, which was recorded already, so the enricher planned nothing and the
    next solve asked for it again, for ever. Now the second solve asks for the time
    bounds, which give a dated range, and the enricher has them to read.
    """
    with Session(migrated) as session:
        child = store_yearly(
            session, "1pctCO2", "cVeg_Eyr_TaiESM1_1pctCO2_r1i1p1f1_gn_1850-1999.nc"
        )
        control = store_yearly(
            session, "piControl", "cVeg_Eyr_TaiESM1_piControl_r1i1p1f1_gn_1850-2349.nc"
        )
        info = DatasetVersionParentInfo(
            dataset_version_id=child,
            source=InformationSource.GLOBAL_ATTRIBUTES,
            resolution=ParentResolution.RESOLVED,
            parent_time_units="days since 1850-01-01",
            branch_time_in_parent=36500.0,
            branch_time_in_child=0.0,
        )
        session.add(info)
        session.flush()
        session.add(
            DatasetParentLink(
                parent_info_id=flushed_id(info),
                child_dataset_version_id=child,
                parent_dataset_id=session.get(DatasetVersion, control).dataset_id,
                parent_dataset_version_id=control,
                version_choice=ParentVersionChoice.ONLY_VERSION,
            )
        )
        session.commit()

    six_months_before = requirement(
        name="yearly-six-months",
        tree=leaf(Query(experiment="1pctCO2", variable="cVeg"), "veg")
        .with_lineage(Ancestors(until=Query(experiment="piControl"), role="control"))
        .with_constraints(
            Covers(
                role="control",
                mode="containment",
                pad=(TimeDelta(6, TimeStep.MONTHS), TimeDelta(0, TimeStep.YEARS)),
            )
        ),
        group_by=("model", "variant_label"),
    )
    catalogue = DatabaseCatalogue(migrated)

    first = solve(six_months_before, catalogue)
    with Session(migrated) as session:
        enrich_by_id(
            session, first.enrich_by_id_inputs, client=refusing(), record_health=False
        )
    second = solve(six_months_before, catalogue)

    assert {each.missing for each in first.enrich_by_id_inputs} == {
        MissingTimeFact.TIME_RANGE
    }
    assert set(second.enrich_by_id_inputs) == {
        EnrichmentInput(child, MissingTimeFact.TIME_BOUNDS),
        EnrichmentInput(control, MissingTimeFact.TIME_BOUNDS),
    }
    with Session(migrated) as session:
        planned = plan_enrichment(
            session, sources_for(second.enrich_by_id_inputs, None)
        )
    assert planned == {
        child: frozenset({InformationSource.VARIABLE_VALUES}),
        control: frozenset({InformationSource.VARIABLE_VALUES}),
    }
