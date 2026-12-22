"""
The datasets we have stored, as the solver sees them

[esmporium.requirements][] defines what a catalogue is.
This identifies what datasets exist in the database which fulfil the requirement:
it answers from the [Dataset][(m).Dataset] and [DatasetVersion][(m).DatasetVersion]
rows a search saved, one entry per dataset, being the version
[find_datasets][(m).find_datasets] chose.
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from sqlmodel import Session, col, select

from esmporium.datasets import (
    DATASET_FACET_COLUMNS,
    PARENT_INFO_TRUST_ORDER,
    InformationSource,
    TimeRangeRecord,
)
from esmporium.db.parents_to_database import preferred_parent_info
from esmporium.db.results_to_database import flushed_id
from esmporium.db.schema import (
    AuxLinkStatus,
    Dataset,
    DatasetParentLink,
    DatasetRawDoc,
    DatasetVersion,
    DatasetVersionAuxLink,
    DatasetVersionBranchPoint,
    DatasetVersionParentInfo,
    DatasetVersionTimeAxis,
    DatasetVersionTimeRange,
    ParentResolution,
    ParentVersionChoice,
    RawDocVersionLink,
)
from esmporium.query import (
    PROJECT_QUERY_MAP_DEFAULT,
    facet_spec,
)
from esmporium.requirements import (
    DEFAULT_VERSION_RANK,
    AmbiguousVersions,
    AuxLookup,
    AuxStatus,
    CatalogueEntry,
    DatasetRef,
    FoundDatasets,
    OwnBranch,
    ParentDeclaration,
    ParentLookup,
    ParentStatus,
    Ranker,
    UnrecordedFacetError,
    asked_facets,
    best_by,
    choose_version_per_dataset,
    matches_facets,
)
from esmporium.requirements.dataset_ref import resolve_against
from esmporium.search.result_normalisation import (
    DEFAULT_NORMALISERS,
    VERBATIM_NORMALISERS,
    normalise_stored_document,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence

    from sqlalchemy import ColumnElement, Engine

    from esmporium.query import FacetSpec, QueryProtocol
    from esmporium.search.result_normalisation import NormaliseFunc


class UnknownDatasetVersionError(LookupError):
    """
    Raised when asked about a dataset version the database does not hold
    """

    def __init__(self, dataset_version_ids: Collection[int]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        dataset_version_ids
            The ids no version has
        """
        self.dataset_version_ids = tuple(sorted(dataset_version_ids))
        super().__init__(
            "No dataset version has id "
            f"{', '.join(map(str, self.dataset_version_ids))}."
        )


def facet_filters(
    facets: Mapping[str, tuple[str, ...]],
) -> list[ColumnElement[bool]]:
    """
    Turn facets into the `where` clauses which match them

    Several values for one facet are an `IN`, i.e. an "or", exactly as they are when
    searching and as [matches][esmporium.requirements.matches] treats them.

    A `NULL` column never matches: SQL's `IN` yields `NULL` for a `NULL` left-hand
    side, so a CMIP5 row (which has no `grid_label`) does not match
    `grid_label=("gn",)`. That is the same answer the in-memory catalogue gives, where
    `None not in ("gn",)`. A query can never ask *for* `NULL`, because facet values
    are strings.

    Parameters
    ----------
    facets
        Facet name -> the values which are acceptable. Every name must be one of
        [DATASET_FACET_COLUMNS][esmporium.datasets.DATASET_FACET_COLUMNS].

    Returns
    -------
    :
        One clause per facet, in the order `facets` gives them

    Raises
    ------
    UnrecordedFacetError
        `facets` names something which is not a column

        A caller mistake rather than a user one: the split between what SQL can answer
        and what has to be matched on the entry happens in
        [find_datasets][(m).find_datasets], so anything reaching here should already
        be a column.
    """
    not_columns = [name for name in facets if name not in DATASET_FACET_COLUMNS]
    if not_columns:
        raise UnrecordedFacetError(not_columns)

    return [col(getattr(Dataset, name)).in_(values) for name, values in facets.items()]


def _spec_for(
    project: str, project_query_map: Mapping[str, type[QueryProtocol]]
) -> FacetSpec | None:
    """
    Get the facet spec of the query class a project uses

    Parameters
    ----------
    project
        The project to look up, as [Dataset.project][(m).Dataset] records it

    project_query_map
        Mapping from projects to the query class which names their facets

    Returns
    -------
    :
        The spec, or `None` for a project `project_query_map` has no query class for

        `None` is not a failure. It means we model nothing about that project's facets,
        so *everything* its documents record is
        [other_terms][esmporium.requirements.CatalogueEntry.other_terms] territory.
    """
    for known, query_class in project_query_map.items():
        if known.lower() == project.lower():
            return facet_spec(query_class)

    return None


def _canonical_name_for(
    project: str, project_query_map: Mapping[str, type[QueryProtocol]]
) -> Mapping[str, str]:
    """
    Get the native-to-canonical facet name mapping for a project

    A flattened raw document is keyed by the facet names the API uses
    (`activity_id`, `nominal_resolution`), and an entry has to answer for the names a
    query asks with (`activity`, `resolution`). The query class a project uses
    declares exactly that mapping, so it is read off there.

    Parameters
    ----------
    project
        The project whose names to map, as [Dataset.project][(m).Dataset] records it

    project_query_map
        Mapping from projects to the query class which names their facets

    Returns
    -------
    :
        Native facet name -> canonical facet name

        Empty for a project `project_query_map` has no query class for, in which case
        nothing that project records is a facet we model.
    """
    spec = _spec_for(project, project_query_map)

    return {} if spec is None else spec.native_to_canonical


