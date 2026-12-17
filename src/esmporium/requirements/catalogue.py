"""
What the solver needs to know about the datasets available

Throughout this package, *the solver* means the part which takes an analysis's
requirement and works out which datasets satisfy it, and which are missing.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Generic, Protocol, TypeVar

from esmporium.datasets import (
    DATASET_FACET_COLUMNS,
    BranchPoint,
    TimeAxis,
    TimeRangeRecord,
    bare_version,
    newest_first,
)
from esmporium.query import (
    CANONICAL_FACETS,
    ClashingFacetsError,
    QueryCanonical,
    QueryProtocol,
    to_canonical,
)
from esmporium.requirements.dataset_ref import DatasetRef, resolve_against
from esmporium.requirements.ranking import DEFAULT_VERSION_RANK, Ranker, best_by


# A note for developers:
# This looks like a duplicate of
# [UnaskableFacetError][esmporium.search.UnaskableFacetError] and is not one.
# That error is an `AssertionError`: reaching it means a request was
# built naming a facet a query style has no parameter for, i.e. a guard was bypassed
# and the bug is ours. This one is a `ValueError`, because asking is reasonable and
# the answer is simply no: `Query(realm="atmos")` is a fair question that a catalogue
# which did not fill `project_facets` cannot answer.
#
# The two also describe different things. `UnaskableFacetError` is about *names*,
# whether a query style has a parameter for a facet. This is about *recorded values*,
# whether one stored dataset knows a facet -- hence "unrecorded". Search has no
# equivalent, because it asks an API and the API either knows the parameter or errors;
# "what does this stored row know?" only exists on this side of the boundary.
#
# Matching no longer raises this: [CatalogueEntry.facet][(m).CatalogueEntry.facet]
# answers `None` for a facet an entry does not know, so a query naming one finds
# nothing rather than erroring (see the note above [Catalogue][(m).Catalogue]).
# What is left is the one case which really is a caller mistake:
# [facet_filters][esmporium.db.facet_filters] builds SQL and is handed something which
# is not a column, which means the column/non-column split one level up has gone wrong.
#
# There is a third in the family, [UnloadedFacetError][(m).UnloadedFacetError] below,
# and the three divide cleanly by what they are about. `UnaskableFacetError` is about
# *names*: no query style has a parameter for this one. This one is about *recorded
# values*: no stored dataset records this facet, so there is nothing to select on.
# `UnloadedFacetError` is about *what was read*: the facet may well be recorded, and
# this entry was built without looking, because whoever asked said they would not need
# it.
class UnrecordedFacetError(ValueError):
    """Raised when an entry does not know a facet it was asked about."""

    def __init__(self, facets: Iterable[str], entry_id: int | None = None) -> None:
        """
        Initialise the error

        Parameters
        ----------
        facets
            The facets the entry does not know

        entry_id
            ID of the entry which was asked, if there was one
        """
        self.facets = tuple(sorted(facets))
        self.entry_id = entry_id
        asked = f" (asked of entry {entry_id})" if entry_id is not None else ""
        recorded = ", ".join(DATASET_FACET_COLUMNS)
        super().__init__(
            f"Cannot select datasets on {', '.join(self.facets)}{asked}: "
            f"every dataset records {recorded}. "
            "For project-specific facets (e.g. CMIP5 `product`), "
            "or facets we can search but do not store "
            "(e.g. `activity`, `realm` and `resolution`), "
            "the catalogue has to put it in each entry's `project_facets`; "
            "for a facet only a search document knows, in `other_terms`."
        )


class UnloadedFacetError(ValueError):
    """Raised when an entry was built without reading the facet it is asked about."""

    def __init__(
        self, facets: Iterable[str], loaded: Iterable[str], entry_id: int
    ) -> None:
        """
        Initialise the error

        Parameters
        ----------
        facets
            The facets the entry was not built to answer for

        loaded
            The facets it was built for, i.e. its
            [CatalogueEntry.facets_loaded][(m).CatalogueEntry.facets_loaded]

        entry_id
            ID of the entry which was asked
        """
        self.facets = tuple(sorted(facets))
        self.loaded = tuple(sorted(loaded))
        self.entry_id = entry_id
        asked = ", ".join(self.facets)
        super().__init__(
            f"Entry {entry_id} was not built to answer for {asked}. "
            f"The facets it was built for are {', '.join(self.loaded)}. "
            "A lookup was told that only those would be read, so the stored search "
            "documents, which are where a facet no column holds is recorded, were not "
            f"read for this entry. Ask the catalogue again with `needs_facets` "
            f"including {asked}; from a solve, name the facet in the requirement -- in "
            "a leaf's query, `where`, `group_by`, `group_by_other_terms`, `prefer` or "
            "`prefer_other_terms` -- and solving will load it."
        )


class UnloadedTimeInfoError(ValueError):
    """
    Raised when an entry was built without reading what is recorded about its time
    """

    def __init__(self, entry_id: int) -> None:
        """
        Initialise the error

        Parameters
        ----------
        entry_id
            ID of the entry which was asked
        """
        self.entry_id = entry_id
        super().__init__(
            f"Entry {entry_id} was built without reading what is recorded about its "
            "time, so it cannot say what its data spans. Ask the catalogue again with "
            "`needs_time_info=True`; from a solve, this is a bug in the solver, which "
            "asks for it whenever a constraint reads time (see "
            "`esmporium.requirements.reads_time_info`)."
        )


class DuplicateEntryIDError(ValueError):
    """
    Two or more of a catalogue's entries share an ID

    Not to be confused with
    [UnhandledDatasetClashError][esmporium.db.UnhandledDatasetClashError],
    which is about the *data*: two rows our dataset model cannot tell apart, where
    the fix is to work out which facet we are missing.
    This is about the *code*: an ID identifies one row, so a catalogue which repeats
    one has been built wrongly.
    It cannot arise from the database, where `id` is
    [DatasetVersion.id][esmporium.db.schema.DatasetVersion.id], a primary key.
    """

    def __init__(self, collisions: Mapping[int, int]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        collisions
            Repeated ID -> how many of the catalogue's entries carry it
        """
        self.collisions = dict(sorted(collisions.items()))
        listed = "; ".join(
            f"id {entry_id} is used by {count} entries"
            for entry_id, count in self.collisions.items()
        )
        super().__init__(
            f"A catalogue's entries must have unique IDs, but {listed}. "
            "An ID identifies one dataset version, "
            "so a repeat makes two entries indistinguishable. "
            "This is a mistake in whatever built the catalogue: "
            "read from the database, `id` is a primary key and cannot repeat. "
            "Two rows which describe the same data "
            "but are genuinely different datasets are a different problem, "
            "see esmporium.db.UnhandledDatasetClashError."
        )


