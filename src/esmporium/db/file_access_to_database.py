"""
Filling in per-file access information for Solr results

Solr publishes `access`, `size` and `number_of_files` on a dataset document but **no
per-file URLs**: `type` is a document-type discriminator inside one index, and only
`type=File` documents carry URLs. So getting file access out of Solr is a second
request, which is the whole asymmetry with ESGF-NG, where a STAC item's `assets` are
its files and [ingest_parsed_documents][esmporium.db.ingest_parsed_documents] has
already recorded its routes by the time this could be called.

The work is split so that no request is made while the database is being written:
[fetch_solr_file_access][(m).fetch_solr_file_access] plans and sends every request
with no session at all, and [record_solr_file_access][(m).record_solr_file_access]
writes what came back. On SQLite every write transaction holds the database's one
write lock, so a fetch inside one would make every other writer wait for the network.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING

import httpx

from esmporium.db.results_to_database import (
    IngestedDocument,
    flushed_id,
    ingest_parsed_documents,
    save_data_access_payload,
)
from esmporium.db.schema import DataAccess
from esmporium.search import SOLR_FORMAT_TAG, collect_all_file_pages

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from sqlmodel import Session

    from esmporium.search import (
        DatasetFacets,
        ParsedDocument,
        ParsedFileDocument,
        ResultProcessor,
        SearchAPICallObserver,
        SearchAPIFacade,
    )

logger = logging.getLogger(__name__)

DEFAULT_BATCH_SIZE = 50
"""
How many datasets to ask about in one `type=File` request

A URL-length budget rather than a page size: a node-specific `dataset_id` runs to
about 100 characters and appears once per dataset in a `GET` query string, so this
keeps a request comfortably inside the roughly 8 kB that is safe to send. Paging
within one batch's answer is a separate thing, and automatic.
"""

DEFAULT_LIMIT = 10_000
"""Page size for a `type=File` request, i.e. the most files to take per page"""

AttributionKey = tuple[tuple[str, str], ...]
"""
The value of each of a facade's attribution facets, paired with its name

See [attribution_key][(m).attribution_key].
"""

FileSlot = tuple[AttributionKey, str]
"""
Where a file document belongs: an attribution key and an ESGF dataset id

The ESGF id is the `<instance_id>|<data_node>` string ESGF assigns to one copy of a
dataset version, i.e. a dataset document's `id` and a file document's `dataset_id`.
Together with the attribution key it names exactly one of our dataset version rows,
which is what [AmbiguousFileAttributionError][(m).AmbiguousFileAttributionError]
checks.
"""


class AmbiguousFileAttributionError(ValueError):
    """Raised when a file request cannot say which version a file would belong to"""

    def __init__(
        self,
        esgf_dataset_id: str,
        facet_values: Mapping[str, tuple[str, ...]],
        version_ids: tuple[int, int],
    ) -> None:
        self.esgf_dataset_id = esgf_dataset_id
        """ESGF's id for the dataset, which two of our versions share"""

        self.facet_values = dict(facet_values)
        """The facet values the request would have narrowed by"""

        self.version_ids = version_ids
        """Our ids of the two version rows it could not choose between"""

        narrowed = (
            ", ".join(
                f"{facet}={'/'.join(values)}"
                for facet, values in sorted(self.facet_values.items())
            )
            or "nothing"
        )
        super().__init__(
            f"ESGF dataset {esgf_dataset_id} maps to our dataset versions "
            f"{version_ids[0]} and "
            f"{version_ids[1]}, and a file-level request narrowed by {narrowed} "
            "cannot tell which of them a file belongs to. The facets to narrow by "
            "come from the facade's result parser "
            "(ResultParserProtocol.file_attribution_facets), so a parser whose "
            "documents map to several dataset rows has to name the facets which "
            "tell those rows apart."
        )