# A note for developers: the merge, and what pins its answer
#
# A dataset version is published on several data nodes and indexed by several index
# nodes, and each returns its *own* document for it. In principle those documents
# describe the same thing and agree. In practice they do not: two ESGF-NG mirrors of
# one project in `tests/test-data/search/` differ by ten field names. An entry has to
# answer one string per facet, because that is what a group key and a `prefer` ranking
# compare, so the documents are merged first-writer-wins in the order
# [_documents_by_version][(m)._documents_by_version] returns them. Only the documents
# of the version the entry is are merged: another version of the same dataset never
# fills a facet in.
#
# The cost of merging rather than taking the first document whole: the entry can end up
# asserting a combination no single node published. We merge anyway, because the
# alternative loses facets which exist -- a sparser first document would make
# `group_by` on the others silently impossible -- and because "first" is arbitrary
# rather than authoritative, so there is nothing to be faithful to. Disagreement is at
# least deterministic. If that trade is ever revisited, the thing to reach for is
# surfacing the disagreement (this repo already has the notion, in
# [UnhandledDatasetClashError][esmporium.db.UnhandledDatasetClashError] and
# [facet_differences][esmporium.db.facet_differences]) rather than discarding the data.
#
# What it means for a user: the answer is **pinned early and then stable**. "First" is
# `DatasetRawDoc.id` ascending, i.e. first ingested, and a document already stored
# keeps its row (`_get_or_create_raw_doc` dedupes on `esgf_doc_id`), so the search
# which *first found a dataset* is the one whose node describes it from then on. A
# later search reaching a different node can only add facets no stored document
# carried; it cannot overwrite one already answered. So this does not drift under you
# as you work, and the only things which legitimately change an answer are a new
# version being published and `versions` changing which version the entry is.
#
# Where it does bite is **rebuilding**. Which node answered first is the order a
# search happened to return and which endpoints were reachable that day -- see
# `stop_at_first_result` in [esmporium.search.search_single_project][], and
# [build_health_selector][esmporium.db.build_health_selector], which reorders endpoints
# per run by design. So a database rebuilt from scratch can answer differently for a
# facet no column holds, and `group_by` can split the same datasets differently. That
# makes this a reproducibility property of the store: re-searching is safe, starting
# over is what to be careful about, and a scratch database, a post-migration rebuild
# and recorded test fixtures are all separate stores in this sense.
#
# One important exception to the merge, which is not a merge at all: a format whose
# document id carries the data node (Solr: `<dataset_id>|<data_node>`) stores one row
# per node, so the merge above is what happens. A format whose id does not (STAC, where
# the id is the dataset id alone) gives both index mirrors the *same* `esgf_doc_id`, so
# the second is deduped away by `_get_or_create_raw_doc` and never stored -- whichever
# mirror arrived first is the only description there will ever be, and re-searching
# cannot repair it because the dedupe key matches. For ESGF-NG CMIP6, the east and
# west fixtures in `tests/test-data/search/` differ by eleven property names, so this
# is real rather than theoretical. (As of 2026-10-15, this only applies to CMIP6:
# the CMIP7 documents agree on their facets.) Whether that dedupe is right is an open
# question, not a settled decision.
#
# There is no sensible way around the disagreement itself on our side. The APIs should
# not disagree and we have no third source to arbitrate with; picking a winner by node,
# by `retrieved_at` or by majority vote would be a guess dressed up as a policy.
# Merging deterministically is the most we can honestly do. The disagreement is ESGF's
# to fix,
# so **if this bites you, please raise an issue at
# https://github.com/esmporium/esmporium/issues** quoting the dataset and the
# disagreeing values: we cannot ask upstream for a fix without cases.
def _facets_from_documents(
    project: str,
    documents: list[tuple[dict[str, Any], str]],
    normalisers: Mapping[str, NormaliseFunc],
    verbatim_normalisers: Mapping[str, NormaliseFunc],
    project_query_map: Mapping[str, type[QueryProtocol]],
) -> tuple[dict[str, str | None], dict[str, str | None]]:
    """
    Build an entry's two facet mappings from the raw documents describing its version

    One pass per document per mapping, over documents which have already been parsed,
    because this is the hot part of a `find`: the fetch-and-parse above it is the bulk
    of the cost and this should not add another walk of the same data.

    Parameters
    ----------
    project
        The dataset's project, which decides which of its facets we model and how
        their names translate

    documents
        The raw documents of one version, as `(parsed JSON, format tag)` pairs, in
        the order they should win: the first document to record a facet is the one
        that answers for it

    normalisers
        See [DEFAULT_NORMALISERS][esmporium.search.DEFAULT_NORMALISERS].

    verbatim_normalisers
        See [VERBATIM_NORMALISERS][esmporium.search.VERBATIM_NORMALISERS].

    project_query_map
        Mapping from projects to the query class which names their facets, used to
        translate each document's native facet names

    Returns
    -------
    :
        `(project_facets, other_terms)`, as
        [CatalogueEntry.project_facets][esmporium.requirements.CatalogueEntry.project_facets]
        and
        [CatalogueEntry.other_terms][esmporium.requirements.CatalogueEntry.other_terms]
        describe them

    Raises
    ------
    UnknownRawDocFormatTagError
        A document's format tag has no flattener in either set of normalisers
    """
    to_canonical_name = _canonical_name_for(project, project_query_map)
    spec = _spec_for(project, project_query_map)

    modelled: frozenset[str] = (
        frozenset()
        if spec is None
        else frozenset(spec.canonical_to_native) | spec.query_specific_facets
    )

    project_facets: dict[str, str | None] = {}
    other_terms: dict[str, str | None] = {}
    for raw, tag in documents:
        canonical_flat = normalise_stored_document(raw, tag, normalisers)
        # Flattened once when the two flatteners are the same function, which they are
        # for every format that does not prefix its facet names -- Solr, and so most
        # stored documents. Flattening builds a dict of every field in the document, so
        # doing it twice for the same answer is the one avoidable cost in here.
        verbatim_flat = (
            canonical_flat
            if verbatim_normalisers.get(tag) is normalisers.get(tag)
            else normalise_stored_document(raw, tag, verbatim_normalisers)
        )

        for source, destination in (
            (canonical_flat, project_facets),
            (verbatim_flat, other_terms),
        ):
            for name, value in source.items():
                # TODO future: multi-valued facets are dropped, and this is the line
                # which drops them. Both mappings hold a single string per facet,
                # because that is what a group key and a `prefer` ranking compare, so a
                # document field carrying a list of several -- or a nested object --
                # has no one value to answer with and is left out rather than guessed
                # at.
                #
                # Written as a note rather than a comment because it has a visible
                # consequence and we would rather be reminded that we foresaw it than
                # rediscover it as a bug: a genuinely multi-realm dataset
                # (`realm: ["atmos", "ocean"]`) records *no* `realm` at all, so
                # `Query(realm="atmos")` does not match it and `group_by=("realm",)`
                # cannot group it, while its single-realm sibling is fine.
                # `test_a_non_scalar_document_value_is_left_out` pins it.
                #
                # Supporting them is a feature, not a fix, and it is a bigger change
                # than it looks: a facet with several values needs deciding what a
                # group key made from it means (one group per value? one group for the
                # set?), what `matches` should do (any of them? all of them?), and
                # whether `CatalogueEntry.facet` can keep returning `str | None`. If
                # you need it, that is the shape of the issue to raise.
                if not isinstance(value, str):
                    continue

                if destination is project_facets:
                    # Canonical names only, and only facets this project models: those
                    # are the names a translated query asks with.
                    canonical = to_canonical_name.get(name, name)
                    if canonical not in modelled:
                        continue
                    name = canonical  # noqa: PLW2901 - the canonical name is the key

                # The columns answer for themselves, and `CatalogueEntry.facet` looks
                # there first, so repeating them here would be dead weight at best and
                # a second, disagreeing answer at worst. Note this excludes a *name*
                # which is a column, not a value: `variable` is dropped and
                # `variable_id` is kept, which is right -- the latter is the document's
                # own spelling and the only thing an `other_terms` lookup could use.
                if name not in DATASET_FACET_COLUMNS and name not in destination:
                    destination[name] = value

    return project_facets, other_terms


