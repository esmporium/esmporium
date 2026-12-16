"""
A runnable example of an ECS requirement, solved against live ESGF

Equilibrium climate sensitivity by Gregory regression: warming and the three
top-of-atmosphere radiation terms, regressed against each other year by year, from
abrupt-4xCO2 and, where a model ran them, abrupt-2xCO2 and abrupt-0p5xCO2.

**Every one of those datasets also needs its piControl**, the run it branched from,
because the warming and the radiation are anomalies from the control. So this
exercises ancestry as well as search: nothing in the search tells us which piControl
an abrupt run came from, so each one's parent is found
(`find_parents_by_id`, which reads it from a file header), the lineage is followed
back to piControl, and the control has to cover the run. A model without its
piControl published, or whose parent cannot be found, is not satisfied.

```text
all_of
 ├── scope "abrupt4x"                SameTimeRange(tas, rsdt, rlut, rsut)
 │     └── tas, rsdt, rlut, rsut     each back to its piControl, which must cover it
 │           └── (lineage)           abrupt4x.control.tas, abrupt4x.control.rsdt, ...
 ├── optional(scope "abrupt2x")      the same shape, left out where it is not met
 └── optional(scope "abrupt0p5x")    likewise
```

Three checks at two levels:

- `Covers`, on every leaf: the piControl each dataset branched from covers the first
  150 years of it, which is what the regression uses, ideally with twenty years to
  spare either side. The dataset has to have those 150 years too;
- `SameTimeRange`, on each scope: the four datasets of one experiment span the same
  years, since the regression uses them together. Overlapping but different is
  `Degraded`, a note naming the years they share;
- `optional`, around the 2x and 0.5x scopes: a scope which is missing a dataset, or
  whose checks fail, is left out rather than failing the model.

The loop is the one `scripts/covers_demo.py` runs for a single dataset:

```text
search(requirement)
  └► solve ─► NEEDS_FIND_PARENTS ─► find_parents_by_id(result.find_parents_by_id_inputs)
     solve ─► NEEDS_ENRICHMENT   ─► enrich_by_id(result.enrich_by_id_inputs)
     solve ─► satisfied / unsatisfied
```

It fetches a good deal more than that script: up to twelve datasets, each with a
control, and a file header read for every branch point. `covers_demo.py` is the quick
check that the loop works; this is the loop on a whole analysis.

The default model, MIROC6, ran all three experiments, so every scope is used and
every `SameTimeRange` is judged; it takes about a minute. Two others show other
outcomes:

- `--model ACCESS-CM2` ran only abrupt-4xCO2, which shows the two optional scopes
  being left out.
- `--model CESM2` is unsatisfied, correctly, measured 2026-12-16 (about three
  minutes): its abrupt-4xCO2 files publish `branch_time_in_child = -182500` days,
  i.e. a branch 500 years before the run's own data starts, so `Covers` refuses the
  required scope. Its abrupt-2xCO2 and abrupt-0p5xCO2 publish 0 and pass.
- `--model CESM2 --fix-cesm2` applies a `ParentFix` stating `0.0` instead, the day
  the run's data starts. The fix is stored beside what the header said rather than
  over it, and believed ahead of it, so the run now lines up with its control, from
  piControl year 502, and the model is satisfied. The run is 999 years long, more
  than the 1200-year piControl could hold from year 502, which is why `Covers` asks
  for the first 150 years rather than all of them.

With `--values`, a second pass reads every file's first and last time bounds, which
checks the filename-based ranges the first pass rested on.
"""

from __future__ import annotations

import argparse
import logging
import tempfile
import warnings
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine
from sqlmodel import Session, create_engine, select

from esmporium.datasets import InformationSource, TimeDelta, TimeStep
from esmporium.db import (
    DatabaseCatalogue,
    DatasetVersion,
    ParentSimulation,
    ReadLocation,
    build_header_facts_provider,
    build_parent_searcher_with_file_access,
    build_result_processor_with_file_access,
    configure_sqlite_for_concurrency,
    enrich_by_id,
    find_parents_by_id,
)
from esmporium.db.migrate import upgrade_to_head
from esmporium.db.schema import Dataset, DatasetVersionTimeRange
from esmporium.fixes import ParentFix, ParentFixes, fixes_from_mapping
from esmporium.query import Query, QueryCMIP6
from esmporium.requirements import (
    Ancestors,
    Covers,
    Requirement,
    SameTimeRange,
    Scope,
    SolveResult,
    all_of,
    leaf,
    optional,
    requirement,
    scope,
    solve,
)
from esmporium.search import ParentInfo, ResultProcessor, search

MAX_ROUNDS = 8
"""How many solves to allow before giving up, well above the four or five it takes"""

GREGORY_VARIABLES = ("tas", "rsdt", "rlut", "rsut")
"""Warming and the three top-of-atmosphere radiation terms"""

TO_CONTROL = Ancestors(until=Query(experiment="piControl"), role="control")
"""Trace each dataset back to the piControl its run branched from"""