@dataclass(frozen=True)
class SolrFileBatch:
    """One `type=File` request's worth of work: which datasets, and how narrowed"""

    key: AttributionKey
    """
    The attribution key every dataset in this batch shares

    Empty when the datasets need no narrowing, which is a project whose documents are
    one dataset row each (CMIP6, CMIP7). For CMIP5 this is the batch's variable, which
    is what makes a CMIP5 answer attributable at all. Which facets these are is the
    facade's answer, not ours; see
    [file_attribution_facets][esmporium.search.SearchAPIFacade.file_attribution_facets].
    """

    esgf_dataset_ids: tuple[str, ...]
    """
    ESGF's ids for the datasets to ask about, never our database ids

    A batch is planned before the page is written, so no row ids exist yet, and the
    file documents that come back name their dataset only by ESGF's id. Each is a
    [ParsedDocument.esgf_doc_id][esmporium.search.ParsedDocument.esgf_doc_id], the
    `<instance_id>|<data_node>` string ESGF assigns to one copy of a dataset version.
    Our [DatasetVersion][esmporium.db.schema.DatasetVersion] id for it is only known
    after ingest; see [version_ids_by_slot][(m).version_ids_by_slot].
    """

    @property
    def facet_values(self) -> dict[str, tuple[str, ...]]:
        """The facets to narrow this request by, named canonically"""
        return {facet: (value,) for facet, value in self.key}


@dataclass(frozen=True)
class FetchedSolrFile:
    """One file document, and the batch key it was asked for under"""

    key: AttributionKey
    """The attribution key of the batch which asked for it"""

    document: ParsedFileDocument
    """The file document as parsed"""

    @property
    def slot(self) -> FileSlot:
        """Where this file belongs, before anything is known about database rows"""
        return (self.key, self.document.esgf_dataset_id)


@dataclass(frozen=True)
class FetchedSolrFiles:
    """Every file document fetched for some dataset documents, not yet written"""

    attribution_facets: tuple[str, ...]
    """
    The facets the requests were narrowed by

    The facade's
    [file_attribution_facets][esmporium.search.SearchAPIFacade.file_attribution_facets],
    carried so that the write side keys the stored versions exactly as the requests
    were keyed.
    """

    files: tuple[FetchedSolrFile, ...]
    """Every file document, across every batch and page"""


def attribution_key(
    facets: DatasetFacets, attribution_facets: Sequence[str]
) -> AttributionKey:
    """
    Build the key which groups datasets into one `type=File` request

    Parameters
    ----------
    facets
        The dataset row to build a key for

    attribution_facets
        The facets to key on, named canonically

        From
        [file_attribution_facets][esmporium.search.SearchAPIFacade.file_attribution_facets].

    Returns
    -------
    :
        The value of each of `attribution_facets`, paired with its name

        Empty when `attribution_facets` is, which puts every dataset in one group.
    """
    return tuple((facet, getattr(facets, facet)) for facet in attribution_facets)