def _documents_by_version(
    session: Session, version_ids: list[int]
) -> dict[int, list[tuple[dict[str, Any], str]]]:
    """
    Get the raw documents which describe each version

    Parameters
    ----------
    session
        Session to read with

    version_ids
        The versions to get documents for

    Returns
    -------
    :
        Dataset version ID -> its documents, as `(parsed JSON, format tag)` pairs

        Ordered by document ID ascending, i.e. earliest-stored first. A version with
        no documents is absent.
    """
    if not version_ids:
        return {}

    statement = (
        select(
            RawDocVersionLink.dataset_version_id,
            DatasetRawDoc.raw_json,
            DatasetRawDoc.raw_docs_format_tag,
        )
        .join(DatasetRawDoc, col(DatasetRawDoc.id) == col(RawDocVersionLink.raw_doc_id))
        .where(col(RawDocVersionLink.dataset_version_id).in_(version_ids))
        # Several documents for one version (one per data node, typically) resolve the
        # same way every time. `DatasetRawDoc.id` ascending is first-ingested, which is
        # the order a search happened to return and which endpoint was up --
        # arbitrary, chosen for determinism within one database rather than for
        # authority. The note above [_facets_from_documents][(m)._facets_from_documents]
        # says what follows from that, and it is the thing to read before trusting a
        # facet no column holds.
        .order_by(col(DatasetRawDoc.id).asc())
    )

    found: dict[int, list[tuple[dict[str, Any], str]]] = {}
    for version_id, raw_json, tag in session.exec(statement):
        found.setdefault(version_id, []).append((json.loads(raw_json), tag))

    return found


def to_catalogue_entry(
    dataset: Dataset,
    version: DatasetVersion,
    project_facets: Mapping[str, str | None] | None = None,
    other_terms: Mapping[str, str | None] | None = None,
    facets_loaded: frozenset[str] | None = None,
) -> CatalogueEntry:
    """
    Read a stored dataset version as the solver's view of it

    The write-side mirror of this is
    [DatasetFacets][esmporium.search.DatasetFacets], which is what a parser produces
    on the way in.

    Parameters
    ----------
    dataset
        The dataset the version belongs to, which supplies the facet columns

    version
        The version the entry is, which supplies `id` and the version columns

    project_facets
        The facets we model which are not columns, as
        [CatalogueEntry.project_facets][esmporium.requirements.CatalogueEntry.project_facets]
        describes them. If `None`, the entry can answer only for its columns.

    other_terms
        The facets only a search document knows, as
        [CatalogueEntry.other_terms][esmporium.requirements.CatalogueEntry.other_terms]
        describes them. If `None`, the entry answers for none of them.

    facets_loaded
        Which facets this entry was built to answer for, as
        [CatalogueEntry.facets_loaded][esmporium.requirements.CatalogueEntry.facets_loaded]
        describes it. `None`, the default, is an entry built from everything there was
        to read, so it answers `None` for a facet it has no value for rather than
        refusing the question.

    Returns
    -------
    :
        The entry

    Raises
    ------
    ValueError
        `version.id` is `None`, i.e. the version has not been saved, or `version` is
        not a version of `dataset`

        An entry describes a version which is in the database, so it has an ID. A row
        which has not been flushed yet has no entry.
    """
    if version.id is None:
        msg = (
            "A dataset version which has not been saved has no catalogue entry: "
            f"version {version.version!r} of {dataset.id_project_specific!r} has no "
            "`id` yet. Flush or commit the row first."
        )
        raise ValueError(msg)

    if version.dataset_id != dataset.id:
        msg = (
            f"Dataset version {version.id} belongs to dataset {version.dataset_id}, "
            f"not to {dataset.id_project_specific!r} (dataset {dataset.id}), so the "
            "two cannot make one entry."
        )
        raise ValueError(msg)

    return CatalogueEntry(
        id=version.id,
        dataset_id=dataset.id,
        version=version.version,
        is_latest=version.is_latest,
        retracted=version.retracted,
        id_project_specific=dataset.id_project_specific,
        **{column: getattr(dataset, column) for column in DATASET_FACET_COLUMNS},
        project_facets={} if project_facets is None else dict(project_facets),
        other_terms={} if other_terms is None else dict(other_terms),
        facets_loaded=facets_loaded,
    )


def _entries_from_rows(  # noqa: PLR0913 - one argument per thing reading a row needs
    session: Session,
    rows: Sequence[tuple[Dataset, DatasetVersion]],
    *,
    needs_facets: Collection[str] | None,
    matched_on_entry: bool,
    normalisers: Mapping[str, NormaliseFunc],
    verbatim_normalisers: Mapping[str, NormaliseFunc],
    project_query_map: Mapping[str, type[QueryProtocol]],
) -> tuple[CatalogueEntry, ...]:
    """
    Turn stored rows into entries, reading their documents only if anybody will ask

    Shared by every lookup which hands rows back, so that a version describes itself
    the same way however it was reached -- found by a query, or arrived at by following
    a parent link.

    Parameters
    ----------
    session
        Session to read with

    rows
        The versions to describe, each with the dataset it belongs to

    needs_facets
        The facets the caller will ask the entries about, or `None` for all of them

    matched_on_entry
        Whether the caller still has matching to do against the entries

        Forces the documents to be read even when `needs_facets` would not, because a
        facet which is about to be matched on has to be there to match.

    normalisers
        How to flatten a stored raw document of each format

    verbatim_normalisers
        The same, keeping each document's own facet names

    project_query_map
        Mapping from projects to the query class which names their facets

    Returns
    -------
    :
        One entry per row, in the order given

    Raises
    ------
    UnknownRawDocFormatTagError
        A stored raw document's format tag has no flattener in `normalisers`
    """
    # `None` means the caller did not say what they would read, so everything is read
    # and the entry answers for everything it could know.
    facets_loaded = (
        None
        if needs_facets is None
        else frozenset(needs_facets) | frozenset(DATASET_FACET_COLUMNS)
    )

    documents_wanted = (
        facets_loaded is None
        or matched_on_entry
        or bool(facets_loaded - frozenset(DATASET_FACET_COLUMNS))
    )

    if not documents_wanted:
        return tuple(
            to_catalogue_entry(dataset, version, facets_loaded=facets_loaded)
            for dataset, version in rows
        )

    documents = _documents_by_version(
        session, [version.id for _, version in rows if version.id is not None]
    )

    return tuple(
        to_catalogue_entry(
            dataset,
            version,
            *_facets_from_documents(
                dataset.project,
                documents.get(version.id, []) if version.id is not None else [],
                normalisers,
                verbatim_normalisers,
                project_query_map,
            ),
        )
        for dataset, version in rows
    )


