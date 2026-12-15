"""
`SameTimeRange` and scopes, solved against `DatabaseCatalogue`

The solver tests answer from an in-memory catalogue. These store the same kind of
datasets and time ranges as rows, the way a search and `enrich_by_id` would have, so
that the roles a scope prefixes and the ranges `SameTimeRange` compares are known to
come back the same way from a database.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from esmporium.datasets import (
    InformationSource,
    SourcedTimeRange,
    TimeAxis,
    TimeRange,
    TimeStep,
    TimeUnits,
    VersionTimeRange,
)
from esmporium.db import DatabaseCatalogue, Dataset, DatasetVersion
from esmporium.db.results_to_database import flushed_id
from esmporium.db.schema import DatasetVersionTimeRange
from esmporium.query import Query
from esmporium.requirements import (
    EnrichmentInput,
    ExplanationStatusNotOk,
    MissingTimeFact,
    SameTimeRange,
    all_of,
    leaf,
    optional,
    requirement,
    scope,
    solve,
)

YEARS = TimeAxis(TimeUnits(TimeStep.YEARS))
"""The axis every range here is recorded on, so the numbers read as years"""

TAS_AND_RLUT = SameTimeRange(roles=("tas", "rlut"))
"""What each scope checks"""


def gregory(name: str, experiment: str):
    """Get warming and outgoing longwave from one experiment, in a scope"""
    return scope(
        name,
        all_of(
            leaf(Query(variable="tas"), "tas"),
            leaf(Query(variable="rlut"), "rlut"),
        ).where(Query(experiment=experiment)),
        constraints=[TAS_AND_RLUT],
    )


ECS_LIKE = requirement(
    name="gregory",
    tree=all_of(
        gregory("abrupt4x", "abrupt-4xCO2"),
        optional(gregory("abrupt2x", "abrupt-2xCO2")),
    ),
    group_by=("model", "variant_label"),
)
"""abrupt-4xCO2 required, abrupt-2xCO2 optional, each checked for the same years"""


@pytest.fixture
def store(engine, get_dataset_kwargs):
    """
    Get a factory which stores one dataset version, and its range if one is given

    Returns the version's id, which is what a catalogue entry's `id` is.
    """

    def factory(variable, experiment, years=None):
        with Session(engine) as session:
            dataset = Dataset(
                **get_dataset_kwargs(
                    f"{experiment}.{variable}", variable=variable, experiment=experiment
                )
            )
            session.add(dataset)
            session.flush()
            version = DatasetVersion(
                dataset_id=flushed_id(dataset),
                version="20200101",
                is_latest=True,
                retracted=False,
            )
            session.add(version)
            session.flush()
            version_id = flushed_id(version)

            if years is not None:
                time_range = TimeRange.from_values(*years, YEARS)
                session.add(
                    DatasetVersionTimeRange.from_sourced(
                        SourcedTimeRange(time_range, InformationSource.VARIABLE_VALUES),
                        dataset_version_id=version_id,
                        combined=VersionTimeRange(
                            range=time_range, is_contiguous=True, n_files=1
                        ),
                    )
                )

            session.commit()
            return version_id

    return factory


def test_scopes_and_same_time_range_against_a_database(engine, store):
    tas = store("tas", "abrupt-4xCO2", (1850, 2000))
    rlut = store("rlut", "abrupt-4xCO2", (1850, 1990))
    store("tas", "abrupt-2xCO2", (1850, 2000))
    store("rlut", "abrupt-2xCO2", (1850, 2000))

    result = solve(ECS_LIKE, DatabaseCatalogue(engine))

    (solution,) = result.satisfied.values()
    assert set(solution.roles) == {
        "abrupt4x.tas",
        "abrupt4x.rlut",
        "abrupt2x.tas",
        "abrupt2x.rlut",
    }
    assert solution.notes == (
        "abrupt4x: SameTimeRange: they share only 1850 to 1989: "
        f"tas (#{tas}) 1850 to 1999; rlut (#{rlut}) 1850 to 1989",
    )


def test_an_optional_scope_whose_ranges_do_not_meet_is_absent(engine, store):
    store("tas", "abrupt-4xCO2", (1850, 2000))
    store("rlut", "abrupt-4xCO2", (1850, 2000))
    store("tas", "abrupt-2xCO2", (1850, 1900))
    store("rlut", "abrupt-2xCO2", (1900, 1950))

    result = solve(ECS_LIKE, DatabaseCatalogue(engine))

    (solution,) = result.satisfied.values()
    assert set(solution.roles) == {"abrupt4x.tas", "abrupt4x.rlut"}
    # One note, the absent part's: abrupt-4xCO2's ranges agree, so it adds none.
    (note,) = solution.notes
    assert note.startswith(
        "optional(abrupt2x) absent: abrupt2x: SameTimeRange: no period is in all"
    )


def test_an_unrecorded_range_asks_for_enrichment(engine, store):
    store("tas", "abrupt-4xCO2", (1850, 2000))
    rlut = store("rlut", "abrupt-4xCO2")

    result = solve(ECS_LIKE, DatabaseCatalogue(engine))

    (group,) = result.couldnt_answer.values()
    assert group.status is ExplanationStatusNotOk.NEEDS_ENRICHMENT
    assert result.enrich_by_id_inputs == (
        EnrichmentInput(dataset_version_id=rlut, missing=MissingTimeFact.TIME_RANGE),
    )
