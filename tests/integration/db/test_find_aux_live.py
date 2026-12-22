"""
`find_aux_by_id` against live ESGF: UKESM1-0-LL publishes `areacella` for piControl only

Skipped unless `--run-hits-esgf-search-api` is given.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, select

from esmporium.db import (
    DatasetVersion,
    DatasetVersionAuxLink,
    File,
    build_result_processor,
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

pytestmark = pytest.mark.hits_esgf_search_api

UKESM_HISTORICAL_TAS = QueryCMIP6(
    source_id="UKESM1-0-LL",
    experiment_id="historical",
    variant_label="r1i1p1f2",
    table_id="Amon",
    variable_id="tas",
)


def test_ukesm_historical_takes_piControls_areacella(engine):
    upgrade_to_head(engine)
    with Session(engine) as session:
        search_single_project(
            UKESM_HISTORICAL_TAS,
            processor=build_result_processor(session),
            warn_on_pagination=False,
        )
        session.commit()
        (data,) = find_datasets(session, UKESM_HISTORICAL_TAS)

        same_run = find_aux_by_id(
            session, [FindAuxInput(data.id, "areacella")], linker=SameRun()
        )
        linked = find_aux_by_id(
            session,
            [FindAuxInput(data.id, "areacella")],
            linker=SameModelGrid(rank=(*CLOSEST_FIRST, *NEWEST_VERSION)),
        )
        link = session.exec(
            select(DatasetVersionAuxLink).where(
                DatasetVersionAuxLink.dataset_version_id == data.id
            )
        ).one()
        aux = session.get(DatasetVersion, link.aux_dataset_version_id)
        aux_files = session.exec(
            select(File).where(File.dataset_version_id == link.aux_dataset_version_id)
        ).all()

    assert same_run.none_found == (FindAuxInput(data.id, "areacella"),)
    assert linked.found == (FindAuxInput(data.id, "areacella"),)
    assert aux is not None
    assert "piControl" in link.basis
    # Saved with its files, so it can be downloaded without searching again.
    assert aux_files
