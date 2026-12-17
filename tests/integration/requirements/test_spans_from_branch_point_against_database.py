"""
`SpansFromBranchPoint` solved against a migrated database, with no parent ever found

The point of these tests: the run says where it branched, so the check needs its own
header and nothing else. The loop is solve, `enrich_by_id`, solve, and
`find_parents_by_id` is never run.

The run is the recorded TaiESM1 `abrupt-4xCO2` `tas` file (0001-01 to 0150-12,
`noleap`), stored as a downloaded copy so nothing is fetched.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from sqlmodel import Session
from tests.integration.requirements.test_covers_against_database import (
    recording_as_a_file,
    refusing,
    store_downloaded_file,
    store_version,
)

from esmporium.datasets import InformationSource, TimeDelta, TimeStep
from esmporium.db import DatabaseCatalogue, ParentSimulation, enrich_by_id
from esmporium.db.migrate import upgrade_to_head
from esmporium.fixes import ParentFix, parent_fixes_from_mapping
from esmporium.query import Query
from esmporium.requirements import (
    EnrichmentInput,
    MissingTimeFact,
    Requirement,
    SpansFromBranchPoint,
    leaf,
    requirement,
    solve,
)
from esmporium.search import ParentInfo

if TYPE_CHECKING:
    from sqlalchemy import Engine

pytestmark = pytest.mark.usefixtures("needs_cftime")


def first_years(years: int) -> Requirement:
    """The run has to hold its first `years` years after its branch"""
    return requirement(
        name="gregory",
        tree=leaf(
            Query(
                project="CMIP6",
                experiment="abrupt-4xCO2",
                variable="tas",
                reporting_interval="mon",
            ),
            "tas",
        ).with_constraints(
            SpansFromBranchPoint(role="self", at_least=TimeDelta(years, TimeStep.YEARS))
        ),
        group_by=("model", "variant_label"),
    )


@pytest.fixture
def stored_run(engine, tmp_path) -> tuple[Engine, int]:
    """Store the run alone: no parent, no control, no link"""
    upgrade_to_head(engine)
    path, filename, size = recording_as_a_file(tmp_path / "run")
    with Session(engine) as session:
        run = store_version(session, "abrupt-4xCO2")
        store_downloaded_file(session, run, filename, path, size)
        session.commit()

    return engine, run


def loop(engine: Engine, wanted: Requirement, sources=None) -> list:
    """Solve and enrich until nothing more is asked; never find parents"""
    catalogue = DatabaseCatalogue(engine)
    results = [solve(wanted, catalogue)]
    for _ in range(5):
        result = results[-1]
        assert not result.find_parents_by_id_inputs
        if not result.enrich_by_id_inputs:
            return results

        with Session(engine) as session:
            enrich_by_id(
                session,
                result.enrich_by_id_inputs,
                client=refusing(),
                record_health=False,
                **({} if sources is None else {"sources": sources}),
            )
        results.append(solve(wanted, catalogue))

    msg = "the loop did not settle"
    raise AssertionError(msg)


def test_the_run_is_judged_from_its_own_header(stored_run):
    engine, run = stored_run

    first, *_, last = loop(engine, first_years(150))

    assert first.enrich_by_id_inputs == (
        EnrichmentInput(dataset_version_id=run, missing=MissingTimeFact.TIME_RANGE),
    )
    assert len(last.satisfied) == 1, last.explain()


def test_a_run_too_short_from_its_branch_fails(stored_run):
    engine, _ = stored_run

    *_, last = loop(engine, first_years(151))

    assert len(last.unsatisfied) == 1
    assert "shorter than the 151 years from its branch required" in last.explain()


def test_with_time_bounds_read_the_start_is_compared_exactly(stored_run):
    engine, run = stored_run
    with Session(engine) as session:
        enrich_by_id(
            session,
            (
                EnrichmentInput(
                    dataset_version_id=run, missing=MissingTimeFact.TIME_BOUNDS
                ),
            ),
            client=refusing(),
            record_health=False,
            sources={
                InformationSource.FILENAME,
                InformationSource.GLOBAL_ATTRIBUTES,
                InformationSource.VARIABLE_ATTRIBUTES,
                InformationSource.VARIABLE_VALUES,
            },
        )

    *_, last = loop(engine, first_years(150))

    assert len(last.satisfied) == 1, last.explain()
    (solution,) = last.satisfied.values()
    assert not any("to the month" in note for note in solution.notes)


def test_a_parent_fix_reaches_the_check_through_enrichment(stored_run):
    # TaiESM1's data starts at its published branch. A fix moving the branch a year
    # later than that is applied by `enrich_by_id`, with no parent ever found, and the
    # run is then found to start a year before its branch.
    engine, _ = stored_run
    simulation = ParentSimulation(
        project="CMIP6",
        model="TaiESM1",
        experiment="abrupt-4xCO2",
        variant_label="r1i1p1f1",
    )
    fixes = parent_fixes_from_mapping(
        {
            simulation: ParentFix(
                info=ParentInfo(
                    parent_project="CMIP6",
                    parent_activity="CMIP",
                    parent_model="TaiESM1",
                    parent_experiment="piControl",
                    parent_variant_label="r1i1p1f1",
                    parent_time_units="days since 0001-01-01",
                    branch_time_in_child=365.0,
                ),
                reason="a test moving the branch",
                evidence="none: this is a test",
            )
        }
    )
    catalogue = DatabaseCatalogue(engine)
    wanted = first_years(100)
    for _ in range(5):
        result = solve(wanted, catalogue)
        if not result.enrich_by_id_inputs:
            break
        with Session(engine) as session:
            enrich_by_id(
                session,
                result.enrich_by_id_inputs,
                client=refusing(),
                record_health=False,
                parent_fixes=fixes,
            )

    assert len(result.unsatisfied) == 1
    assert "before it" in result.explain()