def _best_rows(
    rankers: Sequence[Ranker], rows: Sequence[tuple[Dataset, DatasetVersion]]
) -> list[tuple[Dataset, DatasetVersion]]:
    """
    Narrow one dataset's versions by some version rankers, reading no documents

    A version ranker reads a version's columns (`version`, `is_latest`, `retracted`),
    so each row is ranked as an entry built from its columns alone.
    """
    entries = [
        to_catalogue_entry(dataset, version, facets_loaded=frozenset())
        for dataset, version in rows
    ]
    kept = {entry.id for entry in best_by(rankers, entries)}
    return [row for row in rows if row[1].id in kept]


def find_datasets(  # noqa: PLR0913 - one argument per thing a find has to be told
    session: Session,
    query: QueryProtocol,
    *,
    allow_retracted: bool = False,
    version_pins: Mapping[int, str] | None = None,
    version_rank: Sequence[Ranker] = DEFAULT_VERSION_RANK,
    needs_facets: Collection[str] | None = None,
    needs_time_info: bool = False,
    normalisers: Mapping[str, NormaliseFunc] = DEFAULT_NORMALISERS,
    verbatim_normalisers: Mapping[str, NormaliseFunc] = VERBATIM_NORMALISERS,
    project_query_map: Mapping[str, type[QueryProtocol]] = PROJECT_QUERY_MAP_DEFAULT,
) -> FoundDatasets:
    """
    Find every stored dataset which matches a query, as the version which speaks for it

    The version is chosen here, once, by
    [choose_version_per_dataset][esmporium.requirements.choose_version_per_dataset]:
    retracted versions dropped unless allowed, a pinned dataset kept to its pinned
    version, then the newest of what is left. Each entry *is* that version, and
    everything read from it afterwards -- its documents, its parent, and the facts
    recorded about it -- is that version's.

    Why there is no way to ask the search for one version: see
    [to_search_plan][esmporium.search.to_search_plan]. Every version an index holds is
    saved, and the choice is made here.

    The session-level primitive behind
    [DatabaseCatalogue.find][(m).DatabaseCatalogue], for a caller who wants one
    transaction across a whole solve rather than one per `find`.

    Parameters
    ----------
    session
        Session to read with

    query
        Query to match, in any query style

    allow_retracted
        Whether retracted versions count. A dataset with no version which counts is
        not found.

    version_pins
        Dataset ID -> the only version of it which counts

    version_rank
        How to choose between the versions of one dataset. A dataset whose
        versions are still tied after every ranker is listed in `ambiguous`.

    needs_facets
        The facets the caller will ask the entries about. See
        [Catalogue.find][esmporium.requirements.Catalogue.find], which this implements.

    normalisers
        See [DEFAULT_NORMALISERS][esmporium.search.DEFAULT_NORMALISERS].

    verbatim_normalisers
        See [VERBATIM_NORMALISERS][esmporium.search.VERBATIM_NORMALISERS].

    project_query_map
        Mapping from projects to the query class which names their facets, used to
        translate a stored document's native facet names into the canonical ones a
        query asks with

    Returns
    -------
    :
        One entry per matching dataset it could settle, being its chosen version,
        ordered by [Dataset.id][(m).Dataset], which is the order the datasets were
        first saved in; beside them, the datasets it could not settle and the pins it
        could not honour. See
        [FoundDatasets][esmporium.requirements.FoundDatasets].

        Each entry answers for `needs_facets` and for its columns; see
        [CatalogueEntry.facets_loaded][esmporium.requirements.CatalogueEntry.facets_loaded]
        for what it does when asked about anything else.

    Raises
    ------
    ClashingFacetsError
        `query` sets the same facet in more than one place

    UnknownRawDocFormatTagError
        A stored raw document's format tag has no flattener in `normalisers`
    """
    asked = asked_facets(query)
    # Only modelled facets can become SQL, and only the ones which are columns. A
    # facet from `other_terms` cannot: its name is the search API's spelling, and
    # mapping that back to a column is exactly the translation `other_terms` exists to
    # avoid. So a leaf constrained *only* through `other_terms` pulls every row the
    # versions filter allows, and their documents with it, which is the expensive
    # shape to know about.
    column_facets = {
        name: values
        for name, values in asked.modelled.items()
        if name in DATASET_FACET_COLUMNS
    }
    matched_on_entry = bool(asked.literal) or any(
        name not in DATASET_FACET_COLUMNS for name in asked.modelled
    )

    statement = (
        select(Dataset, DatasetVersion)
        .join(DatasetVersion, col(DatasetVersion.dataset_id) == col(Dataset.id))
        .where(*facet_filters(column_facets))
    )

    # Every version of every matching dataset, retracted ones included: a pin on a
    # retracted version has to be told apart from a pin on one we never held. By
    # dataset ID, which is the order the datasets were saved in, so the result is
    # stable; then by version ID, so that two versions carrying one version string
    # resolve the same way every time.
    by_dataset: dict[int, list[tuple[Dataset, DatasetVersion]]] = {}
    for dataset, version in session.exec(
        statement.order_by(col(Dataset.id), col(DatasetVersion.id))
    ):
        by_dataset.setdefault(flushed_id(dataset), []).append((dataset, version))

    choice = choose_version_per_dataset(
        by_dataset.items(),
        version_of=lambda row: row[1].version,
        retracted_of=lambda row: row[1].retracted,
        allow_retracted=allow_retracted,
        version_pins=version_pins,
        best=lambda rows: _best_rows(version_rank, rows),
    )

    def entries_of(
        rows: Sequence[tuple[Dataset, DatasetVersion]],
    ) -> tuple[CatalogueEntry, ...]:
        entries = list(
            _entries_from_rows(
                session,
                rows,
                needs_facets=needs_facets,
                matched_on_entry=matched_on_entry,
                normalisers=normalisers,
                verbatim_normalisers=verbatim_normalisers,
                project_query_map=project_query_map,
            )
        )
        if matched_on_entry:
            # Matched here rather than in SQL, by the same function the in-memory
            # catalogue uses, so that a facet only a raw document knows about is
            # answered identically whichever catalogue is asked. Nothing here raises:
            # a facet an entry cannot answer for reads as `None` and so does not
            # match, which is what makes the answer the same whether or not any row
            # got far enough to be asked.
            entries = [entry for entry in entries if matches_facets(asked, entry)]

        if needs_time_info:
            return with_time_ranges(session, entries)

        return tuple(entries)

    ambiguous = []
    for dataset_id, rows in choice.ambiguous:
        versions = entries_of(rows)
        if versions:
            ambiguous.append(AmbiguousVersions(dataset_id, versions))

    return FoundDatasets(entries_of(choice.chosen), ambiguous, choice.unhonoured_pins)


