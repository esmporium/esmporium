"""
Find and link aux datasets against live ESGF: `find_aux_by_id` and its linkers

Searches a few CMIP6 data datasets, then links each one's aux:

1. UKESM1-0-LL historical `tas` → `areacella`. UKESM1-0-LL published `areacella` for
   piControl only, so `SameModelGrid` (with `CLOSEST_FIRST` and `NEWEST_VERSION`)
   links piControl's.
2. The same data with `SameRun`: `NONE_FOUND`, because historical has no
   `areacella` of its own.
3. EC-Earth3 historical `tas` → `areacella`, linked to its own run.
4. An ocean variable on `gr` (GFDL-ESM4 `tos` `gr`) → `areacello`, which is found
   only if the modelling centre published one on `gr` too.

Run with `uv run python scripts/find_aux_demo.py`. Needs network access; writes a
throwaway database under a temporary directory.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from sqlmodel import Session, create_engine, select

from esmporium.db import (
    DatasetVersionAuxLink,
    build_result_processor,
    configure_sqlite_for_concurrency,
    find_aux_by_id,
    find_datasets,
)
from esmporium.db.migrate import upgrade_to_head
from esmporium.query import QueryCMIP6
from esmporium.requirements import (
    CLOSEST_FIRST,
    NEWEST_VERSION,
    FindAuxInput,
    SameModelGrid,
    SameRun,
)
from esmporium.search import search_single_project

DATA = {
    "ukesm": QueryCMIP6(
        source_id="UKESM1-0-LL",
        experiment_id="historical",
        variant_label="r1i1p1f2",
        table_id="Amon",
        variable_id="tas",
    ),
    "ec-earth": QueryCMIP6(
        source_id="EC-Earth3",
        experiment_id="historical",
        variant_label="r1i1p1f1",
        table_id="Amon",
        variable_id="tas",
    ),
    "ocean-gr": QueryCMIP6(
        source_id="GFDL-ESM4",
        experiment_id="historical",
        variant_label="r1i1p1f1",
        table_id="Omon",
        variable_id="tos",
        grid_label="gr",
    ),
}
"""The data searched for, by a short name"""


def heading(text: str) -> None:
    """Print a heading"""
    print(f"\n{text}\n{'-' * len(text)}")


def main() -> None:
    """Run the demo"""
    logging.basicConfig(level=logging.WARNING)
    root = Path(tempfile.mkdtemp(prefix="esmporium-aux-"))
    engine = configure_sqlite_for_concurrency(
        create_engine(f"sqlite:///{root / 'esmporium.db'}")
    )
    upgrade_to_head(engine)
    print(f"database: {root / 'esmporium.db'}")

    ids: dict[str, int] = {}
    with Session(engine) as session:
        for name, query in DATA.items():
            search_single_project(
                query,
                processor=build_result_processor(session),
                warn_on_pagination=False,
            )
            session.commit()
            found = find_datasets(session, query)
            print(f"  {name}: {len(found)} dataset(s)")
            if found:
                ids[name] = found[0].id

    linker = SameModelGrid(rank=(*CLOSEST_FIRST, *NEWEST_VERSION))
    cases = [
        ("1. UKESM1-0-LL historical tas, SameModelGrid", "ukesm", "areacella", linker),
        ("2. the same, SameRun", "ukesm", "areacella", SameRun()),
        ("3. EC-Earth3 historical tas, SameModelGrid", "ec-earth", "areacella", linker),
        ("4. GFDL-ESM4 tos on gr, SameModelGrid", "ocean-gr", "areacello", linker),
    ]
    for title, name, variable, chosen in cases:
        heading(title)
        if name not in ids:
            print("  no data found, so nothing to link")
            continue
        with Session(engine) as session:
            report = find_aux_by_id(
                session,
                [FindAuxInput(ids[name], variable)],
                linker=chosen,
                relink=True,
            )
            session.commit()
            link = session.exec(
                select(DatasetVersionAuxLink).where(
                    DatasetVersionAuxLink.dataset_version_id == ids[name],
                    DatasetVersionAuxLink.aux_variable == variable,
                )
            ).one()
            print(f"  status: {link.status}")
            print(f"  basis:  {link.basis}")
            print(f"  searches: {len(report.searches)}")


if __name__ == "__main__":
    main()
