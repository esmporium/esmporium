"""
A runnable example of the whole loop `Covers` needs, against live ESGF

```text
search
  └► solve ─► NEEDS_FIND_PARENTS ─► find_parents_by_id(result.find_parents_by_id_inputs)
     solve ─► NEEDS_ENRICHMENT   ─► enrich_by_id(result.enrich_by_id_inputs)
     solve ─► satisfied / unsatisfied
```

The question is the one an anomaly from the control needs answered: does the
`piControl` a `1pctCO2` run branched from cover every year of it? Nothing in ESGF's
search index can answer that, because it does not publish where a run branched or,
reliably, what years a dataset holds. So each solve says what it is missing, the step
which records it is run, and the solve is run again, until it answers. Each stage is
printed, so you can watch the answer go from "not yet" to "yes" (or "no") and see what
each step had to fetch.

Then, with `--values`, a second pass reads every file's first and last time bounds
(`sources={InformationSource.VARIABLE_VALUES}`), which checks the filename-based
ranges the first pass rested on. The answer should not change; its note about resting
on filenames should go.

The default model, ACCESS-CM2, publishes one `tas` file for each experiment, so the
whole run reads two headers. Pass `--model` for another.
"""

from __future__ import annotations

import argparse
import logging
import tempfile
import warnings
from pathlib import Path

from sqlmodel import Session, create_engine, select

from esmporium.datasets import InformationSource, TimeDelta, TimeStep
from esmporium.db import (
    DatabaseCatalogue,
    DatasetVersion,
    build_header_facts_provider,
    build_parent_searcher_with_file_access,
    build_result_processor_with_file_access,
    configure_sqlite_for_concurrency,
    enrich_by_id,
    find_parents_by_id,
)
from esmporium.db.migrate import upgrade_to_head
from esmporium.db.schema import Dataset, DatasetVersionTimeRange
from esmporium.query import Query, QueryCMIP6
from esmporium.requirements import (
    Ancestors,
    Covers,
    Requirement,
    SolveResult,
    leaf,
    requirement,
    solve,
)
from esmporium.search import search_single_project

MAX_ROUNDS = 6
"""How many solves to allow before giving up, well above the four the loop takes"""


def control_covers(model: str) -> Requirement:
    """
    Get the requirement: the control covers every year of the `1pctCO2` run

    Twenty years either side would be nicer, which is what `ideal_pad` says: not
    having it is `Degraded`, a note on a satisfied group, rather than a failure.
    """
    return requirement(
        name="tcr-control-covers",
        tree=leaf(
            QueryCMIP6(
                experiment_id="1pctCO2",
                variable_id="tas",
                table_id="Amon",
                variant_label="r1i1p1f1",
                source_id=model,
            ),
            "tas",
        )
        .with_lineage(Ancestors(until=Query(experiment="piControl"), role="control"))
        .with_constraints(
            Covers(
                role="control",
                mode="containment",
                pad=(TimeDelta(0, TimeStep.YEARS), TimeDelta(0, TimeStep.YEARS)),
                ideal_pad=(
                    TimeDelta(20, TimeStep.YEARS),
                    TimeDelta(20, TimeStep.YEARS),
                ),
            )
        ),
        group_by=("model", "variant_label"),
    )


def heading(text: str) -> None:
    """
    Print a section heading

    Parameters
    ----------
    text
        The heading
    """
    print(f"\n{text}")
    print("-" * len(text))


def show(result: SolveResult) -> None:
    """
    Print one solve: where the group landed, and the solver's own explanation

    Parameters
    ----------
    result
        The solve
    """
    print(
        f"satisfied: {len(result.satisfied)}   unsatisfied: {len(result.unsatisfied)}"
        f"   ambiguous: {len(result.ambiguous)}"
        f"   couldnt_answer: {len(result.couldnt_answer)}"
    )
    for group in result.couldnt_answer.values():
        print(f"  couldn't answer, because: {group.status.value}")
    print()
    print(result.explain())
    for solution in result.satisfied.values():
        for note in solution.notes:
            print(f"  note: {note}")


def show_ranges(engine) -> None:
    """
    Print every time range recorded, per version and source

    Parameters
    ----------
    engine
        The database
    """
    with Session(engine) as session:
        rows = session.exec(
            select(Dataset.experiment, DatasetVersionTimeRange)
            .join(
                DatasetVersion,
                DatasetVersion.id == DatasetVersionTimeRange.dataset_version_id,
            )
            .join(Dataset, Dataset.id == DatasetVersion.dataset_id)
            .order_by(DatasetVersionTimeRange.dataset_version_id)
        ).all()
        for experiment, row in rows:
            held = (
                f"[{row.start}, {row.end_exclusive}) {row.units}"
                + (f" ({row.calendar})" if row.calendar else "")
                if row.start is not None
                else "no range"
            )
            contiguous = (
                "" if row.is_contiguous is None else f" contiguous={row.is_contiguous}"
            )
            print(
                f"  #{row.dataset_version_id} {experiment:<10} {row.source:<16} "
                f"{row.status:<10} {held}{contiguous}"
            )


