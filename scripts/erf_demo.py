"""
A runnable example of an ERF requirement, solved against live ESGF

Effective radiative forcing from the fixed-SST experiments: the top-of-atmosphere
radiation terms in a piClim experiment, against the same terms in piClim-control.

**piClim-control is not an ancestor of the experiment.** Both are children of
piControl, so following parent links from piClim-4xCO2 reaches piControl and never
piClim-control. The control is a `Sibling` instead, found by matching facets: the same
model and physics index, preferably the same variant, the same variable reported the
same way. So unlike `scripts/ecs_demo.py` there is no `find_parents_by_id` here at all:
the sibling's query is searched for alongside the experiment's, and the solve finds it
among what the search saved.

```text
all_of(rsdt, rlut, rsut)          where experiment = the piClim experiment(s)
  └── each with Sibling(piClim-control, role="control")
        └── control.rsdt, control.rlut, control.rsut
```

Two ways of comparing a run with its control, chosen with `--transient`:

- **timeslice** (the default): piClim-4xCO2 against piClim-control, year for year, so
  each variable carries `SameTimeRange(roles=("self", "control"))`. The loop is
  solve, then `enrich_by_id` for the ranges the check asks for, then solve again.
- **transient**: piClim-histall over 1850 to 2014 or later against the mean of
  piClim-control, so each control carries
  `Spans(role="control", at_least=30 years)`: long enough to average. The same loop
  enriches the controls' ranges before it can say.

What to expect, from CMIP6 as published on 2026-12-16:

- `--model ACCESS-ESM1-5`: satisfied, both runs spanning years 121 to 150.
- `--model NorESM2-LM`: r1i1p2f1 is degraded, its piClim-control running 90 years
  against piClim-4xCO2's 30, so the note names the 30 years they share.
- `--model MIROC6 --transient`: r1i1p1f1 is satisfied; r2i1p1f1 and r3i1p1f1 are
  ambiguous, because MIROC6 published piClim-control as both r1i1p1f1 and r11i1p1f1
  and nothing says which a given run should be compared with.
- `--model MIROC6 --transient --fix r11i1p1f1`: all three are satisfied against
  r11i1p1f1, r1i1p1f1 included, because a fix outranks the rule's preference for a
  run's own variant. Each explanation names the fix and its reason.
- `--model GFDL-CM4 --transient`: unsatisfied, correctly. Its piClim-control `Amon`
  datasets are published with `frequency=monC` (a monthly climatology) and its
  piClim-histall ones with `mon`, so they are not the same series reported the same
  way. It is the only model in CMIP6 whose piClim-control says `monC`.
- `--model IPSL-CM6A-LR --transient`: r2i1p1f1 and r3i1p1f1 each find their own
  control among IPSL's five.
- `--model HadGEM3-GC31-LL --transient`: r2i1p1f3 and r3i1p1f3 are satisfied against
  the only control there is, r1i1p1f3, which their explanations say.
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
from sqlmodel import Session, create_engine

from esmporium.datasets import TimeDelta, TimeStep
from esmporium.db import (
    DatabaseCatalogue,
    ReadLocation,
    build_result_processor_with_file_access,
    configure_sqlite_for_concurrency,
    enrich_by_id,
)
from esmporium.db.migrate import upgrade_to_head
from esmporium.query import Query, QueryCMIP6
from esmporium.requirements import (
    Requirement,
    SameTimeRange,
    Sibling,
    SiblingFix,
    SiblingFixes,
    SiblingFixKey,
    SolveResult,
    Spans,
    all_of,
    leaf,
    no_sibling_fixes,
    requirement,
    sibling_fixes_from_mapping,
    solve,
)
from esmporium.search import ResultProcessor, search

MAX_ROUNDS = 4
"""How many solves to allow before giving up, well above the two it takes"""

RADIATION = ("rsdt", "rlut", "rsut")
"""The top-of-atmosphere radiation terms an ERF is the change in"""

SIBLING_CONTROL = Sibling(query=Query(experiment="piClim-control"), role="control")
"""The fixed-SST control, which shares a parent with the experiment"""


def erf(model: str, *, transient: bool) -> Requirement:
    """
    Get the ERF requirement for one model, every variant it ran

    Parameters
    ----------
    model
        The CMIP6 model

    transient
        Whether to ask for piClim-histall, whose control has to be at least 30
        years long, rather than piClim-4xCO2, checked year for year against its
        control

    Returns
    -------
    :
        The requirement
    """
    radiation = all_of(
        *(leaf(Query(variable=variable), variable) for variable in RADIATION)
    ).with_lineage(SIBLING_CONTROL)
    if transient:
        radiation = radiation.with_constraints(
            Spans(role="control", at_least=TimeDelta(30, TimeStep.YEARS))
        )
    else:
        radiation = radiation.with_constraints(SameTimeRange(roles=("self", "control")))

    return requirement(
        name="erf-transient" if transient else "erf-timeslice",
        tree=radiation,
        group_by=("model", "variant_label", "experiment"),
        where=QueryCMIP6(
            source_id=model,
            experiment_id="piClim-histall" if transient else "piClim-4xCO2",
            table_id="Amon",
        ),
    )


def fixes(model: str, variant_label: str | None) -> SiblingFixes:
    """
    Get the fixes the demo was asked for: one control for every run of the model

    Parameters
    ----------
    model
        The CMIP6 model

    variant_label
        The piClim-control variant every run is compared with, or `None` for no fix

    Returns
    -------
    :
        The fixes
    """
    if variant_label is None:
        return no_sibling_fixes

    return sibling_fixes_from_mapping(
        {
            SiblingFixKey(
                project="CMIP6", model=model, sibling_experiment="piClim-control"
            ): SiblingFix(
                variant_label, reason="chosen with --fix when the demo was run"
            )
        }
    )


def file_access_processors(engine: Engine):
    """
    Get a factory making a processor which saves results and their file URLs

    Enrichment needs the files: their names give the time ranges.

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
    Print one solve: where the groups landed, and the solver's own explanation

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
    print()
    print(result.explain())
    for solution in result.satisfied.values():
        for note in solution.notes:
            print(f"  note: {note}")