PARENT_STATUS_BY_RESOLUTION: Mapping[ParentResolution, ParentStatus] = {
    ParentResolution.RESOLVED: ParentStatus.FOUND,
    ParentResolution.NO_PARENT_DECLARED: ParentStatus.ROOT,
    ParentResolution.UNRESOLVED: ParentStatus.UNRESOLVED,
    ParentResolution.NOT_ON_ESGF: ParentStatus.PARENT_NOT_FOUND,
    ParentResolution.VARIABLE_NOT_PUBLISHED: ParentStatus.VARIABLE_MISSING,
}
"""
How a stored parent row's state reads to a requirement

Two vocabularies for one idea, kept apart because
[ParentResolution][esmporium.db.schema.ParentResolution] is a *stored* enum -- its
members are strings in the database, and a requirement must not be coupled to them --
and because the requirements side needs two answers this one cannot give. Neither
[NOT_LOOKED_FOR][esmporium.requirements.ParentStatus.NOT_LOOKED_FOR] nor
[NO_USABLE_VERSION][esmporium.requirements.ParentStatus.NO_USABLE_VERSION] is in here:
the first is the absence of a row and so has nothing to map from, and the second is
about the lookup's version filter rather than about what was recorded.
"""

_SOURCE_PHRASES: Mapping[InformationSource, str] = {
    InformationSource.SEARCH_RECORD: "parent published in the search index",
    InformationSource.GLOBAL_ATTRIBUTES: "parent read from a file header",
    InformationSource.FIX: "parent supplied by a fix of ours",
}
"""
How to describe where a parent fact came from, for a person reading an explanation
"""

_VERSION_CHOICE_PHRASES: Mapping[ParentVersionChoice, str] = {
    ParentVersionChoice.ONLY_VERSION: "",
    ParentVersionChoice.CHILD_VERSION: (
        "parent release matched the child's version string"
    ),
    ParentVersionChoice.DEFAULTED_TO_NEWEST: (
        "parent release defaulted to the newest we hold"
    ),
    ParentVersionChoice.CHOSEN: "parent release picked by a version chooser",
    ParentVersionChoice.FIXED: "parent release set by a parent-version fix",
}
"""
How to describe which release of the parent was used, for a person reading

[ONLY_VERSION][esmporium.db.schema.ParentVersionChoice.ONLY_VERSION] maps to nothing to
say, deliberately: we hold one release, so nothing was decided and a phrase would imply
otherwise. The others were all decisions of some kind, and which kind is worth
seeing -- a chain which rests on
[DEFAULTED_TO_NEWEST][esmporium.db.schema.ParentVersionChoice.DEFAULTED_TO_NEWEST]
rests on a rule of ours.
"""


class ParentLinkMissingError(RuntimeError):
    """
    A parent row says it was resolved and no link records what to
    """

    def __init__(self, parent_info_id: int | None, dataset_version_id: int) -> None:
        """
        Initialise the error

        Parameters
        ----------
        parent_info_id
            ID of the parent row which says it resolved

        dataset_version_id
            ID of the dataset version it belongs to
        """
        self.parent_info_id = parent_info_id
        self.dataset_version_id = dataset_version_id
        super().__init__(
            f"Parent row {parent_info_id} (for dataset version {dataset_version_id}) "
            "is marked resolved, but no link records which dataset it resolved to. "
            "These are written together and cannot disagree, so this is a bug in "
            "esmporium rather than something to work around. Please raise an issue at "
            "https://github.com/esmporium/esmporium/issues quoting those two IDs."
        )


def _parent_provenance(
    info: DatasetVersionParentInfo, link: DatasetParentLink | None
) -> str:
    """
    Describe how a parent came to be this dataset version's parent

    Parameters
    ----------
    info
        The parent row which was believed

    link
        The link it resolved to, if it resolved

    Returns
    -------
    :
        A phrase for a person to read, or an empty string if there is nothing to add
    """
    said = [_SOURCE_PHRASES.get(info.source, f"parent from {info.source!r}")]
    if link is not None:
        said.append(
            _VERSION_CHOICE_PHRASES.get(
                link.version_choice, f"release {link.version_choice!r}"
            )
        )

    return "; ".join(phrase for phrase in said if phrase)