def run_the_loop(engine, model: str) -> list[SolveResult]:
    """
    Solve, run whatever step the answer asks for, and solve again, until it answers

    Parameters
    ----------
    engine
        The database, already holding the search's results

    model
        The model being asked about

    Returns
    -------
    :
        Every solve, in order
    """
    catalogue = DatabaseCatalogue(engine)
    results: list[SolveResult] = []
    for round_ in range(1, MAX_ROUNDS + 1):
        heading(f"solve {round_}")
        result = solve(control_covers(model), catalogue)
        results.append(result)
        show(result)

        if result.find_parents_by_id_inputs:
            heading(f"find_parents_by_id{result.find_parents_by_id_inputs}")
            with Session(engine) as session:
                walk = find_parents_by_id(
                    session,
                    result.find_parents_by_id_inputs,
                    until_experiment=("piControl",),
                    searcher=build_parent_searcher_with_file_access(),
                    facts_provider=build_header_facts_provider(),
                    check_until_exists=False,
                )
                session.commit()
            print(f"{len(walk.linked)} link(s), {len(walk.searched)} parent search(es)")
            continue

        if result.enrich_by_id_inputs:
            asked = ", ".join(
                f"#{each.dataset_version_id} {each.missing.value}"
                for each in result.enrich_by_id_inputs
            )
            heading(f"enrich_by_id({asked})")
            with Session(engine) as session:
                report = enrich_by_id(session, result.enrich_by_id_inputs)
            print(f"rows written: {dict(report.rows_written)}")
            for each in report.cannot_enrich:
                print(f"  could not enrich: {each}")
            for each in report.disagreements:
                print(f"  sources disagree: {each}")
            show_ranges(engine)
            continue

        return results

    msg = f"the loop did not settle within {MAX_ROUNDS} solves"
    raise RuntimeError(msg)


def main() -> None:
    """Run the demo"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model", default="ACCESS-CM2", help="the CMIP6 model to ask about"
    )
    parser.add_argument(
        "--values",
        action="store_true",
        help="then read every file's first and last time bounds, and solve again",
    )
    parser.add_argument(
        "--verbose", action="store_true", help="show every request at DEBUG"
    )
    arguments = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if arguments.verbose else logging.WARNING,
        format="%(levelname)-7s %(name)s: %(message)s",
    )
    for noisy in ("httpx", "httpcore", "alembic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    root = Path(tempfile.mkdtemp(prefix="esmporium-covers-"))
    engine = configure_sqlite_for_concurrency(
        create_engine(f"sqlite:///{root / 'esmporium.db'}")
    )
    upgrade_to_head(engine)
    print(f"database: {root / 'esmporium.db'}")

    heading(f"search: CMIP6 {arguments.model} 1pctCO2 tas")
    with Session(engine) as session, warnings.catch_warnings():
        warnings.simplefilter("ignore")
        search_single_project(
            control_covers(arguments.model).tree.query,
            # With file access, because a header can only be read from a file we
            # know the URL of, and a Solr dataset document carries none.
            processor=build_result_processor_with_file_access(session),
            warn_on_pagination=False,
        )
        session.commit()
    show_ranges(engine)

    results = run_the_loop(engine, arguments.model)

    if not arguments.values:
        return

    # The versions the solves asked about, which are the two runs. The parent search
    # stores every frequency of the control it finds, and reading the time bounds of a
    # daily control would cost a request or two per file for nothing.
    ids = sorted(
        {
            each.dataset_version_id
            for result in results
            for each in result.enrich_by_id_inputs
        }
    )
    heading(f"enrich_by_id({ids}, sources={{VARIABLE_VALUES}})")
    with Session(engine) as session:
        report = enrich_by_id(session, ids, sources={InformationSource.VARIABLE_VALUES})
    print(f"rows written: {dict(report.rows_written)}")
    for each in report.cannot_enrich:
        print(f"  could not enrich: {each}")
    for each in report.disagreements:
        print(f"  sources disagree: {each}")
    show_ranges(engine)

    heading("solve, against the time bounds")
    show(solve(control_covers(arguments.model), DatabaseCatalogue(engine)))


if __name__ == "__main__":
    main()
