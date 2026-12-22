"""
Search API calls are recorded while a search is saving into the same SQLite database

[record_search_api_calls][esmporium.db.record_search_api_calls] writes each call through
a session of its own. On a configured SQLite engine every transaction holds the write
lock, so a request made while the caller's session has a transaction open would leave
that observer waiting for a lock its own caller holds. These tests use a database file
(an in-memory one shares a single connection, so it never waits) and a short busy
timeout, so a regression fails in a fraction of a second with "database is locked".
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx
import pytest
from sqlmodel import Session, create_engine, select

from esmporium.datasets import InformationSource
from esmporium.db import (
    METADATA,
    DatasetParentLink,
    File,
    SearchAPICallRecord,
    build_result_processor_with_file_access,
    configure_sqlite_for_concurrency,
    find_aux_by_id,
    find_parents_by_id,
    record_search_api_calls,
    save_parent_info,
)
from esmporium.requirements import FindAuxInput
from esmporium.search import (
    ESGF1_CMIP6_FACADE_PARAMETERS,
    SOLR_FORMAT_TAG,
    DataNodeInfo,
    DatasetFacets,
    ParentInfo,
    ParsedDocument,
    SearchAPICall,
    SearchAPIESGF1Solr,
    SearchAPIFacade,
    SolrSingleRowResultParser,
    build_transient_retrying,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy import Engine

HOST = "esgf.ceda.ac.uk"


@pytest.fixture
def engine(tmp_path) -> Iterator[Engine]:
    """Get an engine on a database file, which gives up waiting for the lock quickly"""
    engine = configure_sqlite_for_concurrency(
        create_engine(f"sqlite:///{tmp_path / 'esmporium.db'}"), busy_timeout_ms=200
    )
    METADATA.create_all(engine)
    yield engine
    engine.dispose()


def a_call() -> SearchAPICall:
    """One successful search API call"""
    return SearchAPICall(
        host=HOST,
        http_method="GET",
        url=f"https://{HOST}/esg-search/search",
        request_body=None,
        response_code=200,
        success=True,
        error=None,
        num_results=1,
        response_time_seconds=0.1,
        attempt_number=1,
    )


def recorded_calls(engine: Engine) -> list[SearchAPICallRecord]:
    """Every call the observer wrote"""
    with Session(engine) as session:
        return list(session.exec(select(SearchAPICallRecord)))


def test_file_requests_are_made_with_no_transaction_open(engine):
    """
    Another writer can write while a page's file requests are out

    The mock transport writes through a session of its own while it answers, as
    another process (a download worker, a second search) would. That only succeeds
    within the short busy timeout if the processor holds no write lock across the
    request.
    """
    facade = SearchAPIFacade(
        parameters=ESGF1_CMIP6_FACADE_PARAMETERS,
        search_api=SearchAPIESGF1Solr(HOST, build_transient_retrying(1)),
        result_parser=SolrSingleRowResultParser(),
    )
    document = ParsedDocument(
        id_project_specific="a.dataset",
        datasets=(
            DatasetFacets(
                id_project_specific="a.dataset.tas",
                project="CMIP6",
                model="ACCESS-ESM1-5",
                institution="CSIRO",
                experiment="historical",
                variant_label="r1i1p1f1",
                variable="tas",
                reporting_interval="mon",
                grid_label="gn",
                processing_id="Amon",
            ),
        ),
        version="20200101",
        is_latest=True,
        retracted=False,
        nodes=(DataNodeInfo(HOST),),
        esgf_doc_id="a.dataset.v20200101|esgf.ceda.ac.uk",
        raw_json="{}",
        raw_docs_format_tag=SOLR_FORMAT_TAG,
    )
    file_doc = {
        "type": "File",
        "title": "tas.nc",
        "size": 10,
        "data_node": [HOST],
        "dataset_id": document.esgf_doc_id,
        "variable_id": ["tas"],
        "url": [
            f"https://{HOST}/thredds/fileServer/x/tas.nc|application/netcdf|HTTPServer"
        ],
    }
    another_writer = record_search_api_calls(engine)

    def handler(_: httpx.Request) -> httpx.Response:
        another_writer(a_call())

        return httpx.Response(
            200, json={"response": {"numFound": 1, "docs": [file_doc]}}
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))

    with Session(engine) as session:
        processor = build_result_processor_with_file_access(
            session, client=client, api_call_observer=record_search_api_calls(engine)
        )
        processor(facade, (document,))

    # One from the other writer, one from the processor's own observer.
    assert len(recorded_calls(engine)) == 2
    with Session(engine) as session:
        assert len(session.exec(select(File)).all()) == 1


def test_aux_searches_are_made_with_no_transaction_open(engine, a_dataset_version):
    observer = record_search_api_calls(engine)
    with Session(engine) as session:
        data_id = a_dataset_version(session, experiment="piControl", variable="nbp")
        session.commit()

    def searcher(session, query):
        observer(a_call())

    with Session(engine) as session:
        find_aux_by_id(session, [FindAuxInput(data_id, "sftlf")], searcher=searcher)
        session.commit()

    assert len(recorded_calls(engine)) == 1


def test_parent_searches_are_made_with_no_transaction_open(engine, a_dataset_version):
    observer = record_search_api_calls(engine)
    with Session(engine) as session:
        child_id = a_dataset_version(session, experiment="abrupt-4xCO2")
        save_parent_info(
            session,
            child_id,
            ParentInfo(
                parent_project="CMIP7",
                parent_activity="CMIP",
                parent_model="UKESM1-3-LL",
                parent_experiment="piControl",
                parent_variant_label="r1i1p1f1",
                parent_time_units="days since 1850-01-01",
            ),
            InformationSource.SEARCH_RECORD,
        )
        session.commit()

    def searcher(session, item):
        observer(a_call())
        a_dataset_version(session, experiment="piControl")

    with Session(engine) as session:
        find_parents_by_id(
            session,
            [child_id],
            until_experiment=("piControl",),
            check_until_exists=False,
            searcher=searcher,
        )

    assert len(recorded_calls(engine)) == 1
    with Session(engine) as session:
        assert len(session.exec(select(DatasetParentLink)).all()) == 1