def parent_of_version(  # noqa: PLR0913 - one argument per thing reading a row needs
    session: Session,
    entry: CatalogueEntry,
    *,
    allow_retracted: bool = False,
    needs_facets: Collection[str] | None = None,
    needs_time_info: bool = False,
    normalisers: Mapping[str, NormaliseFunc] = DEFAULT_NORMALISERS,
    verbatim_normalisers: Mapping[str, NormaliseFunc] = VERBATIM_NORMALISERS,
    project_query_map: Mapping[str, type[QueryProtocol]] = PROJECT_QUERY_MAP_DEFAULT,
) -> ParentLookup:
    """
    Get the dataset version a stored dataset version branched from

    The parent's version is the one its
    [DatasetParentLink][esmporium.db.schema.DatasetParentLink] records, i.e. the one
    [find_parents_by_id][esmporium.db.find_parents_by_id] chose (with its
    `version_chooser`) and then climbed from, so it is the release whose own parent is
    recorded. `allow_retracted` is a check on that release rather than a choice of
    another.

    The session-level primitive behind
    [DatabaseCatalogue.parent_of][(m).DatabaseCatalogue.parent_of], for a caller who
    wants one transaction across a whole solve.

    Parameters
    ----------
    session
        Session to read with

    entry
        Version whose parent is wanted. Only its `id` is read.

    allow_retracted
        Whether a retracted parent version counts. A recorded parent version which is
        retracted, when that is not allowed, is
        [NO_USABLE_VERSION][esmporium.requirements.ParentStatus.NO_USABLE_VERSION].

    needs_facets
        The facets the caller will ask the parent about

    normalisers
        How to flatten a stored raw document of each format

    verbatim_normalisers
        The same, keeping each document's own facet names

    project_query_map
        Mapping from projects to the query class which names their facets

    Returns
    -------
    :
        The parent, or which situation was met. See
        [ParentStatus][esmporium.requirements.ParentStatus].

    Raises
    ------
    ParentLinkMissingError
        A parent row is marked resolved and no link records what to
    """
    rows = list(
        session.exec(
            select(DatasetVersionParentInfo).where(
                col(DatasetVersionParentInfo.dataset_version_id) == entry.id
            )
        )
    )
    preferred = preferred_parent_info(rows, PARENT_INFO_TRUST_ORDER)
    if preferred is None:
        return ParentLookup(ParentStatus.NOT_LOOKED_FOR)

    # `UNRESOLVED` for a resolution this version does not know about -- a database
    # written by a later one, say. Of the six answers it is the only one which invites
    # looking again rather than closing the question, which is the right thing to say
    # about a state we cannot read.
    status = PARENT_STATUS_BY_RESOLUTION.get(
        preferred.resolution, ParentStatus.UNRESOLVED
    )
    if status is not ParentStatus.FOUND:
        return ParentLookup(status, provenance=_parent_provenance(preferred, None))

    # Found by the preferred row's own ID rather than by `child_dataset_version_id`,
    # which is **not** unique: a fix arriving after a header row was already linked
    # leaves the older link in place beside the new one. Selecting on the child version
    # would pick between them arbitrarily, which would quietly undo the precedence just
    # applied.
    link = session.exec(
        select(DatasetParentLink).where(
            DatasetParentLink.parent_info_id == preferred.id
        )
    ).first()
    if link is None:
        raise ParentLinkMissingError(preferred.id, entry.id)

    statement = (
        select(Dataset, DatasetVersion)
        .join(DatasetVersion, col(DatasetVersion.dataset_id) == col(Dataset.id))
        .where(col(DatasetVersion.id) == link.parent_dataset_version_id)
    )
    if not allow_retracted:
        statement = statement.where(col(DatasetVersion.retracted).is_(False))

    parent_rows = list(session.exec(statement))
    if not parent_rows:
        return ParentLookup(
            ParentStatus.NO_USABLE_VERSION,
            provenance=_parent_provenance(preferred, link),
        )

    (parent,) = _entries_from_rows(
        session,
        parent_rows,
        needs_facets=needs_facets,
        matched_on_entry=False,
        normalisers=normalisers,
        verbatim_normalisers=verbatim_normalisers,
        project_query_map=project_query_map,
    )

    if not needs_time_info:
        return ParentLookup(
            ParentStatus.FOUND,
            parent=parent,
            provenance=_parent_provenance(preferred, link),
        )

    # Keyed on the believed parent-info row, as the link is, so a fix's row answers
    # with the branch point derived from the fix and not from the header it corrects.
    branch_points = session.exec(
        select(DatasetVersionBranchPoint)
        .where(DatasetVersionBranchPoint.parent_info_id == preferred.id)
        .order_by(col(DatasetVersionBranchPoint.id))
    )
    (parent,) = with_time_ranges(session, (parent,))

    return ParentLookup(
        ParentStatus.FOUND,
        parent=parent,
        provenance=_parent_provenance(preferred, link),
        branch_points=tuple(each.to_branch_point() for each in branch_points),
    )


def with_time_ranges(
    session: Session, entries: Iterable[CatalogueEntry]
) -> tuple[CatalogueEntry, ...]:
    """
    Fill in what is recorded about the time of each entry's version

    One query for all of them, however many there are.

    Parameters
    ----------
    session
        The session to read with

    entries
        The entries to fill in

    Returns
    -------
    :
        The entries, in the order given, each carrying every
        [DatasetVersionTimeRange][(m).DatasetVersionTimeRange] row of its version as
        [time_ranges][esmporium.requirements.CatalogueEntry.time_ranges], which is
        empty where nothing is recorded
    """
    entries = tuple(entries)
    records: dict[int, list[TimeRangeRecord]] = defaultdict(list)
    for row in session.exec(
        select(DatasetVersionTimeRange)
        .where(
            col(DatasetVersionTimeRange.dataset_version_id).in_(
                [entry.id for entry in entries]
            )
        )
        .order_by(col(DatasetVersionTimeRange.id))
    ):
        records[row.dataset_version_id].append(row.to_record())

    own = own_branches(session, [entry.id for entry in entries])

    return tuple(
        replace(
            entry,
            time_ranges=tuple(records.get(entry.id, ())),
            own_branch=own[entry.id],
        )
        for entry in entries
    )


AXIS_TRUST_ORDER = (InformationSource.FIX, InformationSource.VARIABLE_ATTRIBUTES)
"""Which recorded time axis of a version to believe, most trusted first"""


def own_branches(
    session: Session, dataset_version_ids: Sequence[int]
) -> dict[int, OwnBranch]:
    """
    Get what each version says about where it branched, from its own metadata alone

    Two queries for all of them, however many there are. Nothing about a parent is
    read: no link and no parent's data, so this answers before
    [find_parents_by_id][esmporium.db.find_parents_by_id] has run.

    Parameters
    ----------
    session
        The session to read with

    dataset_version_ids
        The versions

    Returns
    -------
    :
        One [OwnBranch][esmporium.requirements.OwnBranch] per version

        Whether it has a parent is the believed parent-info row's answer.
        `branch_time_in_child` is the first stated in trust order, so a fix which is
        silent about it keeps what the header said. The axis is the believed
        recorded time axis.
    """
    infos: dict[int, list[DatasetVersionParentInfo]] = defaultdict(list)
    for info in session.exec(
        select(DatasetVersionParentInfo).where(
            col(DatasetVersionParentInfo.dataset_version_id).in_(dataset_version_ids)
        )
    ):
        infos[info.dataset_version_id].append(info)

    axes: dict[int, dict[InformationSource, DatasetVersionTimeAxis]] = defaultdict(dict)
    for axis_row in session.exec(
        select(DatasetVersionTimeAxis)
        .where(col(DatasetVersionTimeAxis.dataset_version_id).in_(dataset_version_ids))
        .order_by(col(DatasetVersionTimeAxis.id))
    ):
        axes[axis_row.dataset_version_id].setdefault(
            InformationSource(axis_row.source), axis_row
        )

    answers: dict[int, OwnBranch] = {}
    for version_id in dataset_version_ids:
        rows = infos.get(version_id, [])
        believed = preferred_parent_info(rows, PARENT_INFO_TRUST_ORDER)
        believed_axis = next(
            (
                axes[version_id][source]
                for source in AXIS_TRUST_ORDER
                if source in axes.get(version_id, {})
            ),
            None,
        )
        axis = None if believed_axis is None else believed_axis.to_time_axis()
        if believed is None:
            answers[version_id] = OwnBranch(ParentDeclaration.NOT_READ, axis=axis)
            continue

        trusted = sorted(
            rows,
            key=lambda row: (
                PARENT_INFO_TRUST_ORDER.index(row.source)
                if row.source in PARENT_INFO_TRUST_ORDER
                else len(PARENT_INFO_TRUST_ORDER)
            ),
        )
        answers[version_id] = OwnBranch(
            declaration=(
                ParentDeclaration.NO_PARENT
                if believed.resolution == ParentResolution.NO_PARENT_DECLARED
                else ParentDeclaration.PARENT
            ),
            header_read=any(
                row.source
                in (InformationSource.GLOBAL_ATTRIBUTES, InformationSource.FIX)
                for row in rows
            ),
            branch_time_in_child=next(
                (
                    row.branch_time_in_child
                    for row in trusted
                    if row.branch_time_in_child is not None
                ),
                None,
            ),
            axis=axis,
        )

    return answers