CONTROL_COVERS = Covers(
    role="control",
    mode="overlap",
    min_overlap=TimeDelta(150, TimeStep.YEARS),
    pad=(TimeDelta(0, TimeStep.YEARS), TimeDelta(0, TimeStep.YEARS)),
    ideal_pad=(TimeDelta(20, TimeStep.YEARS), TimeDelta(20, TimeStep.YEARS)),
)
"""
The control covers the run's first 150 years, and ideally twenty more either side

Overlap mode, so the run has to have those 150 years as well, and anything after them
is not asked about.

Not having the twenty years is `Degraded`, a note on a satisfied group, rather than a
failure.
"""

CESM2_FIXES: dict[ParentSimulation, ParentFix] = {
    ParentSimulation(
        project="CMIP6",
        model="CESM2",
        experiment="abrupt-4xCO2",
        variant_label="r1i1p1f1",
    ): ParentFix(
        # The whole parent, as the header states it, but for `branch_time_in_child`:
        # the most trusted source's row is believed whole, so a fix says everything.
        info=ParentInfo(
            parent_project="CMIP6",
            parent_activity="CMIP",
            parent_model="CESM2",
            parent_experiment="piControl",
            parent_variant_label="r1i1p1f1",
            parent_time_units="days since 0001-01-01 00:00:00",
            branch_time_in_parent=182865.0,
            branch_time_in_child=0.0,
        ),
        reason=(
            "the header publishes branch_time_in_child = -182500 days, 500 years "
            "before the run's own data starts"
        ),
        evidence=(
            "ASSUMPTION, not confirmed with NCAR. Read 2026-12-16 from "
            "tas_Amon_CESM2_abrupt-4xCO2_r1i1p1f1_gn_000101-015012.nc: time is in "
            "days since 0001-01-01 and its first bounds are (0.0, 31.0), so the data "
            "starts at day 0, and an abrupt run starts at its branch. CESM2's "
            "abrupt-2xCO2 and abrupt-0p5xCO2 publish 0.0. branch_time_in_parent "
            "(182865, year 502) is kept as published, though both of those say 182500 "
            "(year 501)."
        ),
    ),
}
"""
The correction `--fix-cesm2` applies, kept in this script rather than in
`esmporium.fixes.PARENT_FIXES` until it is confirmed
"""


def announced(fixes: ParentFixes) -> ParentFixes:
    """
    Wrap some fixes so that each simulation one is applied to is printed, once

    Parameters
    ----------
    fixes
        The fixes to apply

    Returns
    -------
    :
        The same fixes, which print as they are used
    """
    seen: set[ParentSimulation] = set()

    def look_up(simulation: ParentSimulation) -> ParentFix | None:
        fix = fixes(simulation)
        if fix is not None and simulation not in seen:
            seen.add(simulation)
            print(f"  parent fix applied to {simulation}: {fix.reason}")
        return fix

    return look_up


def abrupt(name: str, experiment: str) -> Scope:
    """
    Get what the regression needs from one abrupt CO2 experiment, in a scope

    Parameters
    ----------
    name
        The scope's name, which goes in front of every role in it

    experiment
        The experiment

    Returns
    -------
    :
        The scope, holding the check that its four datasets span the same years
    """
    return scope(
        name,
        all_of(
            *(
                leaf(Query(variable=variable), variable)
                for variable in GREGORY_VARIABLES
            )
        )
        .where(Query(experiment=experiment))
        .with_lineage(TO_CONTROL)
        .with_constraints(CONTROL_COVERS),
        constraints=[SameTimeRange(roles=GREGORY_VARIABLES)],
    )


def ecs(model: str, variant_label: str) -> Requirement:
    """
    Get the ECS requirement for one model and variant

    Parameters
    ----------
    model
        The CMIP6 model

    variant_label
        The variant

    Returns
    -------
    :
        The requirement
    """
    return requirement(
        name="ecs-gregory",
        tree=all_of(
            abrupt("abrupt4x", "abrupt-4xCO2"),
            optional(abrupt("abrupt2x", "abrupt-2xCO2")),
            optional(abrupt("abrupt0p5x", "abrupt-0p5xCO2")),
        ),
        group_by=("model", "variant_label"),
        where=QueryCMIP6(source_id=model, variant_label=variant_label, table_id="Amon"),
    )


def file_access_processors(engine: Engine):
    """
    Get a factory making a processor which saves results and their file URLs

    `search` runs one search per leaf, and asks for a fresh processor for each. The
    one `esmporium.db` ships for that saves the datasets but not their files, and
    enrichment needs the files: their names give the time ranges, and their headers
    the branch points.

    Parameters
    ----------
    engine
        The database

    Returns
    -------
    :
        The factory, as `search`'s `processor_factory` takes it
    """

    @contextmanager
    def factory() -> Iterator[ResultProcessor]:
        with Session(engine) as session:
            # It commits once per page itself, so a search stopped part way keeps
            # what it had stored.
            yield build_result_processor_with_file_access(session)

    return factory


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


