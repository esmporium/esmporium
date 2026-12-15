"""
`Covers` solved against live ESGF, from search through to an answer

The live version of `test_covers_against_database.py`: the same loop, with the search,
the parent search and the header reads all real.

```text
search
  └► solve ─► NEEDS_FIND_PARENTS ─► find_parents_by_id(result.find_parents_by_id_inputs)
     solve ─► NEEDS_ENRICHMENT   ─► enrich_by_id(result.enrich_by_id_inputs)
     solve ─► satisfied / unsatisfied
```

ACCESS-CM2, because on 2026-12-11 it published one `tas` `Amon` file for each of
`1pctCO2` and `piControl` (both on CEDA), so the whole loop reads two headers: the
cheapest real case there is. The assertions are about the loop rather than about
ACCESS-CM2's data: that it reaches an answer, that nothing before the answer was
reported as "no", and that reading the time bounds does not change the answer.
"""

from __future__ import annotations

import re
import warnings

import httpx
import pytest
from sqlmodel import Session, select

from esmporium.datasets import InformationSource, TimeDelta, TimeStep
from esmporium.db import (
    DatabaseCatalogue,
    DatasetVersion,
    build_header_facts_provider,
    build_parent_searcher_with_file_access,
    build_result_processor_with_file_access,
    enrich_by_id,
    find_parents_by_id,
)
from esmporium.db.migrate import upgrade_to_head
from esmporium.db.schema import DatasetVersionTimeRange
from esmporium.query import Query, QueryCMIP6
from esmporium.requirements import (
    Ancestors,
    Covers,
    ExplanationStatusNotOk,
    Requirement,
    leaf,
    requirement,
    solve,
)
from esmporium.search import NoFacadeAnsweredError, search_single_project

pytestmark = [pytest.mark.end_to_end_live, pytest.mark.usefixtures("needs_cftime")]

MODEL = "ACCESS-CM2"
"""One `tas` file per experiment, so the loop reads two headers"""

TIMEOUT = 120.0
"""How long to wait for a node, in seconds"""

MAX_ROUNDS = 6
"""How many solves to allow, well above the four the loop takes"""


def control_covers() -> Requirement:
    """The control has to cover every year of the `1pctCO2` run"""
    return requirement(
        name="tcr-control-covers-live",
        tree=leaf(
            QueryCMIP6(
                experiment_id="1pctCO2",
                variable_id="tas",
                table_id="Amon",
                variant_label="r1i1p1f1",
                source_id=MODEL,
            ),
            "tas",
        )
        .with_lineage(Ancestors(until=Query(experiment="piControl"), role="control"))
        .with_constraints(
            Covers(
                role="control",
                mode="containment",
                pad=(TimeDelta(0, TimeStep.YEARS), TimeDelta(0, TimeStep.YEARS)),
            )
        ),
        group_by=("model", "variant_label"),
    )


def verdict(result) -> str:
    """Get which mapping the one group landed in"""
    for name in ("satisfied", "unsatisfied", "ambiguous", "couldnt_answer"):
        if getattr(result, name):
            return name

    return "no group"


@pytest.fixture
def searched(engine, client):
    """Search for the `1pctCO2` run, with its files, or skip if no node answers"""
    upgrade_to_head(engine)
    with Session(engine) as session, warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            search_single_project(
                control_covers().tree.query,
                processor=build_result_processor_with_file_access(
                    session, client=client
                ),
                client=client,
                warn_on_pagination=False,
            )
        except NoFacadeAnsweredError:
            pytest.skip("no search node answered, so they are down or unwell")
        session.commit()

    with Session(engine) as session:
        if not session.exec(select(DatasetVersion)).all():
            pytest.fail(
                f"every node answered and none returned {MODEL} 1pctCO2 tas: either "
                "the query is wrong or the data was withdrawn, and both are worth "
                "knowing",
                pytrace=False,
            )

    return engine


@pytest.fixture
def client():
    """One client for every request, so a slow node gets the same patience"""
    with httpx.Client(follow_redirects=True, timeout=TIMEOUT) as each:
        yield each


def run_the_loop(engine, client) -> list:
    """
    Solve, run whatever step the answer asks for, and solve again

    Skips when an enrichment wrote nothing at all, which is a data node not answering
    rather than anything about the loop.
    """
    catalogue = DatabaseCatalogue(engine)
    results = [solve(control_covers(), catalogue)]
    for _ in range(MAX_ROUNDS):
        result = results[-1]
        if result.find_parents_by_id_inputs:
            with Session(engine) as session:
                find_parents_by_id(
                    session,
                    result.find_parents_by_id_inputs,
                    until_experiment=("piControl",),
                    searcher=build_parent_searcher_with_file_access(client=client),
                    facts_provider=build_header_facts_provider(client=client),
                    check_until_exists=False,
                )
                session.commit()
        elif result.enrich_by_id_inputs:
            with Session(engine) as session:
                report = enrich_by_id(
                    session, result.enrich_by_id_inputs, client=client
                )
            if not any(report.rows_written.values()):
                pytest.skip(
                    "enriching wrote nothing, so a data node did not answer: "
                    f"{report.cannot_enrich}"
                )
        else:
            return results

        results.append(solve(control_covers(), catalogue))

    pytest.fail(
        f"the loop did not settle: {[verdict(each) for each in results]}",
        pytrace=False,
    )


def test_the_loop_reaches_an_answer_live(searched, client):
    results = run_the_loop(searched, client)

    first, *between, last = results
    statuses = [
        group.status for each in results for group in each.couldnt_answer.values()
    ]
    assert first.find_parents_by_id_inputs, (
        "the parent was found before anything looked"
    )
    assert ExplanationStatusNotOk.NEEDS_ENRICHMENT in statuses
    # Nothing before the answer was a "no": an unenriched run is not one with no data.
    assert all(verdict(each) == "couldnt_answer" for each in (first, *between))
    assert verdict(last) in ("satisfied", "unsatisfied"), last.explain()


def test_reading_the_time_bounds_keeps_the_answer_live(searched, client):
    results = run_the_loop(searched, client)
    before = results[-1]
    # The two runs, which are what the solves asked about. The parent search stores
    # every frequency of the control it finds, and reading the bounds of those would
    # cost requests and say nothing here.
    ids = sorted(
        {
            each.dataset_version_id
            for result in results
            for each in result.enrich_by_id_inputs
        }
    )

    with Session(searched) as session:
        report = enrich_by_id(
            session, ids, sources={InformationSource.VARIABLE_VALUES}, client=client
        )
        from_values = session.exec(
            select(DatasetVersionTimeRange).where(
                DatasetVersionTimeRange.source == InformationSource.VARIABLE_VALUES
            )
        ).all()
    if not from_values:
        pytest.skip(f"no time bounds could be read: {report.cannot_enrich}")

    after = solve(control_covers(), DatabaseCatalogue(searched))

    assert verdict(after) == verdict(before), after.explain()
    # A version whose bounds were read no longer rests on its filenames. One whose were
    # not still does, and says so: a large file can put its last bounds further in
    # than a read's request budget reaches.
    read = {row.dataset_version_id for row in from_values}
    for solution in after.satisfied.values():
        resting = {
            int(number)
            for note in solution.notes
            for named in re.findall(r"The ranges? of (.*?) comes? from filenames", note)
            for number in re.findall(r"#(\d+)", named)
        }
        assert not resting & read, solution.notes