def aux_of_version(  # noqa: PLR0913 - one argument per thing reading a row needs
    session: Session,
    entry: CatalogueEntry,
    variable: str,
    *,
    allow_retracted: bool = False,
    needs_facets: Collection[str] | None = None,
    normalisers: Mapping[str, NormaliseFunc] = DEFAULT_NORMALISERS,
    verbatim_normalisers: Mapping[str, NormaliseFunc] = VERBATIM_NORMALISERS,
    project_query_map: Mapping[str, type[QueryProtocol]] = PROJECT_QUERY_MAP_DEFAULT,
) -> AuxLookup:
    """
    Get the aux version a data version's recorded link names, for one aux variable

    The session-level primitive behind
    [DatabaseCatalogue.aux_of][(m).DatabaseCatalogue.aux_of].

    Parameters
    ----------
    session
        Session to read with

    entry
        The data version. Only its `id` is read.

    variable
        The aux variable

    allow_retracted
        Whether a retracted linked aux version counts

    needs_facets
        The facets the caller will ask the aux about

    normalisers
        How to flatten a stored raw document of each format

    verbatim_normalisers
        The same, keeping each document's own facet names

    project_query_map
        Mapping from projects to the query class which names their facets

    Returns
    -------
    :
        What the link says. See [AuxStatus][esmporium.requirements.AuxStatus].
    """
    link = session.exec(
        select(DatasetVersionAuxLink).where(
            col(DatasetVersionAuxLink.dataset_version_id) == entry.id,
            col(DatasetVersionAuxLink.aux_variable) == variable,
        )
    ).one_or_none()
    if link is None:
        return AuxLookup(AuxStatus.NOT_LOOKED_FOR)

    if link.status == AuxLinkStatus.NONE_FOUND:
        return AuxLookup(AuxStatus.NONE_FOUND, basis=link.basis)

    if link.status == AuxLinkStatus.AMBIGUOUS:
        return AuxLookup(
            AuxStatus.AMBIGUOUS,
            basis=link.basis,
            tied=tuple(json.loads(link.tied_dataset_version_ids)),
        )

    rows = list(
        session.exec(
            select(Dataset, DatasetVersion)
            .join(DatasetVersion, col(DatasetVersion.dataset_id) == col(Dataset.id))
            .where(col(DatasetVersion.id) == link.aux_dataset_version_id)
        )
    )
    (aux,) = _entries_from_rows(
        session,
        rows,
        needs_facets=needs_facets,
        matched_on_entry=False,
        normalisers=normalisers,
        verbatim_normalisers=verbatim_normalisers,
        project_query_map=project_query_map,
    )
    if aux.retracted and not allow_retracted:
        return AuxLookup(AuxStatus.NO_USABLE_VERSION, aux, basis=link.basis)

    return AuxLookup(AuxStatus.FOUND, aux, basis=link.basis)


def resolve_dataset_ref(session: Session, ref: DatasetRef) -> int:
    """
    Get the ID of the one stored dataset a ref names

    Parameters
    ----------
    session
        Session to read with

    ref
        The ref

    Returns
    -------
    :
        Its [Dataset.id][(m).Dataset]

    Raises
    ------
    DatasetRefNotFoundError
        It names no dataset, or several

    DatasetRefMismatchError
        Its ID names a dataset its filters do not
    """
    statement = select(Dataset)
    if ref.id is not None:
        statement = statement.where(col(Dataset.id) == ref.id)
    else:
        statement = statement.where(
            *(
                col(getattr(Dataset, name)) == value
                for name, value in ref.filters().items()
            )
        )

    return resolve_against(
        ref,
        {
            flushed_id(dataset): {
                name: getattr(dataset, name) for name in DATASET_FACET_COLUMNS
            }
            for dataset in session.exec(statement)
        },
    )