def show_ranges(engine: Engine) -> None:
    """
    Print every time range recorded, per version and source

    Parameters
    ----------
    engine
        The database
    """
    with Session(engine) as session:
        rows = session.exec(
            select(Dataset.experiment, Dataset.variable, DatasetVersionTimeRange)
            .join(
                DatasetVersion,
                DatasetVersion.id == DatasetVersionTimeRange.dataset_version_id,
            )
            .join(Dataset, Dataset.id == DatasetVersion.dataset_id)
            .order_by(DatasetVersionTimeRange.dataset_version_id)
        ).all()
        for experiment, variable, row in rows:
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
                f"  #{row.dataset_version_id:<4} {experiment:<15} {variable:<5} "
                f"{row.source:<16} {row.status:<10} {held}{contiguous}"
            )


@contextmanager
def read_executors(workers: int) -> Iterator[dict[ReadLocation, ThreadPoolExecutor]]:
    """
    Get thread pools to read file headers in, one per place they are read from

    Parameters
    ----------
    workers
        Threads for reads from data nodes; local copies get half as many

    Yields
    ------
    :
        The pools, as `enrich_by_id`'s `executors` takes them
    """
    with (
        ThreadPoolExecutor(max_workers=workers) as remote,
        ThreadPoolExecutor(max_workers=max(1, workers // 2)) as local,
    ):
        yield {ReadLocation.REMOTE: remote, ReadLocation.LOCAL: local}


def enrich(engine: Engine, inputs, workers: int, **kwargs) -> None:
    """
    Run `enrich_by_id` and print what it wrote and what it could not

    Parameters
    ----------
    engine
        The database

    inputs
        What to enrich, as `enrich_by_id` takes it

    workers
        Threads for reads from data nodes

    **kwargs
        Passed to `enrich_by_id`
    """
    with Session(engine) as session, read_executors(workers) as executors:
        report = enrich_by_id(session, inputs, executors=executors, **kwargs)
    print(f"rows written: {dict(report.rows_written)}")
    for each in report.cannot_enrich:
        print(f"  could not enrich: {each}")
    for each in report.disagreements:
        print(f"  sources disagree: {each}")
    show_ranges(engine)


def run_the_loop(
    engine: Engine, wanted: Requirement, workers: int, fixes: ParentFixes | None
) -> list[SolveResult]:
    """
    Solve, run whatever step the answer asks for, and solve again, until it answers

    Parameters
    ----------
    engine
        The database, already holding the search's results

    wanted
        The requirement

    workers
        Threads for reads from data nodes

    fixes
        Corrections to the parents headers publish, or `None` for none

    Returns
    -------
    :
        Every solve, in order
    """
    catalogue = DatabaseCatalogue(engine)
    results: list[SolveResult] = []
    for round_ in range(1, MAX_ROUNDS + 1):
        heading(f"solve {round_}")
        result = solve(wanted, catalogue)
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
                    facts_provider=build_header_facts_provider(fixes=fixes),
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
            enrich(engine, result.enrich_by_id_inputs, workers)
            continue

        return results

    msg = f"the loop did not settle within {MAX_ROUNDS} solves"
    raise RuntimeError(msg)


def main() -> None:
    """Run the demo"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model", default="MIROC6", help="the CMIP6 model to ask about"
    )
    parser.add_argument(
        "--variant-label", default="r1i1p1f1", help="the variant to ask about"
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="searches run at once, and threads reading file headers from data nodes",
    )
    parser.add_argument(
        "--values",
        action="store_true",
        help="then read every file's first and last time bounds, and solve again",
    )
    parser.add_argument(
        "--fix-cesm2",
        action="store_true",
        help="correct CESM2 abrupt-4xCO2's published branch_time_in_child",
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

    root = Path(tempfile.mkdtemp(prefix="esmporium-ecs-"))
    engine = configure_sqlite_for_concurrency(
        create_engine(f"sqlite:///{root / 'esmporium.db'}")
    )
    upgrade_to_head(engine)
    print(f"database: {root / 'esmporium.db'}")

    wanted = ecs(arguments.model, arguments.variant_label)

    heading(f"search: CMIP6 {arguments.model} {arguments.variant_label}, ECS")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        outcomes = search(
            wanted,
            warn_on_pagination=False,
            processor_factory=file_access_processors(engine),
            max_workers=arguments.workers,
        )
    for outcome in outcomes:
        found = sum(len(docs) for docs in outcome.outcome.parsed_docs.values())
        print(f"  {', '.join(outcome.roles):<20} {found} record(s)")
    show_ranges(engine)

    fixes = announced(fixes_from_mapping(CESM2_FIXES)) if arguments.fix_cesm2 else None
    results = run_the_loop(engine, wanted, arguments.workers, fixes)

    if not arguments.values:
        return

    # The versions the solves asked about. The parent search stores every frequency
    # of the control it finds, and reading the time bounds of a daily control would
    # cost a request or two per file for nothing.
    ids = sorted(
        {
            each.dataset_version_id
            for result in results
            for each in result.enrich_by_id_inputs
        }
    )
    heading(f"enrich_by_id({ids}, sources={{VARIABLE_VALUES}})")
    enrich(engine, ids, arguments.workers, sources={InformationSource.VARIABLE_VALUES})

    heading("solve, against the time bounds")
    show(solve(wanted, DatabaseCatalogue(engine)))


if __name__ == "__main__":
    main()