def run_the_loop(
    engine: Engine, wanted: Requirement, workers: int, sibling_fixes: SiblingFixes
) -> list[SolveResult]:
    """
    Solve, enrich whatever the answer asks for, and solve again, until it answers

    Parameters
    ----------
    engine
        The database, already holding the search's results

    wanted
        The requirement

    workers
        Threads for reads from data nodes

    sibling_fixes
        Which control to use, where the user chose one

    Returns
    -------
    :
        Every solve, in order
    """
    catalogue = DatabaseCatalogue(engine)
    results: list[SolveResult] = []
    for round_ in range(1, MAX_ROUNDS + 1):
        heading(f"solve {round_}")
        result = solve(wanted, catalogue, sibling_fixes=sibling_fixes)
        results.append(result)
        show(result)

        if not result.enrich_by_id_inputs:
            return results

        asked = ", ".join(
            f"#{each.dataset_version_id} {each.missing.value}"
            for each in result.enrich_by_id_inputs
        )
        heading(f"enrich_by_id({asked})")
        with (
            Session(engine) as session,
            ThreadPoolExecutor(max_workers=workers) as remote,
            ThreadPoolExecutor(max_workers=max(1, workers // 2)) as local,
        ):
            report = enrich_by_id(
                session,
                result.enrich_by_id_inputs,
                executors={ReadLocation.REMOTE: remote, ReadLocation.LOCAL: local},
            )
        print(f"rows written: {dict(report.rows_written)}")
        for each in report.cannot_enrich:
            print(f"  could not enrich: {each}")

    msg = f"the loop did not settle within {MAX_ROUNDS} solves"
    raise RuntimeError(msg)


def main() -> None:
    """Run the demo"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model", default="ACCESS-ESM1-5", help="the CMIP6 model to ask about"
    )
    parser.add_argument(
        "--transient",
        action="store_true",
        help="ask for piClim-histall, with no check on time, not piClim-4xCO2",
    )
    parser.add_argument(
        "--fix",
        metavar="VARIANT_LABEL",
        help="compare every run with this piClim-control variant, not the rule's pick",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="searches run at once, and threads reading files from data nodes",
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

    root = Path(tempfile.mkdtemp(prefix="esmporium-erf-"))
    engine = configure_sqlite_for_concurrency(
        create_engine(f"sqlite:///{root / 'esmporium.db'}")
    )
    upgrade_to_head(engine)
    print(f"database: {root / 'esmporium.db'}")

    wanted = erf(arguments.model, transient=arguments.transient)

    heading(f"search: CMIP6 {arguments.model}, {wanted.name}")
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

    run_the_loop(
        engine, wanted, arguments.workers, fixes(arguments.model, arguments.fix)
    )


if __name__ == "__main__":
    main()