def plan_solr_file_batches(
    parsed_documents: Iterable[ParsedDocument],
    attribution_facets: Sequence[str] = (),
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> tuple[SolrFileBatch, ...]:
    """
    Work out the `type=File` requests needed for some Solr dataset documents

    Reads only the documents, so it can be planned before anything is written.

    Parameters
    ----------
    parsed_documents
        The dataset documents to ask about files for

        A document repeated (e.g. on two pages of one answer) is asked about once.

    attribution_facets
        The facets a request must narrow by for its answers to be placeable

        Read from the facade. Empty means an ESGF id already names one of our dataset
        rows.

    batch_size
        The most datasets to ask about in one request

        See [DEFAULT_BATCH_SIZE][(m).DEFAULT_BATCH_SIZE].

    Returns
    -------
    :
        The batches to ask for
    """
    # A dict rather than a set, so the order requests go out in follows the documents.
    by_key: dict[AttributionKey, dict[str, None]] = defaultdict(dict)
    for document in parsed_documents:
        for facets in document.datasets:
            by_key[attribution_key(facets, attribution_facets)][
                document.esgf_doc_id
            ] = None

    batches = []
    for key, esgf_dataset_ids in by_key.items():
        ordered = list(esgf_dataset_ids)
        for start in range(0, len(ordered), batch_size):
            batches.append(
                SolrFileBatch(
                    key=key, esgf_dataset_ids=tuple(ordered[start : start + batch_size])
                )
            )

    return tuple(batches)


def fetch_solr_file_access(  # noqa: PLR0913 - one parameter per injection seam
    facade: SearchAPIFacade,
    parsed_documents: Iterable[ParsedDocument],
    *,
    client: httpx.Client | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    limit: int = DEFAULT_LIMIT,
    max_results: int | None = None,
    api_call_observer: SearchAPICallObserver | None = None,
) -> FetchedSolrFiles:
    """
    Fetch the file documents for some Solr dataset documents, writing nothing

    A separate, explicit step rather than part of parsing, because it is a separate
    request: there is nothing about files on a Solr dataset document for a parser to
    read. Write the answer with
    [record_solr_file_access][(m).record_solr_file_access].

    Parameters
    ----------
    facade
        The facade the documents came from, which must be a Solr-shaped one

    parsed_documents
        The dataset documents to fetch file documents for

    client
        The HTTP client to send with. If `None`, one is made and closed here.

    batch_size
        The most datasets to ask about in one request

    limit
        Page size

    max_results
        The most file documents to take from one batch before stopping with a
        [PaginationLimitError][esmporium.search.PaginationLimitError]

        `None`, the default, disables the cap.

    api_call_observer
        Observer to report each call to, for endpoint health

    Returns
    -------
    :
        Every file document, across every batch and page

    Raises
    ------
    CouldNotSearchError
        A request failed, or its answer could not be read

        Whatever earlier pages and batches did fetch is dropped: a dataset with part
        of its file list would look complete to everything downstream, which is worse
        than one whose files are not known yet.

    NotASolrFacadeError
        `facade` is not Solr-shaped, so it has no `type=File` request to make

    PaginationLimitError
        A batch collected more than `max_results` file documents, or the endpoint
        asked us to re-request a page we had already requested
    """
    # Checked before anything is planned or fetched, so a facade which could never
    # answer this is refused loudly and immediately.
    facade.file_search_api()

    attribution_facets = tuple(facade.file_attribution_facets)
    batches = plan_solr_file_batches(
        parsed_documents, attribution_facets, batch_size=batch_size
    )

    owns_client = client is None
    client = client if client is not None else httpx.Client(follow_redirects=True)
    try:
        files: list[FetchedSolrFile] = []
        for batch in batches:
            pages = collect_all_file_pages(
                client,
                facade,
                facade.build_file_search_request(
                    list(batch.esgf_dataset_ids), limit, batch.facet_values
                ),
                limit=limit,
                max_results=max_results,
                # A file-level request is made on a caller's behalf rather than at
                # their request, and a dataset with more files than fit in one page
                # of 10,000 is not something they chose or can narrow, so there is
                # nothing for them to do about a warning here.
                warn_on_pagination=False,
                api_call_observer=api_call_observer,
                processor=None,
            )
            if pages.failure is not None:
                raise pages.failure

            files.extend(
                FetchedSolrFile(key=batch.key, document=document)
                for document in pages.collected
            )
    finally:
        if owns_client:
            client.close()

    return FetchedSolrFiles(attribution_facets=attribution_facets, files=tuple(files))


def version_ids_by_slot(
    ingested: Iterable[IngestedDocument], attribution_facets: Sequence[str]
) -> dict[FileSlot, int]:
    """
    Get the stored version each file slot belongs to

    Parameters
    ----------
    ingested
        The dataset documents as written, as
        [ingest_parsed_documents][esmporium.db.ingest_parsed_documents] returned them

    attribution_facets
        The facets the file requests were narrowed by

    Returns
    -------
    :
        The [DatasetVersion][esmporium.db.schema.DatasetVersion] id for each slot

    Raises
    ------
    AmbiguousFileAttributionError
        `attribution_facets` does not tell two stored versions of one ESGF id apart
    """
    by_slot: dict[FileSlot, int] = {}
    for document in ingested:
        # `versions[i]` is the version of `parsed.datasets[i]`: the guarantee
        # `IngestedDocument.versions` documents.
        for facets, version in zip(
            document.parsed.datasets, document.versions, strict=True
        ):
            key = attribution_key(facets, attribution_facets)
            slot = (key, document.parsed.esgf_doc_id)
            version_id = flushed_id(version)
            already = by_slot.setdefault(slot, version_id)
            if already != version_id:
                raise AmbiguousFileAttributionError(
                    document.parsed.esgf_doc_id,
                    {facet: (value,) for facet, value in key},
                    (already, version_id),
                )

    return by_slot


def record_solr_file_access(
    session: Session,
    ingested: Iterable[IngestedDocument],
    fetched: FetchedSolrFiles,
) -> tuple[DataAccess, ...]:
    """
    Write fetched file documents against the versions they belong to

    Makes no request, so it can run inside a short transaction. Does not commit: the
    transaction is the caller's, the same way
    [ingest_parsed_documents][esmporium.db.ingest_parsed_documents] leaves it.

    Parameters
    ----------
    session
        Session to write with

    ingested
        The dataset documents the files were fetched for, as written by
        [ingest_parsed_documents][esmporium.db.ingest_parsed_documents]

    fetched
        What [fetch_solr_file_access][(m).fetch_solr_file_access] returned for them

    Returns
    -------
    :
        The route rows written or reused

    Raises
    ------
    AmbiguousFileAttributionError
        The facets the requests were narrowed by do not tell two stored versions of
        one ESGF id apart, so a file could not be placed without guessing
    """
    by_slot = version_ids_by_slot(ingested, fetched.attribution_facets)

    written: list[DataAccess] = []
    for each in fetched.files:
        version_id = by_slot.get(each.slot)
        if version_id is None:
            # A federated search can be generous: `distrib=true` means a node may
            # answer about datasets we did not ask about. Nothing is wrong, there is
            # just nowhere for this to go, so it is noted and skipped rather than
            # guessed at.
            logger.debug(
                "skipping a file document for %r, which was not asked about",
                each.document.esgf_dataset_id,
                extra={"esgf_dataset_id": each.document.esgf_dataset_id},
            )
            continue

        saved = save_data_access_payload(session, version_id, each.document.payload)
        written.extend(saved.accesses)

    return tuple(written)


def build_result_processor_with_file_access(  # noqa: PLR0913 - one parameter per injection seam
    session: Session,
    *,
    client: httpx.Client | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    limit: int = DEFAULT_LIMIT,
    max_results: int | None = None,
    api_call_observer: SearchAPICallObserver | None = None,
) -> ResultProcessor:
    """
    Build a result processor which also fetches per-file URLs when the API is Solr

    [build_result_processor][esmporium.db.build_result_processor] records the datasets a
    search found and stops there, which is right for most work: a dataset's facets are
    what a search is *for*, and its files are a second request nobody should pay for
    unless they want them.

    Parameters
    ----------
    session
        The session to write and commit into

    client
        The client to make the file requests with, or `None` to build one per page

    batch_size
        How many datasets to ask about per `type=File` request

    limit
        Page size for the file requests

    max_results
        The most file documents to accept per batch, or `None` for no cap

    api_call_observer
        Told about each file request, as for a dataset search

    Returns
    -------
    :
        A processor of the shape
        [ResultProcessor][esmporium.search.result_parsing.ResultProcessor]

        Each page's file requests are all made before anything of the page is written,
        and the page is then written and committed in one transaction. So the write
        lock is held for the writing only, never across a request, and a page whose
        file requests fail writes nothing at all, datasets included, before the error
        is raised. A search killed part way keeps the pages it had already committed.
    """

    def processor(
        facade: SearchAPIFacade, parsed_documents: tuple[ParsedDocument, ...]
    ) -> None:
        fetched = None
        if facade.search_api.raw_docs_format_tag == SOLR_FORMAT_TAG:
            fetched = fetch_solr_file_access(
                facade,
                parsed_documents,
                client=client,
                batch_size=batch_size,
                limit=limit,
                max_results=max_results,
                api_call_observer=api_call_observer,
            )

        try:
            ingested = ingest_parsed_documents(session, parsed_documents)
            if fetched is not None:
                record_solr_file_access(session, ingested, fetched)

            session.commit()
        except BaseException:
            session.rollback()
            raise

    return processor