@dataclass(frozen=True)
class DatabaseCatalogue:
    """
    A [Catalogue][esmporium.requirements.Catalogue] backed by our own database

    Answers from the [Dataset][(m).Dataset] and [DatasetVersion][(m).DatasetVersion]
    rows a search saved, one entry per dataset, being the version
    [find_datasets][(m).find_datasets] chose, so
    [solve][esmporium.requirements.solve] can be run against everything found so far.
    Run the same requirement
    again tomorrow and the difference between the two
    [SolveResult][esmporium.requirements.SolveResult]s is what changed.

    One limit to know before **rebuilding** a database: for a facet no column holds,
    the answer comes from whichever of a dataset's stored search documents was
    ingested first, and ESGF's index nodes do not always agree. Searching again is
    safe -- a stored document keeps its place, so an answer can be added but not
    changed -- but a store built from scratch may have a different node answering
    first, and so a different value for such a facet and a different `group_by`
    split. The disagreement is upstream of us and we have no way to arbitrate it; the
    note above `_facets_from_documents` in this module explains what we do instead
    and why. **If it bites you, please raise an issue at
    https://github.com/esmporium/esmporium/issues** quoting the dataset and the
    values, so we can take it to ESGF.
    """

    engine: Engine
    """The database to read from"""

    normalisers: Mapping[str, NormaliseFunc] = field(
        default_factory=lambda: DEFAULT_NORMALISERS
    )
    """
    How to flatten a stored raw document of each format, when filling `project_facets`

    See [DEFAULT_NORMALISERS][esmporium.search.DEFAULT_NORMALISERS]. The default covers
    the search APIs we ship. Override it if you bypassed our facades with a search API
    of your own, whose documents carry your own format tag.
    """

    verbatim_normalisers: Mapping[str, NormaliseFunc] = field(
        default_factory=lambda: VERBATIM_NORMALISERS
    )
    """
    The same, but keeping each document's own facet names, when filling `other_terms`

    See [VERBATIM_NORMALISERS][esmporium.search.VERBATIM_NORMALISERS]. Override this
    alongside `normalisers` for a search API of your own.
    """

    project_query_map: Mapping[str, type[QueryProtocol]] = field(
        default_factory=lambda: PROJECT_QUERY_MAP_DEFAULT
    )
    """
    Mapping from projects to the query class which names their facets

    Used to translate a stored document's native facet names (`activity_id`) into the
    canonical ones a query asks with (`activity`), when filling
    [CatalogueEntry.project_facets][esmporium.requirements.CatalogueEntry.project_facets],
    and to decide which of its facets we model at all. Override it for a project whose
    query class is your own; for a project which is not in here we model nothing, so
    everything its documents record is reachable only through `other_terms`.
    """

    def find(  # noqa: PLR0913 - one argument per thing a find has to be told
        self,
        query: QueryProtocol,
        *,
        allow_retracted: bool = False,
        version_pins: Mapping[int, str] | None = None,
        version_rank: Sequence[Ranker] = DEFAULT_VERSION_RANK,
        needs_facets: Collection[str] | None = None,
        needs_time_info: bool = False,
    ) -> FoundDatasets:
        """
        Find every stored dataset which matches a query, as one version of each

        See [find_datasets][(m).find_datasets], which this calls, for which version.

        A session per call, deliberately. A held session would hold a transaction, and
        a transaction's snapshot is the wrong thing here: a catalogue opened before a
        search ran would not see what that search just saved, which is exactly the
        question this exists to answer. Use [find_datasets][(m).find_datasets] if you
        do want one transaction across a whole solve.

        [solve][esmporium.requirements.solve] calls this once per distinct question a
        requirement asks, so one solve reads this database once per leaf however many
        groups it finds, and sees one state of it throughout.

        Parameters
        ----------
        query
            Query to match, in any query style

        allow_retracted
            Whether retracted versions count

        version_pins
            Dataset ID -> the only version of it which counts

        version_rank
            How to choose between the versions of one dataset

        needs_facets
            The facets the caller will ask the entries about. See
            [Catalogue.find][esmporium.requirements.Catalogue.find].

            Naming nothing but columns is what makes a lookup cheap here: the stored
            search documents are not opened at all.

        needs_time_info
            Whether to load what is recorded about each version's time. See
            [Catalogue.find][esmporium.requirements.Catalogue.find].

        Returns
        -------
        :
            See [find_datasets][(m).find_datasets]

        Raises
        ------
        ClashingFacetsError
            `query` sets the same facet in more than one place
        """
        with Session(self.engine) as session:
            return find_datasets(
                session,
                query,
                allow_retracted=allow_retracted,
                version_pins=version_pins,
                version_rank=version_rank,
                needs_facets=needs_facets,
                needs_time_info=needs_time_info,
                normalisers=self.normalisers,
                verbatim_normalisers=self.verbatim_normalisers,
                project_query_map=self.project_query_map,
            )

    def aux_of(
        self,
        entry: CatalogueEntry,
        variable: str,
        *,
        allow_retracted: bool = False,
        needs_facets: Collection[str] | None = None,
    ) -> AuxLookup:
        """
        Get the aux version a data version's recorded link names

        See [aux_of_version][(m).aux_of_version], which this calls.

        Parameters
        ----------
        entry
            The data version

        variable
            The aux variable

        allow_retracted
            Whether a retracted linked aux version counts

        needs_facets
            The facets the caller will ask the aux about

        Returns
        -------
        :
            What the link says
        """
        with Session(self.engine) as session:
            return aux_of_version(
                session,
                entry,
                variable,
                allow_retracted=allow_retracted,
                needs_facets=needs_facets,
                normalisers=self.normalisers,
                verbatim_normalisers=self.verbatim_normalisers,
                project_query_map=self.project_query_map,
            )

    def resolve(self, ref: DatasetRef) -> int:
        """
        Get the ID of the one stored dataset a ref names

        Parameters
        ----------
        ref
            The ref

        Returns
        -------
        :
            Its [Dataset.id][(m).Dataset]

        Raises
        ------
        DatasetRefNotFoundError
            It names no dataset, or several

        DatasetRefMismatchError
            Its ID names a dataset its filters do not
        """
        with Session(self.engine) as session:
            return resolve_dataset_ref(session, ref)

    def parent_of(
        self,
        entry: CatalogueEntry,
        *,
        allow_retracted: bool = False,
        needs_facets: Collection[str] | None = None,
        needs_time_info: bool = False,
    ) -> ParentLookup:
        """
        Get the version a version branched from, out of the stored parent links

        See [parent_of_version][(m).parent_of_version], which this calls.

        Parameters
        ----------
        entry
            Version whose parent is wanted

        allow_retracted
            Whether a retracted parent version counts, as a check on the version the
            link records

        needs_facets
            The facets the caller will ask the parent about

        needs_time_info
            Whether to load what is recorded about the parent's time, and where
            `entry` branched from it. See
            [Catalogue.parent_of][esmporium.requirements.Catalogue.parent_of].

        Returns
        -------
        :
            The parent, or which situation was met

        Raises
        ------
        ParentLinkMissingError
            A parent row is marked resolved and no link records what to
        """
        with Session(self.engine) as session:
            return parent_of_version(
                session,
                entry,
                allow_retracted=allow_retracted,
                needs_facets=needs_facets,
                needs_time_info=needs_time_info,
                normalisers=self.normalisers,
                verbatim_normalisers=self.verbatim_normalisers,
                project_query_map=self.project_query_map,
            )


def report_unsettled(found: FoundDatasets, logger: logging.Logger) -> FoundDatasets:
    """
    Log what a lookup could not settle, for a caller which goes on without it

    The by-query helpers skip a dataset whose versions nothing chose between, and
    a pinned dataset whose pinned version could not be used. A solve reports both in
    its result; these have no result to put them in, so they are warnings.

    Parameters
    ----------
    found
        What a lookup found

    logger
        Where to log

    Returns
    -------
    :
        `found`, unchanged, so this wraps a call
    """
    for each in found.ambiguous:
        logger.warning(
            "skipped dataset #%s: it has several versions left (%s) and nothing "
            "chooses between them",
            each.dataset_id,
            ", ".join(entry.version for entry in each.versions),
            extra={
                "dataset_id": each.dataset_id,
                "versions": [entry.version for entry in each.versions],
            },
        )

    for pin in found.unhonoured_pins:
        logger.warning(
            "skipped dataset #%s: it is pinned to %s, which %s",
            pin.dataset_id,
            pin.version,
            pin.reason,
            extra={"dataset_id": pin.dataset_id, "version": pin.version},
        )

    return found
