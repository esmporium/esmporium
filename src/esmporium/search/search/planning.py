"""
Working out which searches a requirement asks for

A requirement says what an analysis needs. Searching is a separate step, and a narrower
one: a search API answers "what exists that matches these facets?", one set of facets
at a time. This module is the join between the two -- it reads the tree and says which
searches have to be fired to have any chance of satisfying it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from esmporium.formatting import readable_list
from esmporium.query import (
    NoTargetProjectError,
    QueryCanonical,
    QueryProtocol,
    translate_canonical_to_projects,
)
from esmporium.requirements import (
    Ancestors,
    Requirement,
    Sibling,
    effective_query,
    sibling_query,
    walk_leaves,
)
from esmporium.requirements.roles import ROLE_SEPARATOR

if TYPE_CHECKING:
    from collections.abc import Mapping

# Aux datasets (from `Aux`) are not searched for here: `find_aux_by_id` finds them with
# one narrow search per model, grid and variable. Sibling queries did not need a field
# of their own: a sibling is searched for like a leaf, under the role path it fills
# (`control.rlut`), so everything downstream of `leaves` -- the sub-searches, and which
# part of a requirement came back empty -- names it without knowing it is one.


@dataclass(frozen=True)
class LeafSearch:
    """
    One query to search for, and the roles which asked for it
    """

    query: QueryCanonical
    """
    The query to search for

    This is the leaf's *effective* query: its own query with the requirement's
    `where` added, which is the same query
    [solve][esmporium.requirements.solve] matches the catalogue against. So what is
    searched for and what is later solved for cannot drift apart.
    """

    roles: tuple[str, ...]
    """
    The role paths which asked for this query, in tree order

    Usually one. It is several when two leaves ask for exactly the same thing under
    different roles, which is a real thing to write. A
    [Sibling][esmporium.requirements.Sibling] asks under the path it fills, e.g.
    `control.rlut`.

    Never empty.
    """


@dataclass(frozen=True)
class SearchPlan:
    """
    Everything a requirement needs searched for, before any of it is sent
    """

    leaves: tuple[LeafSearch, ...]
    """
    One entry per distinct query the tree asks for, in tree order

    A leaf's own query, and its sibling's straight after it when it has one: a sibling
    is found by matching facets, so it has to be searched for like any other dataset.

    Empty is not possible: a tree has at least one leaf, and a leaf's query has to
    set at least one facet
    (see [EmptyLeafQueryError][esmporium.requirements.EmptyLeafQueryError]).
    """

    ancestry_until: tuple[QueryCanonical, ...] = ()
    """
    Where each of the tree's lineages stops walking back, deduplicated, in tree order

    One entry per distinct [Ancestors.until][esmporium.requirements.Ancestors.until]
    below the tree, and empty for a requirement with no lineage in it.
    """


def _dedupe_key(query: QueryCanonical) -> str:
    """
    Get a key which is equal for two queries exactly when they would search the same

    Parameters
    ----------
    query
        Query to key

    Returns
    -------
    :
        A key which is equal exactly for queries which would build the same request
    """
    # `sort_keys` so the key does not depend on the order the mappings happen to be
    # in, matching `Requirement.canonical_json`.
    return json.dumps(query.model_dump(mode="json"), sort_keys=True)


def to_search_plan(requirement: Requirement) -> SearchPlan:
    """
    Work out which queries have to be searched for to satisfy a requirement

    One query per leaf, with the requirement's `where` added, deduplicated so that
    two roles asking for the same dataset are searched for once. A leaf with a
    [Sibling][esmporium.requirements.Sibling] asks for the sibling's query too.

    The plan deliberately says nothing about projects. A query may name several, or
    none; turning that into the searches to actually run is
    [plan_sub_searches][(m).plan_sub_searches]' job, because which query class each
    project uses is a choice made at search time.

    **Why there is no version argument.** A requirement's version pins are applied when
    a version is chosen, in [find_datasets][esmporium.db.find_datasets], never sent to
    the search. Every version an index holds is saved (nothing sends `latest=`), and
    sending pins would cost far more than it saves:

    - *little to save*: measured on CMIP6 Amon `tas` (four experiments, 1,667
      datasets, 2026-12-17), 89% have one version, 9% two, 2% three or four, so
      asking for one version rather than all shrinks a response by about 12%;
    - *pins are per dataset, searches are per facet set*: 40 pinned datasets over 40
      models would become 40 searches, rather than one over all 40 models;
    - *it reaches nothing new*: an index which does not hold an old version (STAC,
      for CMIP6, keeps the latest only) does not return it when asked by version
      either.

    Parameters
    ----------
    requirement
        Requirement to plan the searches for

    Returns
    -------
    :
        The queries to search for, in tree order, and how far back any lineage below
        the tree has to be followed

    Raises
    ------
    ConflictingFacetsError
        The requirement's `where` and one of its leaves set the same facet to
        different values. Near-unreachable.

    ClashingFacetsError
        The requirement's `where` and one of its leaves agree on a facet's value but
        keep it in different homes. Near-unreachable, as above.

    Examples
    --------
    >>> from esmporium.query import Query
    >>> from esmporium.requirements import all_of, leaf, requirement
    >>>
    >>> ecs = requirement(
    ...     name="ecs",
    ...     tree=all_of(
    ...         leaf(Query(variable="tas"), "tas"),
    ...         leaf(Query(variable="rlut"), "rlut"),
    ...     ),
    ...     group_by=("model",),
    ...     where=Query(project="CMIP7", experiment="abrupt-4xCO2"),
    ... )
    >>> plan = to_search_plan(ecs)
    >>> for leaf_search in plan.leaves:
    ...     print(leaf_search.roles, leaf_search.query.variable)
    ('tas',) ('tas',)
    ('rlut',) ('rlut',)

    The requirement's `where` is part of every query, so a search is no broader than
    the requirement is:

    >>> plan.leaves[0].query.experiment
    ('abrupt-4xCO2',)

    A lineage adds no searches -- its datasets are reached by following links, not by
    matching facets -- but the plan carries where it stops, because that is what has to
    be told to whatever follows those links:

    >>> from esmporium.requirements import Ancestors
    >>> to_control = Ancestors(
    ...     until=Query(experiment=("piControl", "esm-piControl")), role="control"
    ... )
    >>> traced = requirement(
    ...     name="ecs",
    ...     tree=leaf(Query(variable="tas"), "tas").with_lineage(to_control),
    ...     group_by=("model",),
    ...     where=Query(project="CMIP7"),
    ... )
    >>> plan = to_search_plan(traced)
    >>> [leaf_search.roles for leaf_search in plan.leaves]
    [('tas',)]
    >>> [query.experiment for query in plan.ancestry_until]
    [('piControl', 'esm-piControl')]

    A sibling is found by matching facets rather than by following links, so it is
    searched for, under the role path it fills:

    >>> from esmporium.requirements import Sibling
    >>> erf = requirement(
    ...     name="erf",
    ...     tree=leaf(Query(variable="rlut"), "rlut").with_lineage(
    ...         Sibling(query=Query(experiment="piClim-control"), role="control")
    ...     ),
    ...     group_by=("model",),
    ...     where=Query(project="CMIP6", experiment="piClim-4xCO2"),
    ... )
    >>> for leaf_search in to_search_plan(erf).leaves:
    ...     print(leaf_search.roles, leaf_search.query.experiment)
    ('rlut',) ('piClim-4xCO2',)
    ('control.rlut',) ('piClim-control',)

    Two roles which want the same dataset are searched for once:

    >>> scaling = requirement(
    ...     name="pattern-scaling",
    ...     tree=all_of(
    ...         leaf(Query(variable="tas"), "field"),
    ...         leaf(Query(variable="tas"), "reference"),
    ...     ),
    ...     group_by=("model",),
    ...     where=Query(project="CMIP7"),
    ... )
    >>> [leaf_search.roles for leaf_search in to_search_plan(scaling).leaves]
    [('field', 'reference')]
    """
    # Keyed by `_dedupe_key`, so that the second role to ask for a query joins the
    # first entry rather than adding another. `dict` keeps insertion order, which is
    # tree order, which is what the plan promises.
    found: dict[str, tuple[QueryCanonical, list[str]]] = {}
    # Same keying, and a `dict` for the same reason: two leaves traced back to the same
    # experiment say so once.
    until: dict[str, QueryCanonical] = {}

    def ask(query: QueryCanonical, path: str) -> None:
        key = _dedupe_key(query)
        if key in found:
            # The alternatives of an `any_of` may fill one role with the same query,
            # which is still one role asking once.
            if path not in found[key][1]:
                found[key][1].append(path)
        else:
            found[key] = (query, [path])

    for role_prefix, leaf_node in walk_leaves(requirement.tree):
        query = effective_query(leaf_node, requirement.where)
        ask(query, f"{role_prefix}{leaf_node.role}")

        lineage = leaf_node.lineage
        if isinstance(lineage, Ancestors):
            until.setdefault(_dedupe_key(lineage.until), lineage.until)

        if isinstance(lineage, Sibling):
            ask(
                sibling_query(query, lineage),
                f"{role_prefix}{lineage.role}{ROLE_SEPARATOR}{leaf_node.role}",
            )

    return SearchPlan(
        leaves=tuple(
            LeafSearch(query=query, roles=tuple(roles))
            for query, roles in found.values()
        ),
        ancestry_until=tuple(until.values()),
    )


@dataclass(frozen=True)
class SubSearch:
    """
    One query, rendered for one project, and what in the requirement asked for it
    """

    roles: tuple[str, ...]
    """
    The role paths which asked for this, in tree order

    Several when two leaves ask for exactly the same dataset under different roles,
    which is searched for once. Never empty. See
    [LeafSearch.roles][(m).LeafSearch.roles].
    """

    project: str
    """The project this was rendered for"""

    query: QueryProtocol
    """
    The query to send, in the style this project uses

    A leaf stores its query canonically. This is that query translated into the query
    class `project` uses, which is the form a facade can build a request from.
    """

    def label(self) -> str:
        """
        Name this sub-search for a message

        Returns
        -------
        :
            The roles which asked for it and the project it went to

        Examples
        --------
        >>> from esmporium.query import Query
        >>> print(SubSearch(roles=("tas",), project="CMIP7", query=Query()).label())
        'tas' (CMIP7)
        >>> print(
        ...     SubSearch(
        ...         roles=("field", "reference"), project="CMIP6", query=Query()
        ...     ).label()
        ... )
        'field' and 'reference' (CMIP6)
        """
        return f"{readable_list(self.roles)} ({self.project})"


def plan_sub_searches(
    requirement: Requirement,
    *,
    project_query_map: Mapping[str, type[QueryProtocol]] | None = None,
) -> tuple[SubSearch, ...]:
    """
    Work out every search a requirement asks for, one project at a time

    Parameters
    ----------
    requirement
        Requirement to plan the searches for

    project_query_map
        Passed to
        [translate_canonical_to_projects][esmporium.query.translate_canonical_to_projects],
        to control which query class each project uses.
        If `None`, the default mapping is used.

    Returns
    -------
    :
        The searches to run, leaves in tree order and, within a leaf, projects in the
        order its query names them

    Raises
    ------
    NoTargetProjectError
        A leaf's query names no project, so there is nothing to search

        Re-raised naming the roles which asked, because a requirement can have many
        leaves and the message is no use if it does not say which one to go and fix.

    ConflictingFacetsError
        The requirement's `where` contradicts one of its leaves. Near-unreachable;
        see [to_search_plan][(m).to_search_plan].

    UnknownProjectError
        A leaf names a project we have no query class for

    FacetNotExpressibleError
        A project's query class cannot express a facet one of the leaves names
    """
    planned: list[SubSearch] = []

    for leaf_search in to_search_plan(requirement).leaves:
        try:
            by_project = translate_canonical_to_projects(
                leaf_search.query, project_query_map=project_query_map
            )
        except NoTargetProjectError as exc:
            # Deliberately not folding in `exc`'s own message: it offers
            # `projects`, which is an argument of `translate_canonical_to_projects`
            # and not something the caller of a requirement-driven search has.
            # The only fix here is to put the facet on the requirement.
            roles = readable_list(leaf_search.roles)
            msg = (
                f"{roles} of requirement {requirement.name!r} names no project, "
                "so there is nothing to search. "
                "Set the `project` facet on that leaf's query, "
                "or on the requirement's `where` if every leaf should have it."
            )
            raise NoTargetProjectError(msg) from exc

        planned.extend(
            SubSearch(roles=leaf_search.roles, project=project, query=query)
            for project, query in by_project.items()
        )

    return tuple(planned)