class UnknownReferenceError(ValueError):
    """
    A catalogue relates one of its datasets to a dataset it does not hold
    """

    def __init__(self, field_name: str, unknown: Iterable[int]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        field_name
            Field holding the relation, e.g. `"parents"`

        unknown
            The IDs which are not those of any entry
        """
        self.field_name = field_name
        self.unknown = tuple(sorted(unknown))
        listed = ", ".join(str(entry_id) for entry_id in self.unknown)
        super().__init__(
            f"{field_name} refers to datasets this catalogue does not hold: {listed}. "
            "Both ends of a relation have to be entries of the catalogue, or the "
            "relation points at nothing. Add the datasets to `entries`, or drop the "
            f"entries of {field_name} which name them."
        )


class ParentDeclaration(str, Enum):
    """
    What a version's own metadata says about having a parent
    """

    NOT_READ = "not_read"
    """Nothing which says has been recorded: its header has not been read"""

    NO_PARENT = "no_parent"
    """It says it has no parent, so it did not branch from anything"""

    PARENT = "parent"
    """It names a parent, whether or not that parent has been found"""


@dataclass(frozen=True)
class OwnBranch:
    """
    Where a version says it branched, on its own axis, from its own metadata alone

    What [SpansFromBranchPoint][esmporium.requirements.SpansFromBranchPoint] reads.
    Nothing here needs the parent found or its data read: `branch_time_in_child` is
    published by the child, on the child's own time axis. Where the two runs' branch
    point is wanted on both runs' axes, see
    [Lineage.branch_points][esmporium.requirements.Lineage].
    """

    declaration: ParentDeclaration
    """Whether it says it has a parent"""

    header_read: bool = False
    """
    Whether its global attributes (or a fix) have been recorded

    Tells "not published" from "not read yet" when `branch_time_in_child` is `None`.
    """

    branch_time_in_child: float | None = None
    """
    Where it branched, as published on its own time axis, or set by a fix

    `None` where nothing says, which is every CMIP5 file.
    """

    axis: TimeAxis | None = None
    """
    Its own time axis, as its time variable's `units` and `calendar` say

    What `branch_time_in_child` is a number on. `None` until its variable attributes
    are read.
    """


NOT_READ = OwnBranch(ParentDeclaration.NOT_READ)
"""What is known about a version's branch before anything is read"""


def dataset_key(entry: CatalogueEntry) -> int:
    """
    Get the dataset an entry is a version of

    Parameters
    ----------
    entry
        The entry

    Returns
    -------
    :
        Its [dataset_id][(m).CatalogueEntry.dataset_id], or its own `id` where it
        has none
    """
    return entry.id if entry.dataset_id is None else entry.dataset_id


@dataclass(frozen=True)
class CatalogueEntry:
    """
    One version of a dataset, as far as the solver is concerned

    An entry is one [DatasetVersion][esmporium.db.schema.DatasetVersion]: its id, its
    version columns, and the facet columns of the
    [Dataset][esmporium.db.schema.Dataset] it belongs to, mirrored field for field so
    that the two cannot drift apart unnoticed -- **plus** what else is known about that
    version. [Catalogue.find][(m).Catalogue.find] chooses the version, with the
    requirement's `allow_retracted` and version pins, so everything downstream of it
    answers for that version and has no version left to choose.

    The fields on that second footing are of two kinds, and no column of `Dataset`
    holds either, so do not try to re-align them with it:

    - facts from the version's stored search documents, and the record of which were
      read: `project_facets`, `other_terms` and `facets_loaded`;
    - facts recorded about the version itself, by enriching it: `time_ranges`.

    Where a version branched from its parent is not here, because it is a fact about
    the link between two versions rather than about either: see
    [ParentLookup.branch_points][(m).ParentLookup.branch_points].

    [DatasetFacets][esmporium.search.DatasetFacets] is the mirror image of this
    class on the write side: parsers produce those, and this is what reading a
    stored row gives back.

    An entry is compared by value but is not hashable, because its facet mappings are
    mappings. Anything which needs a key should use `id`.
    """

    id: int
    """
    See [DatasetVersion.id][esmporium.db.schema.DatasetVersion.id]

    The id of the version this entry is, not of its dataset.

    Not optional, unlike the column it mirrors:
    an entry describes a row which is already in the database,
    so its ID has been assigned.
    A version which has not been saved yet has no entry.
    """

    version: str
    """See [DatasetVersion.version][esmporium.db.schema.DatasetVersion.version]."""

    is_latest: bool
    """See [DatasetVersion.is_latest][esmporium.db.schema.DatasetVersion.is_latest]."""

    retracted: bool
    """See [DatasetVersion.retracted][esmporium.db.schema.DatasetVersion.retracted]."""

    id_project_specific: str
    """
    See
    [Dataset.id_project_specific][esmporium.db.schema.Dataset.id_project_specific]
    """

    project: str
    """See [Dataset.project][esmporium.db.schema.Dataset.project]."""

    model: str
    """See [Dataset.model][esmporium.db.schema.Dataset.model]."""

    institution: str
    """See [Dataset.institution][esmporium.db.schema.Dataset.institution]."""

    experiment: str
    """See [Dataset.experiment][esmporium.db.schema.Dataset.experiment]."""

    variant_label: str
    """See [Dataset.variant_label][esmporium.db.schema.Dataset.variant_label]."""

    variable: str
    """See [Dataset.variable][esmporium.db.schema.Dataset.variable]."""

    reporting_interval: str
    """See [Dataset.reporting_interval][esmporium.db.schema.Dataset.reporting_interval]."""  # noqa: E501

    grid_label: str | None
    """
    See [Dataset.grid_label][esmporium.db.schema.Dataset.grid_label]

    `None` for a project with no concept of a grid (CMIP5), exactly as the column is.
    A query can therefore never match this facet for such a dataset:
    facet values are strings, and this one has no string value.
    """

    processing_id: str
    """See [Dataset.processing_id][esmporium.db.schema.Dataset.processing_id]."""

    project_facets: Mapping[str, str | None] = field(default_factory=dict)
    """
    Facets we model which no column stores, under their canonical names

    Some query class declares this facet, so we can translate it.

    This includes, for example, a project-specific facet, which have no canonical
    name at all, such as CMIP5's `product` or CMIP6's `sub_experiment_id`, or a
    facet which has a canonical name but no column stores it, such as `activity`,
    `realm`, or `resolution`. For the latter, this means [Query][esmporium.query.Query]
    can ask for them, but they are not in
    [DATASET_FACET_COLUMNS][esmporium.datasets.DATASET_FACET_COLUMNS].

    A facet which several of a dataset's stored documents record is answered by the
    first-stored one, so the search which first found a dataset is the one whose
    index node describes it. That is stable from then on -- re-searching can add a
    facet but not change one -- and differs in a database rebuilt from scratch. See
    the note above `_facets_from_documents` in
    [esmporium.db.database_catalogue][], which is also where to look when a value
    here is not the one you expected.
    """

    other_terms: Mapping[str, str | None] = field(default_factory=dict)
    """
    Facets only a search document knows, spelled exactly as the document spelled them

    The read side of [Query.other_terms][esmporium.query.Query.other_terms], and the
    same bargain: nothing here is translated, normalised or checked. The keys are the
    document's own. The one difference from the query side is which direction it faces.
    There it holds what the user asked for; here it holds what the documents recorded.

    Subject to the same first-stored-document merge as
    [project_facets][(m).CatalogueEntry.project_facets], and more exposed to it: a
    facet we do not model is exactly the kind the index nodes are least consistent
    about recording.
    """

    facets_loaded: frozenset[str] | None = None
    """
    Which facets this entry was built to answer for, when it was built for only some

    `None` means everything this entry could know was loaded. That is what a lookup
    which was not told what would be read gives back, and what an entry written down by
    hand holds, so it is the default.

    A frozenset is the record of a lookup which *was* told
    ([needs_facets][(m).Catalogue.find]) and so did not read the stored search
    documents.

    It always contains
    [DATASET_FACET_COLUMNS][esmporium.datasets.DATASET_FACET_COLUMNS], because those
    are columns of the row and arrive with it whether or not anybody asked for them.
    """

    time_ranges: tuple[TimeRangeRecord, ...] | None = None
    """
    Everything recorded about what this version's data spans, one record per source
    and units

    Including records which say why a source gave no range, because "looked, and
    found none" and "nobody has looked" call for different things.
    [preferred_time_range][esmporium.datasets.preferred_time_range] says which record
    answers.

    `None` means this was not loaded: a lookup is told to load it with
    `needs_time_info`, and reading it through
    [recorded_time_ranges][(m).CatalogueEntry.recorded_time_ranges] then raises rather
    than reading as "nothing recorded". An empty tuple is "nothing recorded".
    """

    dataset_id: int | None = None
    """
    Our database ID of the dataset this is a version of, i.e.
    [Dataset.id][esmporium.db.schema.Dataset]

    What a [DatasetRef][esmporium.requirements.DatasetRef] and a version pin name.
    `None` for an entry built by hand standing alone, which is then a dataset of its
    own, keyed by its `id` (see [dataset_key][(m).dataset_key]).
    """

    own_branch: OwnBranch | None = None
    """
    What this version says about where it branched, from its own metadata

    `None` means this was not loaded, as for [time_ranges][(c).time_ranges], with which
    it is loaded; read it through
    [recorded_own_branch][(c).recorded_own_branch].
    """

    def recorded_time_ranges(self) -> tuple[TimeRangeRecord, ...]:
        """
        Get everything recorded about what this version's data spans

        Returns
        -------
        :
            The records, which may be none

        Raises
        ------
        UnloadedTimeInfoError
            This entry was built without reading them
        """
        if self.time_ranges is None:
            raise UnloadedTimeInfoError(self.id)

        return self.time_ranges

    def recorded_own_branch(self) -> OwnBranch:
        """
        Get what this version says about where it branched

        Returns
        -------
        :
            What is recorded, which is [NOT_READ][(m).NOT_READ] where nothing is

        Raises
        ------
        UnloadedTimeInfoError
            This entry was built without reading it
        """
        if self.own_branch is None:
            raise UnloadedTimeInfoError(self.id)

        return self.own_branch

    def _check_facet_was_loaded(self, name: str) -> None:
        """
        Check that this entry was built to answer for a facet

        Returns nothing: this is here to raise.

        Parameters
        ----------
        name
            Facet to check

        Raises
        ------
        UnloadedFacetError
            This entry was built without reading `name`
        """
        if self.facets_loaded is not None and name not in self.facets_loaded:
            raise UnloadedFacetError([name], self.facets_loaded, self.id)

    def facet(self, name: str) -> str | None:
        """
        Get the value of a facet

        `id` and `id_project_specific` are deliberately not facets:
        they identify the dataset rather than describe it,
        so selecting on them is not what this is for.

        Parameters
        ----------
        name
            Facet to get

        Returns
        -------
        :
            The facet's value, or `None` if this entry has no value for it or does not
            know it at all

            Two further reasons for `None` are worth knowing when one is unexpected.
            A facet the search document recorded with *several* values is not
            recorded at all, because a facet value is one string. And a facet only
            *some* of the dataset's documents recorded reads as `None` when the
            document which answered was not one of them -- which depends on which
            index node answered the search, not on the data. See
            [project_facets][(m).CatalogueEntry.project_facets] for both.

        Raises
        ------
        UnloadedFacetError
            This entry was built without reading `name`, i.e. `name` is not in its
            [facets_loaded][(m).CatalogueEntry.facets_loaded]
        """
        self._check_facet_was_loaded(name)

        modelled = self.modelled_facet(name)

        return self.other_terms.get(name) if modelled is None else modelled

    def modelled_facet(self, name: str) -> str | None:
        """
        Get the value of a facet we model, without consulting `other_terms`

        The accessor for anything which arrived as a facet *we named*: a declared
        field of a query, or a query-specific one. It must not read
        `other_terms`, and the reason is a real failure rather than tidiness. A CMIP6
        search document carries a `product` field of its own, which is not CMIP5's
        `product` -- the two mean different things, which is why CMIP5 declares it and
        CMIP6 does not. That value is recorded in `other_terms` under the document's
        own spelling, so a lookup which fell through to it would answer `product` for a
        CMIP6 dataset and quietly undo the per-project decision
        [project_facets][(m).CatalogueEntry.project_facets] exists to make.

        Parameters
        ----------
        name
            Facet to get, under its canonical name

        Returns
        -------
        :
            The facet's value, or `None` if this entry has no value for it or does not
            model it

        Raises
        ------
        UnloadedFacetError
            This entry was built without reading `name`, i.e. `name` is not in its
            [facets_loaded][(m).CatalogueEntry.facets_loaded]
        """
        self._check_facet_was_loaded(name)

        if name in DATASET_FACET_COLUMNS:
            value: str | None = getattr(self, name)
            return value

        return self.project_facets.get(name)

    def modelled_facets(self) -> frozenset[str]:
        """
        Get every facet name this entry can answer for as a facet we model

        The name-set companion to [modelled_facet][(m).CatalogueEntry.modelled_facet],
        and what the solver's checks on `group_by` and `prefer` are asked against --
        not their `_other_terms` counterparts, which are never checked: those name
        facets we model, so a name only `other_terms` carries is not an answer to
        them.

        Returns
        -------
        :
            The stored columns, plus whatever keys this entry's `project_facets` carry

            For an entry built for only some facets (see
            [facets_loaded][(m).CatalogueEntry.facets_loaded]) that is the names it
            loaded, and asking is not an error: this is a question about names rather
            than values, and the honest answer to "what can you answer for?" is the
            short list.
        """
        return frozenset(DATASET_FACET_COLUMNS) | frozenset(self.project_facets)

    def known_facets(self) -> frozenset[str]:
        """
        Get every facet name this entry can answer for, by any route

        Returns
        -------
        :
            The stored columns, plus whatever keys this entry's `project_facets` and
            `other_terms` carry

            As with [modelled_facets][(m).CatalogueEntry.modelled_facets], an entry
            built for only some facets answers with the names it loaded rather than
            raising.
        """
        return self.modelled_facets() | frozenset(self.other_terms)


# A note for developers:
# `other_terms` is an escape hatch for facet names we do not translate or model.
# Both ends of it are the user's to get right, and that is the deal rather than a
# shortcoming: its keys reach a search API exactly as written, prefixes included, and
# they are matched against a stored document's own keys, also exactly as written. So
# `cmip6:experiment_id` is right for an ESGF-NG STAC endpoint at both ends, and
# `experiment_id` is right for a Solr one at both ends.
#
# What this cannot do is span the two. `matches_facets` is an `and` across facet names,
# so naming one facet under both spellings matches nothing: no single document carries
# both. An analysis which needs both writes one leaf per spelling, under the same
# role, inside an [any_of][esmporium.requirements.any_of]: an "or" over leaves rather
# than over the values of one facet.
#
# For anything longer-lived than a one-off, declare the facet on a query class of
# your own instead: annotate it `QueryFacet(None)` the way CMIP5's `product` is,
# and the facade does the prefixing while `to_canonical` does the translating. It then
# lands in [project_facets][(m).CatalogueEntry.project_facets] under one canonical
# name, askable whichever API found the data.
# See [QueryFacet][esmporium.query.QueryFacet] and
# [esmporium.query.known_queries][].


@dataclass(frozen=True)
class AskedFacets:
    """
    The facets a query constrains, kept in the two groups which are matched differently

    A query holds its facets in three homes and the homes are not interchangeable:
    a facet it declares and a facet of the same name in `other_terms` are different
    questions. [set_facets][(m).set_facets] flattens all three, which is the right
    shape for "does this query constrain anything?" and the wrong shape for matching.
    This keeps the distinction that matching needs.
    """

    modelled: Mapping[str, tuple[str, ...]]
    """
    Facets we model, under canonical names

    The query's declared fields plus its query-specific ones
    ([QueryCanonical.query_specific_facets][esmporium.query.QueryCanonical.query_specific_facets]),
    translated on the way in. Matched against
    an entry's columns and its
    [project_facets][(m).CatalogueEntry.project_facets].
    """

    literal: Mapping[str, tuple[str, ...]]
    """
    Facets from `other_terms`, exactly as the user wrote them

    Not translated, because that is the whole point of the escape hatch. Matched
    against an entry's [other_terms][(m).CatalogueEntry.other_terms], which is keyed
    by the search document's own spelling.
    """


def asked_facets(query: QueryProtocol) -> AskedFacets:
    """
    Get the facets a query constrains, split by whether we model their names

    `query` may be written in any query style, we handle the translation to
    canonical facet names for modelled facets.

    Parameters
    ----------
    query
        Query to inspect

    Returns
    -------
    :
        The facets, in the two groups [AskedFacets][(m).AskedFacets] describes, each
        holding only facets with at least one value

    Raises
    ------
    ClashingFacetsError
        The same facet is set in more than one of the three homes

    Examples
    --------
    >>> from esmporium.query import Query, QueryCMIP5
    >>> asked = asked_facets(QueryCMIP5(variable="tas", product="output1"))
    >>> dict(asked.modelled)
    {'project': ('CMIP5',), 'variable': ('tas',), 'product': ('output1',)}
    >>> dict(asked.literal)
    {}

    The escape hatch stays where it was put, under the spelling it was given:

    >>> asked = asked_facets(Query(other_terms={"cmip6:mip_era": ("CMIP6",)}))
    >>> dict(asked.literal)
    {'cmip6:mip_era': ('CMIP6',)}
    """
    canonical = query if isinstance(query, QueryCanonical) else to_canonical(query)

    declared = {
        name: values
        for name in sorted(CANONICAL_FACETS)
        if (values := getattr(canonical, name))
    }
    query_specific = {
        name: values
        for name, values in canonical.query_specific_facets.items()
        if values
    }
    other = {name: values for name, values in canonical.other_terms.items() if values}

    clashes = (
        (set(declared) & set(query_specific))
        | (set(declared) & set(other))
        | (set(query_specific) & set(other))
    )
    if clashes:
        raise ClashingFacetsError(clashes)

    return AskedFacets(modelled={**declared, **query_specific}, literal=other)


def set_facets(query: QueryProtocol) -> dict[str, tuple[str, ...]]:
    """
    Get the facets a query actually constrains, under canonical names, flattened

    Parameters
    ----------
    query
        Query to inspect

    Returns
    -------
    :
        Facet name -> values, for every facet with at least one value

        Canonical facets come first, in alphabetical order, so the result is stable.

    Raises
    ------
    ClashingFacetsError
        The same facet is set in more than one of the three places

    Examples
    --------
    >>> from esmporium.query import Query, QueryCMIP6
    >>> set_facets(Query(variable="tas", experiment="historical"))
    {'experiment': ('historical',), 'variable': ('tas',)}

    A query written in a project's own names gives back canonical names.
    Note `project`, which `QueryCMIP6` sets for you:

    >>> set_facets(QueryCMIP6(variable_id="tas", frequency="mon"))
    {'project': ('CMIP6',), 'reporting_interval': ('mon',), 'variable': ('tas',)}
    """
    asked = asked_facets(query)

    return {**asked.modelled, **asked.literal}


# A note for developers: these two are query plumbing in a module about datasets, and
# they are here because this is the only module both of their callers can see. The
# tree ([esmporium.requirements.tree][]) and the relations which hang off it
# ([esmporium.requirements.relations][]) each accept a query in any style, and
# relations are imported by the tree, so anything shared by the two has to sit below
# both. This module already is: it holds [set_facets][(m).set_facets] and
# [asked_facets][(m).asked_facets], which are the same kind of thing.
def to_stored_query(query: QueryProtocol) -> QueryCanonical:
    """
    Put a query into the form a requirement stores

    A query can be written in whichever style suits the user, but is translated so that
    it is stored in a consistent way.
    That matters because a stored requirement has to reload
    into a known class, because one question must hash the same whichever style it was
    written in, and because turning a requirement back into searches converts *from*
    canonical.

    Parameters
    ----------
    query
        Query to canonicalise, in any style

    Returns
    -------
    :
        The query, under canonical names and with no `source_query`

    Examples
    --------
    >>> from esmporium.query import QueryCMIP6
    >>> stored = to_stored_query(QueryCMIP6(variable_id="tas"))
    >>> stored.variable, stored.project
    (('tas',), ('CMIP6',))

    `source_query` is dropped, because a stored query has to be comparable to one
    which was never translated:

    >>> stored.source_query is None
    True
    """
    canonical = query if isinstance(query, QueryCanonical) else to_canonical(query)

    if canonical.source_query is None:
        return canonical

    return canonical.model_copy(update={"source_query": None})


def accept_any_query_style(value: Any) -> Any:
    """
    Translate whatever was passed for a query field, on the way in

    Parameters
    ----------
    value
        What was passed

    Returns
    -------
    :
        A [QueryCanonical][esmporium.query.QueryCanonical] if `value` was a query of
        some kind, and `value` untouched otherwise, so that pydantic reports anything
        unusable in its own words.

        A mapping is left alone too: that is a stored requirement being loaded, where
        pydantic builds the query from JSON and there is nothing to translate.
    """
    # Duck-typed rather than `isinstance(value, QueryProtocol)`, because a `Protocol`
    # is only checkable at runtime when it says so, and this one does not.
    if isinstance(value, Mapping) or not hasattr(value, "other_terms"):
        return value

    return to_stored_query(value)


def matches_facets(asked: AskedFacets, entry: CatalogueEntry) -> bool:
    """
    Determine whether an entry matches already-split facets

    The companion to [asked_facets][(m).asked_facets], and separate from
    [matches][(m).matches] so that a catalogue can split a query once and then check
    every entry against the result, rather than re-splitting the same query for each
    entry. Both catalogues we ship do exactly that --
    [InMemoryCatalogue.find][(m).InMemoryCatalogue.find] over its own entries, and
    [esmporium.db.DatabaseCatalogue][] over the rows its `select` returned -- which
    is how the two come to agree about a facet only an entry can answer for.

    Parameters
    ----------
    asked
        The facets to match, as returned by [asked_facets][(m).asked_facets]

    entry
        Entry to check

    Returns
    -------
    :
        `True` if `entry` matches every facet in `asked`
    """
    return all(
        entry.modelled_facet(name) in values for name, values in asked.modelled.items()
    ) and all(
        entry.other_terms.get(name) in values for name, values in asked.literal.items()
    )


def matches(query: QueryProtocol, entry: CatalogueEntry) -> bool:
    """
    Determine whether a dataset matches a query

    A query which sets no facets constrains nothing, so it matches every entry.
    That is the right answer to the question as asked here, but it is a sharp edge
    one level up: an empty query on a requirement's leaf would quietly select the
    whole catalogue, which is why
    [EmptyLeafQueryError][esmporium.requirements.EmptyLeafQueryError] refuses one
    there.

    Parameters
    ----------
    query
        Query to match against

    entry
        Entry to check

    Returns
    -------
    :
        `True` if `entry` matches `query`

    Raises
    ------
    ClashingFacetsError
        `query` sets the same facet in more than one place
    """
    return matches_facets(asked_facets(query), entry)


# A note for developers: the database-backed catalogue
# ([esmporium.db.DatabaseCatalogue][]) is what fills both facet mappings, out of the
# stored raw search documents. What goes in which is on the fields themselves; two
# things about doing it from documents are decisions rather than details, and belong
# here:
#
# - **Which document answers.** An entry is one version, and a version can be
#   described by several documents. Only that version's documents are read, so a
#   caller who excluded a retracted version is not then described by it, and a facet
#   the chosen version's documents do not record is not filled in from another
#   version's.
#
# - **Which version an entry is.** [Catalogue.find][(m).Catalogue.find] chooses it,
#   once, by [choose_version_per_dataset][(m).choose_version_per_dataset]: retracted
#   versions dropped unless allowed, a pinned dataset kept to its pinned version, then
#   the newest of what is left. Nothing after `find` chooses a version again. A
#   parent's version is chosen when the parent link is recorded (see
#   [esmporium.db.find_parents_by_id][]), and `allow_retracted` is a check on that
#   choice rather than a second one.
#
#   TODO future: a requirement can pin a version, which excludes the others, but
#   cannot *prefer* one: "newest" is the only ranking of versions. The entry carries
#   `version`, `is_latest` and `retracted`, so a version ranking has what it needs;
#   what is missing is a way for a requirement to say it.
#
#   Version is not a facet: facets are what a query matches on, and version is which
#   snapshot answered, like `id`. So it is a field of its own rather than a key of
#   `project_facets` or `other_terms`, both of which are built *from* one version's
#   documents and so cannot be how you choose between them.


@dataclass(frozen=True)
class AmbiguousVersions:
    """
    A dataset whose versions nothing chose between
    """

    dataset_id: int
    """Our database ID of the dataset"""

    versions: tuple[CatalogueEntry, ...]
    """Every version left after the exclusions, newest first"""


@dataclass(frozen=True)
class UnhonouredPin:
    """
    A pinned dataset which matched a lookup, and whose pinned version is unusable
    """

    dataset_id: int
    """Our database ID of the dataset"""

    version: str
    """The version pinned"""

    reason: str
    """Why it could not be used, e.g. `"is retracted"`"""


class FoundDatasets(tuple[CatalogueEntry, ...]):
    """
    What a lookup found: one entry per dataset it could settle, and what it could not

    A tuple of the entries, so it reads as one, carrying beside them:

    - [ambiguous][(c).ambiguous]: datasets whose versions are still tied after every
      version ranker (always, with `version_rank=()`, when more than one is left).
      Reported, never an error, so a lookup over 40 models lists every such dataset at
      once and answers for the rest.
    - [unhonoured_pins][(c).unhonoured_pins]: pinned datasets which matched, and whose
      pinned version is not held or is retracted. They are not found at all.
    """

    ambiguous: tuple[AmbiguousVersions, ...]
    unhonoured_pins: tuple[UnhonouredPin, ...]

    def __new__(
        cls,
        entries: Iterable[CatalogueEntry] = (),
        ambiguous: Iterable[AmbiguousVersions] = (),
        unhonoured_pins: Iterable[UnhonouredPin] = (),
    ) -> FoundDatasets:
        """
        Build the answer

        Parameters
        ----------
        entries
            One per dataset settled

        ambiguous
            The datasets which could not be

        unhonoured_pins
            The pins which matched a dataset and could not be honoured
        """
        found = super().__new__(cls, tuple(entries))
        found.ambiguous = tuple(ambiguous)
        found.unhonoured_pins = tuple(unhonoured_pins)
        return found

    @property
    def entries(self) -> tuple[CatalogueEntry, ...]:
        """The entries, as a plain tuple"""
        return tuple(self)


VersionT = TypeVar("VersionT")


@dataclass(frozen=True)
class VersionChoice(Generic[VersionT]):
    """
    Which version of each dataset a lookup settled on, and what it could not settle
    """

    chosen: tuple[VersionT, ...]
    """One version per dataset settled, in the order the datasets came"""

    ambiguous: tuple[tuple[int, tuple[VersionT, ...]], ...]
    """Dataset ID and its versions left, newest first, for each dataset not settled"""

    unhonoured_pins: tuple[UnhonouredPin, ...]
    """Pins whose dataset matched and whose version could not be used"""


def choose_version_per_dataset(  # noqa: PLR0913 - the versions, and how to read and judge them
    versions_by_dataset: Iterable[tuple[int, Sequence[VersionT]]],
    *,
    version_of: Callable[[VersionT], str],
    retracted_of: Callable[[VersionT], bool],
    allow_retracted: bool = False,
    version_pins: Mapping[int, str] | None = None,
    best: Callable[[Sequence[VersionT]], Sequence[VersionT]] | None = None,
) -> VersionChoice[VersionT]:
    """
    Choose one version of each dataset, the one rule both catalogues apply

    Exclusions first, then a choice of what is left:

    1. retracted versions are dropped, unless `allow_retracted`;
    2. a pinned dataset keeps **only** its pinned version; if that is not held, or
       was dropped in 1, the dataset is not found and the pin is reported;
    3. `best` narrows what is left to the versions tied best; one left is the
       dataset's version, and more than one is reported as ambiguous rather than
       settled quietly.

    Parameters
    ----------
    versions_by_dataset
        Dataset ID and every version held of it, in the order the datasets should
        come back

    version_of
        How to read a version's string

    retracted_of
        How to read whether a version is retracted

    allow_retracted
        Whether retracted versions count

    version_pins
        Dataset ID -> the only version of it which counts, without a leading `v`

    best
        Which of a dataset's versions are tied best, e.g. by a requirement's
        [version_rank][esmporium.requirements.Requirement.version_rank]. `None`, the
        default, is the newest by [newest_first][esmporium.datasets.newest_first],
        which never ties

    Returns
    -------
    :
        What was chosen, and what could not be
    """
    pins = version_pins or {}
    chosen: list[VersionT] = []
    ambiguous: list[tuple[int, tuple[VersionT, ...]]] = []
    unhonoured: list[UnhonouredPin] = []
    for dataset_id, held in versions_by_dataset:
        usable = [each for each in held if allow_retracted or not retracted_of(each)]
        if dataset_id in pins:
            wanted = pins[dataset_id]
            pinned = [each for each in held if bare_version(version_of(each)) == wanted]
            if not pinned:
                unhonoured.append(
                    UnhonouredPin(dataset_id, wanted, "is not a version we hold")
                )
                continue

            usable = [each for each in pinned if each in usable]
            if not usable:
                unhonoured.append(
                    UnhonouredPin(
                        dataset_id,
                        wanted,
                        "is retracted, and the requirement does not allow retracted "
                        "data",
                    )
                )
                continue

        if not usable:
            continue

        ordered = sorted(usable, key=lambda each: newest_first(version_of(each)))
        tied = list(ordered[:1] if best is None else best(ordered))
        if len({bare_version(version_of(each)) for each in tied}) > 1:
            ambiguous.append((dataset_id, tuple(tied)))
            continue

        chosen.append(tied[0])

    return VersionChoice(tuple(chosen), tuple(ambiguous), tuple(unhonoured))


class ParentStatus(str, Enum):
    """
    What came of asking a catalogue for a dataset's parent
    """

    FOUND = "found"
    """The parent is a dataset this catalogue holds"""

    NOT_LOOKED_FOR = "not_looked_for"
    """
    Nothing has looked for a parent for this dataset version yet

    This is not an answer about the data.
    Rather, it says that the question has not been asked.
    Use [esmporium.db.find_parents_by_id][] to find the parents
    (a separate function because it can require network access,
    and we don't our requirements solving step to start firing off network requests
    without an explicit opt in).
    A solve reports it as
    [NEEDS_FIND_PARENTS][esmporium.requirements.ExplanationStatusNotOk.NEEDS_FIND_PARENTS].
    """

    ROOT = "root"
    """
    The dataset was read for a parent and declares none, so it is a root of the tree

    Distinct from [NOT_LOOKED_FOR][(c).NOT_LOOKED_FOR]
    and the distinction is the point: don't look for a parent, there isn't one.
    """

    UNRESOLVED = "unresolved"
    """
    A parent is named, and has not been matched to a dataset we hold

    Either nothing has searched for the parent yet,
    or it was searched for but not stored at the time.
    Searching again can change this, which is why a solve reports it as
    [NEEDS_FIND_PARENTS][esmporium.requirements.ExplanationStatusNotOk.NEEDS_FIND_PARENTS].
    """

    PARENT_NOT_FOUND = "parent_not_found"
    """
    The named parent was searched for and the archive published nothing for it

    A real case rather than a defensive one:
    a chain can end in a parent which is named but does not exist,
    which is not the same as ending in a dataset which declares no parent.
    """

    VARIABLE_MISSING = "variable_missing"
    """
    The named parent exists but does not publish this dataset's variable

    A parent link joins like to like -- the same variable, frequency and grid --
    so a control which never published the variable being analysed cannot fill the role,
    even though data for other variables from a parent simulation
    (which likely also produced this variable) is there.
    """

    NO_USABLE_VERSION = "no_usable_version"
    """
    The parent is a dataset we hold, and the version of it the link records is
    retracted, which the lookup did not allow

    The one answer which is about the question rather than the data. No other release
    is substituted, because the recorded one is the release whose own parent was read.
    Asking with `allow_retracted=True`, or recording a different release by running
    [esmporium.db.find_parents_by_id][] with a `version_chooser`, can change this into
    finding a parent.
    """


@dataclass(frozen=True)
class ParentLookup:
    """
    A catalogue's answer to "what is this dataset's parent?"
    """

    status: ParentStatus
    """What came of the lookup"""

    parent: CatalogueEntry | None = None
    """
    The parent, when there is one

    Set exactly when `status` is [ParentStatus.FOUND][(m).ParentStatus.FOUND], which
    is checked, so a caller which has looked at `status` does not have to check this
    as well.
    """

    provenance: str = ""
    """
    How the catalogue came to this answer, as a phrase for a person to read
    """

    branch_points: tuple[BranchPoint, ...] | None = None
    """
    Where the child branched from this parent, once per pair of axes it was placed on

    A fact about the link rather than about either version,
    so it is carried with the answer that found the link.
    [branch_point_on][esmporium.datasets.branch_point_on] picks the one on the axes a
    check compares.

    `None` when it was not loaded (see `needs_time_info`) or when no parent was found,
    and empty when it was loaded and nothing is recorded.
    """

    def __post_init__(self) -> None:
        """
        Check that a parent is given exactly when one was found

        Raises
        ------
        ValueError
            `status` is `FOUND` and no parent was given, or a parent was given with
            some other status
        """
        found = self.status is ParentStatus.FOUND
        if found != (self.parent is not None):
            msg = (
                f"status={self.status.value!r} and "
                f"parent={'an entry' if self.parent is not None else None}, "
                "which cannot both be true: a parent is given exactly when `status` "
                f"is {ParentStatus.FOUND.value!r}."
            )
            raise ValueError(msg)


class AuxStatus(str, Enum):
    """
    What a data version's recorded aux link says, as a requirement reads it
    """

    NOT_LOOKED_FOR = "not_looked_for"
    """No link is recorded: [find_aux_by_id][esmporium.db.find_aux_by_id] has not run"""

    FOUND = "found"
    """One aux version is linked, and it counts"""

    NONE_FOUND = "none_found"
    """The linker looked and accepted nothing"""

    AMBIGUOUS = "ambiguous"
    """The linker accepted several and nothing chose between them"""

    NO_USABLE_VERSION = "no_usable_version"
    """The linked aux version is retracted, and the lookup does not allow that"""


@dataclass(frozen=True)
class AuxLookup:
    """
    What looking up a data version's aux found
    """

    status: AuxStatus
    """What the link says"""

    aux: CatalogueEntry | None = None
    """The linked aux version, when `status` is `FOUND`"""

    basis: str = ""
    """The linker's words for why, from the link"""

    tied: tuple[int, ...] = ()
    """The aux version ids still tied, when `status` is `AMBIGUOUS`"""


@dataclass(frozen=True)
class RecordedAuxLink:
    """
    An aux link as [InMemoryCatalogue][(m).InMemoryCatalogue] holds one
    """

    status: AuxStatus
    """What the linker decided. Not `NOT_LOOKED_FOR`: that is a link not held."""

    aux_id: int | None = None
    """The linked aux version's entry ID, when `status` is `FOUND`"""

    basis: str = ""
    """The linker's words for why"""

    tied: tuple[int, ...] = ()
    """The tied entry IDs, when `status` is `AMBIGUOUS`"""


class Catalogue(Protocol):
    """
    Every dataset we have, and what is known about them

    A catalogue is the *contents*: every dataset on record and every version of each.
    What it hands back is versions: each [CatalogueEntry][(m).CatalogueEntry] is one
    version of one dataset.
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
        Find every dataset which matches a query, as one version of each

        `query` says which facet values are acceptable; `allow_retracted`,
        `version_pins` and `version_rank` say which of a dataset's versions are,
        and are applied by
        [choose_version_per_dataset][(m).choose_version_per_dataset]. None of them is a
        property of the catalogue. `needs_facets` and `needs_time_info` narrow nothing
        -- they say what the answer will be *asked*, so a catalogue can leave unread
        what nobody will read.

        Parameters
        ----------
        query
            Query to match

        allow_retracted
            Whether retracted versions count

            Not only a filter on what comes back: it also decides which version each
            entry is, so two lookups which differ only in this can return different
            versions of one dataset, with different values for a facet no column
            holds. They are therefore not subsets of one another.

        version_pins
            Dataset ID -> the only version of it which counts. See
            [VersionPin][esmporium.requirements.VersionPin].

        version_rank
            How to choose between the versions of one dataset, most important first.
            A dataset whose versions are still tied after every ranker is reported in
            [ambiguous][(m).FoundDatasets.ambiguous]. See
            [Requirement.version_rank][esmporium.requirements.Requirement.version_rank].

        needs_facets
            The facets the caller will ask the entries about

            `None`, the default, means every facet the catalogue can answer for, which
            is the right answer for a caller who does not know yet what they will read.

            Naming them lets a catalogue skip work. The database-backed one answers for
            a facet no column holds by reading that dataset's stored search documents,
            which is the bulk of a lookup, so it can skip reading them altogether when
            nothing named here needs one. What comes back then records what it was
            built for in
            [CatalogueEntry.facets_loaded][(m).CatalogueEntry.facets_loaded], and
            raises [UnloadedFacetError][(m).UnloadedFacetError] for anything else
            rather than answering `None` and being mistaken for a dataset which records
            no value.

        needs_time_info
            Whether the caller will ask the entries what their data spans

            Off by default, because only a check on time needs it. When on, each entry
            carries [time_ranges][(m).CatalogueEntry.time_ranges].

        Returns
        -------
        :
            One entry per matching dataset it could settle, being its chosen
            version, in a stable order, with the datasets it could not settle and the
            pins it could not honour beside them
        """
        ...

    def resolve(self, ref: DatasetRef) -> int:
        """
        Get the ID of the one dataset a ref names

        Parameters
        ----------
        ref
            The ref

        Returns
        -------
        :
            Our database ID of the dataset

        Raises
        ------
        DatasetRefNotFoundError
            It names no dataset, or several

        DatasetRefMismatchError
            Its ID names a dataset its filters do not
        """
        ...

    def aux_of(
        self,
        entry: CatalogueEntry,
        variable: str,
        *,
        allow_retracted: bool = False,
        needs_facets: Collection[str] | None = None,
    ) -> AuxLookup:
        """
        Get the aux version linked to a data version, for one aux variable

        Parameters
        ----------
        entry
            The data version

        variable
            The aux variable

        allow_retracted
            Whether a retracted linked aux version counts. The link names the
            version, and this is a check on it rather than a choice.

        needs_facets
            The facets the caller will ask the aux about

        Returns
        -------
        :
            What the link says
        """
        ...

    def parent_of(
        self,
        entry: CatalogueEntry,
        *,
        allow_retracted: bool = False,
        needs_facets: Collection[str] | None = None,
        needs_time_info: bool = False,
    ) -> ParentLookup:
        """
        Get the dataset version a dataset version branched from

        Parameters
        ----------
        entry
            Version whose parent is wanted

        allow_retracted
            Whether a retracted parent version counts. The parent's version is the one
            its link records, and this is a check on it rather than a choice.

        needs_facets
            The facets the caller will ask the parent about

        needs_time_info
            Whether the caller will ask the parent what its data spans, and where
            `entry` branched from it

            When on, a found parent carries
            [time_ranges][(m).CatalogueEntry.time_ranges] and the answer carries
            [branch_points][(m).ParentLookup.branch_points].

        Returns
        -------
        :
            The parent, or which of the six situations was met
        """
        ...


def _narrowed(entry: CatalogueEntry, needs_facets: Collection[str]) -> CatalogueEntry:
    """
    Get an entry as a lookup told what would be read would have built it

    Parameters
    ----------
    entry
        Entry to narrow

    needs_facets
        The facets the caller said they would ask about, i.e. `needs_facets` as
        [Catalogue.find][(m).Catalogue.find] takes it

    Returns
    -------
    :
        A copy holding only the named facets, and recording that in its
        [facets_loaded][(m).CatalogueEntry.facets_loaded]

        The columns come too, because they are the row rather than a document. An
        entry which was already built for only some facets cannot answer for more
        than it did, so the two sets are intersected rather than the new one replacing
        the old.
    """
    loaded = frozenset(needs_facets) | frozenset(DATASET_FACET_COLUMNS)
    if entry.facets_loaded is not None:
        loaded &= entry.facets_loaded

    return replace(
        entry,
        project_facets={
            name: value
            for name, value in entry.project_facets.items()
            if name in loaded
        },
        other_terms={
            name: value for name, value in entry.other_terms.items() if name in loaded
        },
        facets_loaded=loaded,
    )


@dataclass(frozen=True)
class InMemoryCatalogue:
    """
    A catalogue held entirely in memory

    Intended for tests and for prototyping, and expected to stay that way: it lets
    everything built on top of [Catalogue][(m).Catalogue] be written and tested
    without a database, which is how each new piece of this package gets written.

    The database-backed one is [esmporium.db.DatabaseCatalogue][]. The two have to
    give the same answers -- that is what makes testing against this one mean anything
    -- and `test_solving_against_the_database_matches_the_in_memory_catalogue` is what
    holds them together.

    Each entry is a version. Entries sharing a
    [dataset_id][(m).CatalogueEntry.dataset_id] are versions of one dataset, and a
    lookup chooses between them by
    [choose_version_per_dataset][(m).choose_version_per_dataset], as the database does.
    An entry with no `dataset_id` is a dataset of its own, keyed by its `id`.
    """

    entries: tuple[CatalogueEntry, ...]
    """The dataset versions available"""

    parents: Mapping[int, int | None] = field(default_factory=dict)
    """
    Entry ID -> the ID of the version it branched from, or `None` for a root

    The three cases are written as three different things, so that this can say
    everything [ParentStatus][(m).ParentStatus] can say about a root or an absence:

    - an ID maps to another ID: that is the parent
    - an ID maps to `None`: the dataset was looked at and declares no parent
    - an ID is **absent**: nobody has looked

    Writing a root as a missing key would merge the second and third, which is the
    distinction worth keeping -- one is the end of the chain, the other is work
    waiting to be done.

    Both ends of every entry here have to be datasets this catalogue holds, which is
    checked when it is built.
    """

    time_ranges: Mapping[int, Sequence[TimeRangeRecord]] = field(default_factory=dict)
    """
    Entry ID -> everything recorded about what its data spans

    An entry absent from here has nothing recorded, which is what "nobody has
    enriched this yet" is. Filled into an entry when a lookup asks for
    `needs_time_info`.
    """

    branch_points: Mapping[int, Sequence[BranchPoint]] = field(default_factory=dict)
    """
    Entry ID -> where it branched from the parent `parents` records, once per pair of
    axes

    Absent, or empty, when nothing has recorded it.
    """

    aux_links: Mapping[tuple[int, str], RecordedAuxLink] = field(default_factory=dict)
    """
    (Data entry ID, aux variable) -> the link recorded for it

    Absent is "nobody has looked", which a solve reports as `NEEDS_FIND_AUX`.
    """

    own_branches: Mapping[int, OwnBranch] = field(default_factory=dict)
    """
    Entry ID -> what it says about where it branched, from its own metadata

    Absent is [NOT_READ][esmporium.requirements.catalogue.NOT_READ]: nothing read.
    """

    def __post_init__(self) -> None:
        """
        Check that no two entries share an ID and that every relation resolves

        Raises
        ------
        DuplicateEntryIDError
            Two or more entries have the same `id`

        UnknownReferenceError
            `parents`, `time_ranges` or `branch_points` names a dataset this catalogue
            does not hold
        """
        # `Counter` rather than counting each ID against the whole list, which rescans
        # it once per entry. This class stands in for a real catalogue, so it should
        # not go quadratic on the number of datasets.
        counts = Counter(entry.id for entry in self.entries)
        collisions = {
            entry_id: count for entry_id, count in counts.items() if count > 1
        }
        if collisions:
            raise DuplicateEntryIDError(collisions)

        # After the duplicate check, so that a catalogue built wrongly in both ways
        # reports the IDs first: a repeated ID makes "which dataset is this?"
        # unanswerable, which is the more fundamental complaint.
        known = set(counts)
        referenced = set(self.parents) | {
            parent_id for parent_id in self.parents.values() if parent_id is not None
        }
        unknown = referenced - known
        if unknown:
            raise UnknownReferenceError("parents", unknown)

        for field_name in ("time_ranges", "branch_points", "own_branches"):
            unknown = set(getattr(self, field_name)) - known
            if unknown:
                raise UnknownReferenceError(field_name, unknown)

    def with_time_info(self, entry: CatalogueEntry) -> CatalogueEntry:
        """
        Get an entry as a lookup asked for `needs_time_info` would have built it

        Parameters
        ----------
        entry
            Entry to fill in

        Returns
        -------
        :
            A copy carrying what [time_ranges][(c).time_ranges] and
            [own_branches][(c).own_branches] record for it
        """
        return replace(
            entry,
            time_ranges=tuple(self.time_ranges.get(entry.id, ())),
            own_branch=self.own_branches.get(entry.id, NOT_READ),
        )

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
        Find every dataset which matches a query, as one version of each

        Parameters
        ----------
        query
            Query to match

        allow_retracted
            Whether retracted versions count

        version_pins
            Dataset ID -> the only version of it which counts

        version_rank
            How to choose between the versions of one dataset, most important first.
            A dataset whose versions are still tied after every ranker is reported in
            [ambiguous][(m).FoundDatasets.ambiguous]. See
            [Requirement.version_rank][esmporium.requirements.Requirement.version_rank].

        needs_facets
            Honoured, although there is nothing here to skip: these entries are already
            in memory, so narrowing them saves no work at all.

            It is honoured anyway because this catalogue is what everything built on
            [Catalogue][(m).Catalogue] is tested against.

            Matching happens first, against the entries as they are held, so a query
            naming a facet outside `needs_facets` still matches on it.

        needs_time_info
            Whether to fill each entry's time ranges in, from
            [time_ranges][(c).time_ranges]

        Returns
        -------
        :
            Matching entries, in the order they were given to the catalogue

            Narrowed to `needs_facets` when one was given, as `_narrowed` in this
            module describes.

        Raises
        ------
        ClashingFacetsError
            `query` sets the same facet in more than one place

        """
        asked = asked_facets(query)
        by_dataset: dict[int, list[CatalogueEntry]] = {}
        for entry in self.entries:
            by_dataset.setdefault(dataset_key(entry), []).append(entry)

        choice = choose_version_per_dataset(
            by_dataset.items(),
            version_of=lambda entry: entry.version,
            retracted_of=lambda entry: entry.retracted,
            allow_retracted=allow_retracted,
            version_pins=version_pins,
            best=lambda versions: best_by(version_rank, versions),
        )

        def served(entry: CatalogueEntry) -> CatalogueEntry:
            if needs_time_info:
                entry = self.with_time_info(entry)
            if needs_facets is not None:
                entry = _narrowed(entry, needs_facets)
            return entry

        matched = {
            dataset_key(entry) for entry in self.entries if matches_facets(asked, entry)
        }
        return FoundDatasets(
            (served(entry) for entry in choice.chosen if dataset_key(entry) in matched),
            (
                AmbiguousVersions(dataset_id, tuple(served(each) for each in versions))
                for dataset_id, versions in choice.ambiguous
                if dataset_id in matched
            ),
            (pin for pin in choice.unhonoured_pins if pin.dataset_id in matched),
        )

    def resolve(self, ref: DatasetRef) -> int:
        """
        Get the ID of the one dataset a ref names

        Parameters
        ----------
        ref
            The ref

        Returns
        -------
        :
            The dataset's ID, i.e. its entries'
            [dataset_id][(m).CatalogueEntry.dataset_id], or the `id` of an entry
            which has none

        Raises
        ------
        DatasetRefNotFoundError
            It names no dataset, or several

        DatasetRefMismatchError
            Its ID names a dataset its filters do not
        """
        columns = {
            dataset_key(entry): {
                name: getattr(entry, name) for name in DATASET_FACET_COLUMNS
            }
            for entry in self.entries
        }
        return resolve_against(ref, columns)

    def aux_of(
        self,
        entry: CatalogueEntry,
        variable: str,
        *,
        allow_retracted: bool = False,
        needs_facets: Collection[str] | None = None,
    ) -> AuxLookup:
        """
        Get the aux version linked to a data version, as `aux_links` records it

        Parameters
        ----------
        entry
            The data version. Only its `id` is read.

        variable
            The aux variable

        allow_retracted
            Whether a retracted linked aux version counts

        needs_facets
            Honoured, as for [find][(c).find]

        Returns
        -------
        :
            What the link says
        """
        recorded = self.aux_links.get((entry.id, variable))
        if recorded is None:
            return AuxLookup(AuxStatus.NOT_LOOKED_FOR)

        if recorded.status is not AuxStatus.FOUND:
            return AuxLookup(recorded.status, basis=recorded.basis, tied=recorded.tied)

        aux = next(each for each in self.entries if each.id == recorded.aux_id)
        if aux.retracted and not allow_retracted:
            return AuxLookup(AuxStatus.NO_USABLE_VERSION, aux, basis=recorded.basis)

        if needs_facets is not None:
            aux = _narrowed(aux, needs_facets)

        return AuxLookup(AuxStatus.FOUND, aux, basis=recorded.basis)

    def parent_of(
        self,
        entry: CatalogueEntry,
        *,
        allow_retracted: bool = False,
        needs_facets: Collection[str] | None = None,
        needs_time_info: bool = False,
    ) -> ParentLookup:
        """
        Get the version a version branched from, as `parents` records it

        Parameters
        ----------
        entry
            Version whose parent is wanted. Only its `id` is read, so an entry
            narrowed to a few facets can still be asked.

        allow_retracted
            Whether a retracted parent counts. The parent `parents` records is checked
            against it, and is
            [NO_USABLE_VERSION][(m).ParentStatus.NO_USABLE_VERSION] if it is
            retracted and that is not allowed.

        needs_facets
            Honoured, so that a parent from here answers for exactly what a parent
            from [esmporium.db.DatabaseCatalogue][] would.

        needs_time_info
            Whether to fill the parent's time ranges in, and give where `entry`
            branched from it, from [time_ranges][(c).time_ranges] and
            [branch_points][(c).branch_points]

        Returns
        -------
        :
            The parent, or which situation was met

            `provenance` is always empty: nothing here knows where its answers came
            from, and inventing a phrase would make this catalogue claim more than it
            was told.

        """
        if entry.id not in self.parents:
            return ParentLookup(ParentStatus.NOT_LOOKED_FOR)

        parent_id = self.parents[entry.id]
        if parent_id is None:
            return ParentLookup(ParentStatus.ROOT)

        # `__post_init__` checked that every ID here is one of ours, so this cannot
        # come up empty.
        parent = next(each for each in self.entries if each.id == parent_id)
        if parent.retracted and not allow_retracted:
            return ParentLookup(ParentStatus.NO_USABLE_VERSION)

        if needs_facets is not None:
            parent = _narrowed(parent, needs_facets)

        if not needs_time_info:
            return ParentLookup(ParentStatus.FOUND, parent)

        return ParentLookup(
            ParentStatus.FOUND,
            self.with_time_info(parent),
            branch_points=tuple(self.branch_points.get(entry.id, ())),
        )
