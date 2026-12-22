"""
The requirement tree: what an analysis needs, and in what shape

A requirement is a tree: one root at the top, branching at each internal node
downward to leaves at the tips (a leaf is a node with no children).

Determining whether a requirement can be met is the job of
[esmporium.requirements.solve][].
Please see [esmporium.requirements.solve][] for an explanation of how this works.

The one rule to hold onto is what each of them takes: **a leaf takes a query
(in any query style), everything else takes nodes.**
"""

# TODO: A note for whoever adds the next node type. The node types are purely additive:
# a new one is one more member of the [Node][(m).Node] union, one more entry in
# [NODE_TYPES][(m).NODE_TYPES], and one more branch in each of
# [apply_to_leaves][(m).apply_to_leaves], [walk_leaves][(m).walk_leaves],
# [walk_constraints][(m).walk_constraints] and [role_paths][(m).role_paths]. Nothing
# already here is reshaped. Those four functions each end in a `TypeError` rather than
# a silent fallthrough, so a forgotten branch fails loudly.
# There are two more in another module: `_eval_tree` and `_label` in
# [esmporium.requirements.solve][], which dispatch on the node type and fail the
# same way.

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from enum import Enum
from typing import Annotated, Literal, TypeVar, Union, cast

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from esmporium.formatting import readable_list
from esmporium.query import (
    CANONICAL_FACETS,
    ClashingFacetsError,
    QueryCanonical,
    QueryProtocol,
    modelled_facet_names,
)
from esmporium.requirements.catalogue import (
    accept_any_query_style,
    set_facets,
    to_stored_query,
)
from esmporium.requirements.constraints import (
    AnyConstraint,
    ChecksItsLeaf,
    ChecksItsLineage,
    ChecksItsRoles,
    Constraints,
    check_constraint,
)
from esmporium.requirements.dataset_ref import VersionPin
from esmporium.requirements.ranking import (
    DEFAULT_VERSION_RANK,
    FacetRank,
    Ranker,
    Rankers,
)
from esmporium.requirements.relations import (
    Ancestors,
    Aux,
    Relation,
    Sibling,
    check_aux_roles,
)
from esmporium.requirements.roles import ROLE_SEPARATOR, check_role

NODE_MODEL_CONFIG = ConfigDict(frozen=True, extra="forbid")
"""
Model config shared by the nodes of a tree

*Frozen* so that, in order to change a node, a user must make a new node.
The reason is [requirement_hash][(m).Requirement.requirement_hash]: a
requirement is fingerprinted and stored, and anything which could be
edited afterwards would leave that fingerprint
describing something which no longer exists.
"""


# A note for developers:
# This looks like a duplicate of
# [ClashingFacetsError][esmporium.query.ClashingFacetsError] and is not one, so it
# stays here rather than moving to `esmporium.query`.
# This error is about values, rather than facets.
class ConflictingFacetsError(ValueError):
    """
    Raised when a facet is set to different values for the same dataset

    Repeating a facet is fine as long as the values agree *and* both sides keep it in
    the same home. Agreeing on the value but disagreeing on the home -- a declared
    field on one side, `other_terms` on the other -- raises
    [ClashingFacetsError][esmporium.query.ClashingFacetsError] instead.
    """

    def __init__(self, role: str, facets: Iterable[str], source_name: str) -> None:
        """
        Initialise the error

        Parameters
        ----------
        role
            Role of the leaf whose query is being added to

        facets
            Facets which are set differently

        source_name
            What to call, in the message, the thing the other values came from,
            e.g. `"where"`. A label for the reader, not the values themselves.
        """
        self.role = role
        self.facets = tuple(sorted(facets))
        super().__init__(
            f"{source_name} sets {readable_list(self.facets)} "
            f"differently to leaf {role!r}. "
            f"Set each facet once: on the leaf or in {source_name}, not both. "
            "Repeating a facet with the same values is fine, "
            "it is only a disagreement which is refused."
        )


class ConflictingLineageError(ValueError):
    """
    Raised when a leaf is given a second, different lineage
    """

    def __init__(self, role: str, had: str, given: str) -> None:
        """
        Initialise the error

        Parameters
        ----------
        role
            Role of the leaf which already has a lineage

        had
            Role the lineage it already has files its last member under

        given
            Role the incoming lineage would file its last member under
        """
        self.role = role
        self.had = had
        self.given = given
        super().__init__(
            f"Leaf {role!r} already has a lineage, filed under {had!r}, "
            f"and was given another, filed under {given!r}. "
            "A leaf has one lineage, so set it once: on the leaf or above it, not "
            "both. Giving a leaf the lineage it already has is fine, it is only a "
            "disagreement which is refused."
        )


class LineageStartsAtTargetError(ValueError):
    """
    Raised when a leaf's datasets already match where its lineage says to stop
    """

    def __init__(
        self, role: str, lineage_role: str, facets: Mapping[str, tuple[str, ...]]
    ) -> None:
        """
        Initialise the error

        Parameters
        ----------
        role
            Role of the leaf

        lineage_role
            Role the lineage files its last member under

        facets
            Facets the lineage's `until` sets, as
            [set_facets][esmporium.requirements.set_facets] gives them
        """
        self.role = role
        self.lineage_role = lineage_role
        self.facets = dict(facets)
        # `describe_query`'s format, written out because that lives in
        # `esmporium.requirements.solve`, which imports this module.
        described = ", ".join(
            f"{facet}={'|'.join(values)}" for facet, values in self.facets.items()
        )
        super().__init__(
            f"Leaf {role!r} selects only datasets which already match the `until` of "
            f"its lineage filed under {lineage_role!r} ({described}), "
            "so the lineage would be looking for an ancestor of the kind of dataset "
            "it starts from. "
            "`esmporium.db.find_parents_by_id` stops at a dataset matching `until` and "
            "records no parent for it, so this lineage would never resolve. "
            "Name the experiment the chain really ends at, or, to trace a dataset "
            "back to another of its own kind, say in `until` how the two differ."
        )


class SiblingOfItsOwnKindError(ValueError):
    """
    Raised when a leaf's datasets already match what its sibling is looked for with
    """

    def __init__(
        self, role: str, sibling_role: str, facets: Mapping[str, tuple[str, ...]]
    ) -> None:
        """
        Initialise the error

        Parameters
        ----------
        role
            Role of the leaf

        sibling_role
            Role the sibling is filed under

        facets
            Facets the sibling's `query` sets, as
            [set_facets][esmporium.requirements.set_facets] gives them
        """
        self.role = role
        self.sibling_role = sibling_role
        self.facets = dict(facets)
        described = ", ".join(
            f"{facet}={'|'.join(values)}" for facet, values in self.facets.items()
        )
        super().__init__(
            f"Leaf {role!r} selects only datasets which already match the `query` of "
            f"its sibling filed under {sibling_role!r} ({described}), so every "
            "dataset it chooses would be looked for a sibling of its own kind, and "
            "the only one that rule can find is the dataset itself. Name the "
            "experiment the leaf is for, e.g. the piClim run rather than "
            "piClim-control."
        )


class DuplicateRoleError(ValueError):
    """Raised when two parts of a requirement which are both used share a role."""

    def __init__(self, roles: Iterable[str]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        roles
            The duplicated roles
        """
        self.roles = tuple(sorted(roles))
        super().__init__(
            f"Roles {readable_list(self.roles)} are used more than once. "
            "A role names one dataset, so a repeat leaves no way to say which "
            "dataset is meant. "
            "Give the leaves distinct roles, with `leaf(query=..., role=...)`, or put "
            "each in a `scope` of its own, which puts its name in front of every role "
            "below it. "
            "A role may also repeat across the alternatives of an `any_of`, "
            "because only one of those is ever used."
        )


class NotANodeError(TypeError):
    """
    Raised when something which is not a node is used where a node is needed

    Most often a facet value written where a leaf was meant.
    A leaf takes a query; everything else takes nodes.
    """

    def __init__(self, value: object) -> None:
        """
        Initialise the error

        Parameters
        ----------
        value
            What was passed
        """
        self.value = value
        allowed = readable_list([node_type.__name__ for node_type in NODE_TYPES])
        super().__init__(
            f"Expected a node, i.e. one of {allowed}, "
            f"got {type(value).__name__}: {value!r}. "
            "A leaf takes a query, everything else takes nodes."
        )


class EmptyLeafQueryError(ValueError):
    """
    Raised when a leaf's query sets no facets

    Deliberately *not* an error one level down: the catalogue's
    [matches][esmporium.requirements.matches] treats a query which sets no facets as
    "no constraint", and so matches every entry. That is the right answer to the
    question as asked there. Asking nothing and requiring nothing are different
    questions, and this is the second one.
    """

    def __init__(self, role: str) -> None:
        """
        Initialise the error

        Parameters
        ----------
        role
            Role of the leaf
        """
        self.role = role
        super().__init__(
            f"The query on leaf {role!r} sets no facets, "
            "so it identifies no particular dataset "
            "and would claim every dataset in the catalogue. "
            "Name at least one facet, e.g. the variable. "
            "This is refused here rather than left to the solver because it fails a "
            "long way from the mistake: solving an empty query reports an ambiguous "
            "group with as many candidates as the catalogue holds, "
            "rather than an error where the requirement was written."
        )


# A note for developers: this is the only check in this package which consults
# `esmporium.query` for *names* rather than translating with it, and the reason is that
# `group_by` and a `FacetRank`'s facet are the only facets in a requirement which
# arrive as bare strings. A leaf's query carries its facets in homes which already say
# how to read them; `group_by=("realm",)` says nothing, so the name is all there is to
# go on.
#
# Deliberately not a check against the data.
# a raw search document records far more than any query class names (`mip_era`,
# `member_id`, `variable_long_name`, CORDEX's `driving_source_id`), and grouping on one
# of those is a real analysis. That is what `group_by_other_terms` is for, and nothing
# in it is checked here. The data question -- "a facet we model, but did anything record
# it?" -- is the solver's, and is
# [UngroupableFacetError][esmporium.requirements.UngroupableFacetError].
class UnmodelledFacetError(ValueError):
    """
    Raised when a requirement groups or ranks on a facet name we do not model
    """

    def __init__(self, facets: Iterable[str], field_name: str) -> None:
        """
        Initialise the error

        Parameters
        ----------
        facets
            The names we do not model

        field_name
            Field they were set on, e.g. `"group_by"`
        """
        self.facets = tuple(sorted(facets))
        self.field_name = field_name
        modelled = readable_list(sorted(modelled_facet_names()))
        super().__init__(
            f"{field_name} names {readable_list(self.facets)}, "
            f"which {'is' if len(self.facets) == 1 else 'are'} not "
            f"a facet any query class models. We model: {modelled}. "
            "For a facet only a search document knows (e.g., `mip_era`, "
            "`variable_long_name`, CORDEX's `cordex-cmip6:driving_source_id`), "
            f"use `{field_name}_other_terms` instead, which is never translated and "
            "never checked -- so the name has to be spelled exactly as the search "
            "document spells it."
        )


def _homes(query: QueryCanonical) -> tuple[dict[str, tuple[str, ...]], ...]:
    """
    Get a query's facets, split by the home each sits in

    Parameters
    ----------
    query
        Query to split

    Returns
    -------
    :
        The facets it declares as fields, its query-specific facets, and its
        `other_terms`, in that order -- the three homes, always in the same order, so
        that two queries can be merged home by home
    """
    declared = {
        name: values
        for name in sorted(CANONICAL_FACETS)
        if (values := getattr(query, name))
    }

    return declared, dict(query.query_specific_facets), dict(query.other_terms)


def add_facets(
    query: QueryCanonical,
    incoming: QueryCanonical,
    role: str,
    source_name: str,
) -> QueryCanonical:
    """
    Add one query's facets to a leaf's query

    Each facet keeps the home its writer gave it, so a facet in `other_terms` stays in
    `other_terms` even when esmporium models it. `other_terms` is an escape hatch, and
    an escape hatch which quietly rewrites what you put in it is not one.

    The cost is that one facet written into two different homes makes two different
    requirements, which hash differently. That is the honest answer: a home is chosen
    rather than guessed at, so choosing another one asks another question.

    Parameters
    ----------
    query
        The leaf's query, i.e. the one being added to

    incoming
        Query whose facets are added to `query`

    role
        Role of the leaf, used in error messages

    source_name
        What to call `incoming` in error messages, e.g. `"where"`.
        A label for the reader; `incoming` carries the facets themselves.

    Returns
    -------
    :
        `query` with `incoming`'s facets added

    Raises
    ------
    ConflictingFacetsError
        `incoming` and `query` set the same facet to different values

    ClashingFacetsError
        Between them they set one facet in two different homes, so where the facet
        belongs would be ambiguous. Only reported when the values agree, since a
        disagreement about the value is checked first and is the more useful complaint.

    Examples
    --------
    >>> from esmporium.query import Query, QueryCanonical
    >>> from esmporium.requirements import set_facets
    >>> added = add_facets(
    ...     QueryCanonical(variable=("tas",)),
    ...     QueryCanonical(experiment=("1pctCO2",)),
    ...     "field",
    ...     "where",
    ... )
    >>> set_facets(added)
    {'experiment': ('1pctCO2',), 'variable': ('tas',)}

    A facet a query style names but we have no canonical name for keeps its own home,
    rather than being pushed into the escape hatch:

    >>> from esmporium.query import QueryCMIP5, to_canonical
    >>> added = add_facets(
    ...     to_canonical(QueryCMIP5(variable="tas")),
    ...     to_canonical(QueryCMIP5(product="output1")),
    ...     "field",
    ...     "where",
    ... )
    >>> added.query_specific_facets
    {'product': ('output1',)}
    >>> added.other_terms
    {}
    """
    already = set_facets(query)
    to_add = set_facets(incoming)

    conflicts = {
        name for name, values in to_add.items() if already.get(name, values) != values
    }
    if conflicts:
        raise ConflictingFacetsError(role, conflicts, source_name)

    merged = tuple(
        {**mine, **theirs} for mine, theirs in zip(_homes(query), _homes(incoming))
    )
    declared, query_specific, other = merged

    # One facet, two homes: the leaf put it in `other_terms` and `incoming` declares
    # it. Nothing can decide which wins, and it is the same ambiguity a single query
    # naming a facet twice would raise, so it raises the same error.
    seen = [name for home in merged for name in home]
    doubled = {name for name in seen if seen.count(name) > 1}
    if doubled:
        raise ClashingFacetsError(doubled)

    # `model_validate` rather than `QueryCanonical(**declared, ...)` because expanding
    # a `dict[str, tuple[str, ...]]` into the keywords has to type-check against every
    # parameter, `source_query` included, which it cannot.
    return QueryCanonical.model_validate(
        {
            **declared,
            "query_specific_facets": query_specific,
            "other_terms": other,
        }
    )


class Leaf(BaseModel):
    """
    One dataset (per group) in a role, and everything about that dataset

    Build one with [leaf][(m).leaf], naming both of its parts. A leaf is where every
    fact about a dataset ends up, so what it asks for and what it is for are both worth
    having on the page rather than inferred.
    """

    model_config = NODE_MODEL_CONFIG

    kind: Literal["leaf"] = "leaf"

    query: QueryCanonical
    """
    Query identifying the dataset

    A facet with several values is an OR, exactly as it is when searching:
    `Query(variable=("fLuc", "fLUC"))` matches either spelling. Use `group_by` on the
    [Requirement][(m).Requirement] to turn such a list into one solved group per value
    instead.

    Write it in whichever style suits the project --
    [Query][esmporium.query.Query], [QueryCMIP5][esmporium.query.QueryCMIP5] and
    the rest all work. It is translated on the way in and stored as a
    [QueryCanonical][esmporium.query.QueryCanonical]
    (to make the rest of the package and functionality work)
    """
    # For developers: the reason we store this as `QueryCanonical` is that a stored
    # requirement has to reload into a known class, one question must hash the same
    # whichever style it was written in, and turning a requirement back into searches
    # converts *from* canonical.

    role: str
    """
    The role this leaf plays

    Say what the leaf (i.e. dataset) is *for*.
    A role is the named slot the chosen dataset is filed under,
    and it is what a check refers to later,
    so it wants to read as a job e.g. 'control', 'reference', 'scenario-data'.

    You choose it, freely, subject only to four rules: it cannot be empty, it cannot
    contain a `.` (that separates the parts of a nested path, as in `control.field`),
    it cannot be one of [RESERVED_ROLES][esmporium.requirements.roles.RESERVED_ROLES],
    and no two leaves used together may share the same role. A leaf with a lineage has
    a fifth: its role cannot be the lineage's role either.
    """

    lineage: Relation | None = None
    """
    How this dataset's related datasets -- its control, say -- are found

    `None`, the default, is a leaf which asks for one dataset and nothing around it.

    Set it with [with_lineage][(m).Leaf.with_lineage], which can also be called on a
    node above the leaf to give the same lineage to every leaf below it.

    A lineage adds roles rather than changing this one: a leaf `field` with
    `Ancestors(role="control")` fills `field` and `control.field`, and `chain.0.field`
    and so on for any parents in between. See
    [Ancestors][esmporium.requirements.Ancestors], and
    [Sibling][esmporium.requirements.Sibling] for a related dataset which is not an
    ancestor, found by matching facets instead.
    """

    aux: tuple[Aux, ...] = ()
    """
    The aux datasets this dataset needs: cell areas, land or sea fractions

    Set them with [with_aux][(m).Leaf.with_aux], which can also be called on a node
    above the leaf. Each fills a role below this leaf's, e.g. `nbp.sftlf`, and below
    each member of its lineage too unless
    [Aux.for_lineage][esmporium.requirements.Aux.for_lineage] says not.
    """

    constraints: Constraints = ()
    """
    Judgements this dataset has to pass, beyond matching the query

    A query decides *which* dataset; these decide whether it will do. They see this
    dataset and the chain behind it and nothing else, which is what makes a failure
    local: this leaf becomes unsatisfied, and whatever is around it decides what that
    costs.

    Set them with [with_constraints][(m).Leaf.with_constraints], which can also be
    called on a node above the leaf to give the same judgements to every leaf below it.

    A check which compares one leaf against another cannot go here, because it would
    see only one of them. That belongs on a [Scope][(m).Scope.constraints] or the
    [Requirement][(m).Requirement.constraints].
    """

    _accept_any_style = field_validator("query", mode="before")(accept_any_query_style)

    @field_validator("role")
    @classmethod
    def _valid_role(cls, value: str) -> str:
        return check_role(value)

    @model_validator(mode="after")
    def _aux_roles_are_distinct(self) -> Leaf:
        check_aux_roles(self.role, self.aux)
        return self

    def with_aux(self, *aux: Aux) -> Leaf:
        """
        Add aux datasets this leaf's dataset needs

        Adds rather than replaces, as [with_constraints][(m).Leaf.with_constraints]
        does.

        Parameters
        ----------
        aux
            The aux to add

        Returns
        -------
        :
            Updated leaf

        Raises
        ------
        DuplicateAuxRoleError
            Two aux would be filed under one role
        """
        added = check_aux_roles(self.role, (*self.aux, *aux))
        return self.model_copy(update={"aux": added})

    @model_validator(mode="after")
    def _query_sets_a_facet(self) -> Leaf:
        # After the field validators, so `query` is already canonical and `role` is
        # available to name in the error.
        if not set_facets(self.query):
            raise EmptyLeafQueryError(self.role)

        return self

    @model_validator(mode="after")
    def _role_is_not_its_lineage_role(self) -> Leaf:
        if self.lineage is not None:
            check_lineage_role_differs(self.role, self.lineage)

        return self

    @model_validator(mode="after")
    def _lineage_does_not_start_at_its_target(self) -> Leaf:
        if self.lineage is not None:
            check_lineage_does_not_start_at_target(self.role, self.query, self.lineage)

        return self

    @model_validator(mode="after")
    def _constraints_accept_this_leaf(self) -> Leaf:
        check_constraints_accept_a_leaf(self.role, self.query, self.constraints)
        if self.lineage is not None:
            check_constraints_accept_a_lineage(
                self.role, self.lineage, self.constraints
            )

        return self

    def where(self, query: QueryProtocol) -> Leaf:
        """
        Add a query's facets to this leaf's query

        Takes a query rather than keyword facets, for the same reason
        [Leaf.query][(m).Leaf.query] does: a query in any style can name any facet,
        including one only a project names. Keywords could only reach the facets
        [Query][esmporium.query.Query] declares, so a facet a leaf could hold --
        CMIP5's `product` -- was one `.where()` could not add.

        Whatever `Query` decides about a facet still applies, because the query is
        built before it arrives here: a single value becomes a tuple, so
        `Query(variable="tas")` and `Query(variable=("tas",))` are the same thing, and
        a misspelt known facet name is an error rather than a facet which silently
        matches nothing for ever.

        Parameters
        ----------
        query
            Query whose facets to add, in any style

        Returns
        -------
        :
            Updated leaf

        Raises
        ------
        ConflictingFacetsError
            A facet is already set to a different value

        ClashingFacetsError
            A facet is already set to the same value, but in a different home

        LineageStartsAtTargetError
            The added facets leave this leaf selecting only datasets which match
            where its lineage says to stop

        Exception
            The added facets leave this leaf selecting only datasets one of its
            constraints cannot judge. The type is that constraint's own -- see
            [ChecksItsLeaf][esmporium.requirements.ChecksItsLeaf].
        """
        # Checked here as well as in the model validator which backs it up, for the
        # reason `with_lineage` says: `model_copy` runs no validators. Checked against
        # the combined query, since that is what the leaf will be solved with.
        combined = add_facets(self.query, to_stored_query(query), self.role, "where")
        if self.lineage is not None:
            check_lineage_does_not_start_at_target(self.role, combined, self.lineage)

        check_constraints_accept_a_leaf(self.role, combined, self.constraints)

        return self.model_copy(update={"query": combined})

    def with_lineage(self, lineage: Relation) -> Leaf:
        """
        Set how this leaf's related datasets are found

        Parameters
        ----------
        lineage
            The relation to use

        Returns
        -------
        :
            Updated leaf

        Raises
        ------
        ConflictingLineageError
            This leaf already has a different lineage

        ValueError
            `lineage`'s role is this leaf's role

        LineageStartsAtTargetError
            This leaf selects only datasets which match where `lineage` says to stop

        SiblingOfItsOwnKindError
            `lineage` is a [Sibling][esmporium.requirements.Sibling] and this leaf
            selects only datasets which match what the sibling is looked for with

        Exception
            One of this leaf's constraints refuses `lineage`. The type is that
            constraint's own -- see
            [ChecksItsLineage][esmporium.requirements.ChecksItsLineage].
        """
        if self.lineage is not None and self.lineage != lineage:
            raise ConflictingLineageError(self.role, self.lineage.role, lineage.role)

        # Checked here as well as in the model validators which back them up, because
        # `model_copy` runs no validators at all.
        check_lineage_role_differs(self.role, lineage)
        check_lineage_does_not_start_at_target(self.role, self.query, lineage)
        check_constraints_accept_a_lineage(self.role, lineage, self.constraints)

        return self.model_copy(update={"lineage": lineage})

    def with_constraints(self, *constraints: AnyConstraint) -> Leaf:
        """
        Add judgements this leaf's dataset has to pass

        Adds rather than replaces, which is the difference from
        [with_lineage][(m).Leaf.with_lineage]. A dataset has one chain behind it, so a
        second lineage contradicts the first; judgements accumulate, and two of them
        are simply both true. So this can be called more than once, and a leaf can pick
        up judgements from several nodes above it.

        Parameters
        ----------
        constraints
            The judgements to add, each anything with an
            `evaluate(view, catalogue)` method

        Returns
        -------
        :
            Updated leaf

        Raises
        ------
        NotAConstraintError
            One of `constraints` cannot act as one

        Exception
            One of `constraints` refuses this leaf, because the leaf can only select
            datasets it cannot judge. The type is that constraint's own -- see
            [ChecksItsLeaf][esmporium.requirements.ChecksItsLeaf].
        """
        # Checked here as well as by the field's own validator, for the reason
        # `with_lineage` gives: `model_copy` runs no validators at all.
        added = tuple(check_constraint(each) for each in constraints)
        check_constraints_accept_a_leaf(self.role, self.query, added)
        if self.lineage is not None:
            check_constraints_accept_a_lineage(self.role, self.lineage, added)

        return self.model_copy(update={"constraints": (*self.constraints, *added)})


class AllOf(BaseModel):
    """
    All children (nodes) are needed

    Build one with [all_of][(m).all_of].
    """

    model_config = NODE_MODEL_CONFIG

    kind: Literal["all_of"] = "all_of"

    children: tuple[Node, ...] = Field(min_length=1)
    """
    What is needed, all of it
    """

    @model_validator(mode="after")
    def _distinct_roles(self) -> AllOf:
        check_roles_are_distinct(self)

        return self

    def where(self, query: QueryProtocol) -> AllOf:
        """
        Add a query's facets to every leaf below this node

        Takes a query for the reason [Leaf.where][(m).Leaf.where] does, and hands it
        to each leaf unchanged.

        Parameters
        ----------
        query
            Query whose facets to add, in any style

        Returns
        -------
        :
            Updated node

        Raises
        ------
        ConflictingFacetsError
            A leaf already sets one of these facets to a different value

        ClashingFacetsError
            A leaf already sets one of these facets to the same value, but in a
            different home
        """
        return apply_to_leaves(self, lambda each_leaf: each_leaf.where(query))

    def with_lineage(self, lineage: Relation) -> AllOf:
        """
        Set how every leaf below this node finds its related datasets

        One lineage, shared: each leaf below gets the same relation, so each resolves
        its own parents under the same role. That is what makes
        `all_of(tas, rsdt, rlut).with_lineage(TO_CONTROL)` mean "every one of these,
        traced back to its own control" rather than "all of these and one control".

        Parameters
        ----------
        lineage
            The relation to use

        Returns
        -------
        :
            Updated node

        Raises
        ------
        ConflictingLineageError
            A leaf below this node already has a different lineage

        ValueError
            `lineage`'s role is the role of a leaf below this node
        """
        return apply_to_leaves(self, lambda each_leaf: each_leaf.with_lineage(lineage))

    def with_aux(self, *aux: Aux) -> AllOf:
        """
        Add aux datasets every leaf below this node needs

        Parameters
        ----------
        aux
            The aux to add, to each leaf

        Returns
        -------
        :
            Updated node

        Raises
        ------
        DuplicateAuxRoleError
            Two aux of one leaf would be filed under one role
        """
        return apply_to_leaves(self, lambda each_leaf: each_leaf.with_aux(*aux))

    def with_constraints(self, *constraints: AnyConstraint) -> AllOf:
        """
        Add judgements every leaf below this node has to pass

        One judgement, applied separately: each leaf below gets the same check, and each
        is judged on its own. That is what makes

            all_of(tas, rsdt, rlut).with_lineage(TO_CONTROL).with_constraints(COVERS)

        mean "every one of these, back to its own control, which must cover it" rather
        than "these three between them must satisfy one check".

        Which means a check that *compares* leaves must not be put here. Pushed down, it
        would reach each leaf separately, where it would find only that leaf to compare
        and pass without having compared anything. A check like that belongs on a
        [Scope][(m).Scope.constraints], which sees every role inside it at once, or on
        the [Requirement][(m).Requirement.constraints], which sees every role.

        Parameters
        ----------
        constraints
            The judgements to add

        Returns
        -------
        :
            Updated node

        Raises
        ------
        NotAConstraintError
            One of `constraints` cannot act as one
        """
        return apply_to_leaves(
            self, lambda each_leaf: each_leaf.with_constraints(*constraints)
        )


class AnyOf(BaseModel):
    """
    Alternatives, in order of preference: the first child which is satisfied is used

    Build one with [any_of][(m).any_of].

    Only an alternative which is *unsatisfied* is passed over. One which is ambiguous,
    or which we could not answer for yet, stops the search there and is reported, so
    a question we have not answered is never read as "no" and quietly replaced by the
    next alternative.

    The alternatives may fill the same roles, because only one of them is ever used.
    """

    model_config = NODE_MODEL_CONFIG

    kind: Literal["any_of"] = "any_of"

    children: tuple[Node, ...] = Field(min_length=2)
    """
    The alternatives, most preferred first

    At least two, because an alternative to nothing is just the node itself, and no
    two the same, because the second of those could never be used.
    """

    @model_validator(mode="after")
    def _alternatives_differ(self) -> AnyOf:
        check_alternatives_differ(self.children)

        return self

    def where(self, query: QueryProtocol) -> AnyOf:
        """
        Add a query's facets to every leaf below this node, in every alternative

        Parameters
        ----------
        query
            Query whose facets to add, in any style

        Returns
        -------
        :
            Updated node

        Raises
        ------
        ConflictingFacetsError
            A leaf already sets one of these facets to a different value

        ClashingFacetsError
            A leaf already sets one of these facets to the same value, but in a
            different home
        """
        return apply_to_leaves(self, lambda each_leaf: each_leaf.where(query))

    def with_lineage(self, lineage: Relation) -> AnyOf:
        """
        Set how every leaf below this node, in every alternative, finds its relations

        A lineage is part of a leaf, so an alternative whose chain cannot be followed
        to the end is an alternative which is not satisfied, and the next is tried.

        Parameters
        ----------
        lineage
            The relation to use

        Returns
        -------
        :
            Updated node

        Raises
        ------
        ConflictingLineageError
            A leaf below this node already has a different lineage

        ValueError
            `lineage`'s role is the role of a leaf below this node
        """
        return apply_to_leaves(self, lambda each_leaf: each_leaf.with_lineage(lineage))

    def with_aux(self, *aux: Aux) -> AnyOf:
        """
        Add aux datasets every leaf below this node needs

        Parameters
        ----------
        aux
            The aux to add, to each leaf

        Returns
        -------
        :
            Updated node

        Raises
        ------
        DuplicateAuxRoleError
            Two aux of one leaf would be filed under one role
        """
        return apply_to_leaves(self, lambda each_leaf: each_leaf.with_aux(*aux))

    def with_constraints(self, *constraints: AnyConstraint) -> AnyOf:
        """
        Add judgements every leaf below this node, in every alternative, has to pass

        An alternative whose leaf fails one is unsatisfied, so the next is tried.

        Parameters
        ----------
        constraints
            The judgements to add

        Returns
        -------
        :
            Updated node

        Raises
        ------
        NotAConstraintError
            One of `constraints` cannot act as one
        """
        return apply_to_leaves(
            self, lambda each_leaf: each_leaf.with_constraints(*constraints)
        )


class OptionalNode(BaseModel):
    """
    Used if it is satisfied, absent otherwise

    Build one with [optional][(m).optional]. Named `OptionalNode` rather than
    `Optional` so that it cannot be confused with `typing.Optional`.

    Only an *unsatisfied* child is treated as absent. One which is ambiguous, or
    which we could not answer for yet, is passed on as it is: "we have not looked yet"
    is not "it is not there".
    """

    model_config = NODE_MODEL_CONFIG

    kind: Literal["optional"] = "optional"

    child: Node
    """What to use if it is there"""

    def where(self, query: QueryProtocol) -> OptionalNode:
        """
        Add a query's facets to every leaf below this node

        Parameters
        ----------
        query
            Query whose facets to add, in any style

        Returns
        -------
        :
            Updated node

        Raises
        ------
        ConflictingFacetsError
            A leaf already sets one of these facets to a different value

        ClashingFacetsError
            A leaf already sets one of these facets to the same value, but in a
            different home
        """
        return apply_to_leaves(self, lambda each_leaf: each_leaf.where(query))

    def with_lineage(self, lineage: Relation) -> OptionalNode:
        """
        Set how every leaf below this node finds its related datasets

        Parameters
        ----------
        lineage
            The relation to use

        Returns
        -------
        :
            Updated node

        Raises
        ------
        ConflictingLineageError
            A leaf below this node already has a different lineage

        ValueError
            `lineage`'s role is the role of a leaf below this node
        """
        return apply_to_leaves(self, lambda each_leaf: each_leaf.with_lineage(lineage))

    def with_aux(self, *aux: Aux) -> OptionalNode:
        """
        Add aux datasets every leaf below this node needs

        Parameters
        ----------
        aux
            The aux to add, to each leaf

        Returns
        -------
        :
            Updated node

        Raises
        ------
        DuplicateAuxRoleError
            Two aux of one leaf would be filed under one role
        """
        return apply_to_leaves(self, lambda each_leaf: each_leaf.with_aux(*aux))

    def with_constraints(self, *constraints: AnyConstraint) -> OptionalNode:
        """
        Add judgements every leaf below this node has to pass

        A leaf which fails one is unsatisfied, so the optional part is absent rather
        than the group failing.

        Parameters
        ----------
        constraints
            The judgements to add

        Returns
        -------
        :
            Updated node

        Raises
        ------
        NotAConstraintError
            One of `constraints` cannot act as one
        """
        return apply_to_leaves(
            self, lambda each_leaf: each_leaf.with_constraints(*constraints)
        )


class Scope(BaseModel):
    """
    A named part of the tree: its name goes in front of every role below it

    Build one with [scope][(m).scope].

    Two jobs, which is why it is one node rather than two:

    - **It lets a role be used twice.** A role names one dataset in a group, so an
      analysis which needs `tas` from abrupt-4xCO2 *and* from abrupt-2xCO2 in the same
      group needs two names for it. Inside `scope("abrupt4x", ...)` the leaf `tas`
      fills `abrupt4x.tas`, and its control `abrupt4x.control.tas`.
    - **It holds the checks which compare the leaves inside it**, such as
      [SameTimeRange][esmporium.requirements.SameTimeRange]. A failure fails the
      scope, so `optional(scope(...))` drops the whole part rather than failing the
      group.

    It changes nothing about what is searched for: the queries below it are the same,
    and only the roles they are filed under change.
    """

    model_config = NODE_MODEL_CONFIG

    kind: Literal["scope"] = "scope"

    name: str
    """
    Name put in front of every role below, e.g. `"abrupt4x"` giving `abrupt4x.tas`

    The same rules as a [role][(m).Leaf.role]: not empty, no `.`, and not one of
    [RESERVED_ROLES][esmporium.requirements.roles.RESERVED_ROLES].
    """

    child: Node
    """What is inside the scope"""

    constraints: Constraints = ()
    """
    Judgements the datasets inside this scope have to pass together

    These see every role path inside the scope at once, named relative to it -- `tas`,
    not `abrupt4x.tas` -- so the same check works whichever scope it is attached to.
    A failure fails the scope, and whatever is around it decides what that costs.

    Set here rather than with [with_constraints][(m).Scope.with_constraints], which
    pushes each check down to every leaf, as it does on every other node.
    """

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        return check_role(value)

    @model_validator(mode="after")
    def _constraints_accept_its_roles(self) -> Scope:
        check_constraints_accept_their_roles(self.constraints, role_paths(self.child))

        return self

    def where(self, query: QueryProtocol) -> Scope:
        """
        Add a query's facets to every leaf below this node

        Parameters
        ----------
        query
            Query whose facets to add, in any style

        Returns
        -------
        :
            Updated node

        Raises
        ------
        ConflictingFacetsError
            A leaf already sets one of these facets to a different value

        ClashingFacetsError
            A leaf already sets one of these facets to the same value, but in a
            different home
        """
        return apply_to_leaves(self, lambda each_leaf: each_leaf.where(query))

    def with_lineage(self, lineage: Relation) -> Scope:
        """
        Set how every leaf below this node finds its related datasets

        Parameters
        ----------
        lineage
            The relation to use

        Returns
        -------
        :
            Updated node

        Raises
        ------
        ConflictingLineageError
            A leaf below this node already has a different lineage

        ValueError
            `lineage`'s role is the role of a leaf below this node
        """
        return apply_to_leaves(self, lambda each_leaf: each_leaf.with_lineage(lineage))

    def with_aux(self, *aux: Aux) -> Scope:
        """
        Add aux datasets every leaf below this node needs

        Parameters
        ----------
        aux
            The aux to add, to each leaf

        Returns
        -------
        :
            Updated node

        Raises
        ------
        DuplicateAuxRoleError
            Two aux of one leaf would be filed under one role
        """
        return apply_to_leaves(self, lambda each_leaf: each_leaf.with_aux(*aux))

    def with_constraints(self, *constraints: AnyConstraint) -> Scope:
        """
        Add judgements every leaf below this node has to pass, one leaf at a time

        The same as on every other node: each check is pushed down to each leaf. A
        check which compares the leaves inside this scope goes in
        [Scope.constraints][(m).Scope.constraints] instead, given to
        [scope][(m).scope] when it is built.

        Parameters
        ----------
        constraints
            The judgements to add

        Returns
        -------
        :
            Updated node

        Raises
        ------
        NotAConstraintError
            One of `constraints` cannot act as one
        """
        return apply_to_leaves(
            self, lambda each_leaf: each_leaf.with_constraints(*constraints)
        )


Node = Annotated[
    Union[Leaf, AllOf, AnyOf, OptionalNode, Scope], Field(discriminator="kind")
]
"""
Any node of a requirement tree

`discriminator="kind"` tells pydantic to pick the member of the union by reading the
literal `kind` field, rather than trying each in turn. That makes validation errors
specific, and is what lets a stored requirement load back into the right node class.
"""

LeafUpdate = Callable[[Leaf], Leaf]
"""An update applied to every leaf below a node"""

NodeT = TypeVar("NodeT", bound=Union[Leaf, AllOf, AnyOf, OptionalNode, Scope])
"""Any node type, kept as itself by the helpers which update leaves"""

NODE_TYPES: tuple[type, ...] = (Leaf, AllOf, AnyOf, OptionalNode, Scope)
"""
The concrete node types, i.e. the members of [Node][(m).Node]

Used to tell a node from something which is merely node-shaped.
A new node type is added here as well as to the union.
"""


class Cardinality(str, Enum):
    """
    How many datasets fill a leaf's role, per group

    See [Requirement.cardinality][(m).Requirement.cardinality] for which to use when.
    """

    ONE = "one"
    """One dataset, or the group is ambiguous"""

    ALL = "all"
    """Every candidate which survived `rank`"""


class Requirement(BaseModel):
    """
    The root of a requirement: the tree, plus how solving splits it into groups

    Build one with [requirement][(m).requirement].

    A requirement is solved once per **group**.

    For example, the equilibrium climate sensitivity across forty models is forty
    groups, each solved and reported on its own. `group_by` names the facets to
    split on; the groups themselves are not listed up front, but discovered during the
    solve process.
    """

    model_config = NODE_MODEL_CONFIG

    name: str
    """
    Name of the analysis, e.g. used to name its query collection

    Yours to choose, and the counterpart to [Leaf.role][(m).Leaf.role]: this names the
    whole calculation ("pattern-scaling", "gregory-method"), a role names one dataset's
    job inside it. One `name` per requirement, many roles beneath it.

    A label, not part of the question: this is the one field
    [requirement_hash][(m).Requirement.requirement_hash] does not cover, so renaming a
    requirement does not make it a different one.
    """

    tree: Node
    """The datasets needed"""

    where: QueryCanonical = Field(default_factory=QueryCanonical)
    """
    Facets added to every leaf's query

    Written and stored exactly as [Leaf.query][(m).Leaf.query] is: any query style is
    accepted and translated on the way in, and each facet keeps its home. A leaf which
    sets one of these facets to a different value is an error, and so is a leaf which
    agrees on the value but keeps the facet in a different home: set each facet once,
    in one home.

    Unlike a leaf's own query, this legitimately sets nothing at all, which is the
    default.
    """

    group_by: tuple[str, ...]
    """
    Facets which define a group, named in facets we model

    Required, deliberately. `("model", "variant_label")` is what most analyses want,
    and is the reason this has no default: a grouping decides what one group is,
    and a requirement which never said so is indistinguishable from one which meant
    something else. Write the usual pair out when it is what you want.

    Every name here has to be one
    [modelled_facet_names][esmporium.query.modelled_facet_names] knows -- a canonical
    facet or a project-specific one like CMIP5's `product` -- and is checked when the
    requirement is built, so a typo is refused rather than quietly producing a group
    of `None`. For a facet only a search document knows, use
    [group_by_other_terms][(m).Requirement.group_by_other_terms].

    Grouping is project-blind, which matters for a facet only some projects have:
    see the note above `_group_values` in [esmporium.requirements.solve][].
    """

    group_by_other_terms: tuple[str, ...] = ()
    """
    Further facets which define a group, named exactly as a search document names them

    The escape hatch, and the same bargain as
    [Query.other_terms][esmporium.query.Query.other_terms]: nothing here is
    translated, normalised or checked, so the names have to be the ones the stored
    documents use.

    Because it is unchecked, a name nothing records is not an error here: every
    dataset answers `None` for it and they all land in one group, whereas the same
    situation in `group_by` raises
    [UngroupableFacetError][esmporium.requirements.UngroupableFacetError]. That is
    the price of not being checked, and it is the point.

    These come after `group_by` in the group's key.

    One thing to know before rebuilding a database: a facet only the documents know
    is answered by whichever of a dataset's documents was stored first, so which
    group a dataset lands in can depend on which index node answered the search
    that first found it. Stable once stored, so this will not shift as you
    re-search. See
    [CatalogueEntry.other_terms][esmporium.requirements.CatalogueEntry.other_terms].
    """

    rank: Rankers = ()
    """
    How to choose between datasets which could fill a role, most important first

    A tuple of [rankers][esmporium.requirements.Ranker], applied in order, each
    narrowing to its best: `rank=(FacetRank("grid_label", ("gn", "gr")),
    FacetRank("variable", ("uas", "sfcWind")))` prefers `gn`, then, among what is
    left, `uas`. A ranker never refuses a candidate: an unlisted value ranks after
    every listed one. A tie which survives every ranker is settled by
    [cardinality][(m).Requirement.cardinality]: ambiguous for `ONE`, all kept for
    `ALL`.

    The order is part of the requirement, and of its hash, because it changes the
    answer. Siblings and aux datasets are not ranked by this: their own matchers and
    linkers choose them.
    """

    version_rank: Rankers = DEFAULT_VERSION_RANK
    """
    How to choose between the versions of one dataset, most important first

    Applied in [Catalogue.find][esmporium.requirements.Catalogue.find], per dataset,
    after retracted versions are dropped and pins applied. The default,
    `(NewestVersion(),)`, never ties. A dataset whose versions are still tied after
    every ranker is reported as ambiguous, naming them, so `version_rank=()` means
    "never choose a version for me". Parents and aux datasets are not ranked by this:
    their version is the one their link records.
    """

    allow_retracted: bool = False
    """
    Whether retracted versions count

    `False`, the default, drops retracted versions before a dataset's version is
    chosen, so a dataset whose newest version was retracted is still found at the one
    before it. [solve][esmporium.requirements.solve] passes this to every
    [Catalogue.find][esmporium.requirements.Catalogue.find] it makes, so one solve
    cannot end up part-answered from two different sets of versions, and checks every
    parent's recorded version against it.

    It changes what entries *say* as well as which come back: it decides which
    version's search documents describe a dataset.
    """

    version_pins: tuple[VersionPin, ...] = ()
    """
    Datasets whose version is fixed: only the pinned version counts

    Applied to every dataset the requirement's own queries find (its leaves and their
    siblings), never to parents or aux datasets, whose version is the one their link
    records. A pinned version which is not held, or is retracted (unless
    [allow_retracted][(c).allow_retracted]), leaves its dataset unfound, and the
    solve says so. Part of the requirement's identity, so pins change its hash.

    Hand-writing pins is not expected: see
    [SolveResult.version_pins][esmporium.requirements.SolveResult.version_pins] and
    [with_version_pins][(c).with_version_pins].
    """

    cardinality: Cardinality = Cardinality.ONE
    """
    How many datasets fill each leaf's role, per group

    [Cardinality.ONE][(m).Cardinality.ONE], the default, is the usual case: a leaf
    fills one slot, so several surviving candidates are a question nobody has
    answered rather than a result.
    The group is reported `ambiguous` and nothing is picked, which is the point --
    guessing would make the analysis depend on which dataset happened to be listed
    first. [rank][(m).Requirement.rank] is how a tie is settled on purpose.

    [Cardinality.ALL][(m).Cardinality.ALL] is for an analysis whose subject *is* the
    spread across candidates.
    Ensemble member (variant) spread is the worked example: the variance across a
    model's variants is one number computed from every variant together, so the leaf
    wants all of them.
    Written with `group_by=("model",)` and `cardinality=Cardinality.ALL`, that is one
    group per model, each holding however many variants that model published.

    Why `Cardinality.ONE` cannot express that, however it is grouped: `group_by`
    splits the
    datasets into groups, and `cardinality` says how many datasets a role holds
    *inside* one group. They are different questions, and grouping does not answer the
    second. Adding `variant_label` to `group_by` does give each of a model's variants a
    home, but a group of its own, which is one answer per variant where the analysis
    wants a single answer computed from all of them. Leaving it out puts them in one
    group, where `"one"` finds several candidates for a slot which holds one, has
    nothing to choose between them, and reports the group `ambiguous` -- correctly,
    because it cannot tell this case from a genuine tie. `"all"` is how the
    requirement says it is not a tie.

    The three cases are worked through side by side in [requirement][(m).requirement].
    """

    constraints: Constraints = ()
    """
    Judgements the whole group has to pass

    These see every role path in the group at once, which is what a check that compares
    one dataset against another needs: two variables wanted over the same years, a
    control which has to cover whichever of several runs was chosen. A failure here
    fails the group, because nothing smaller was being judged.

    The counterpart to [Leaf.constraints][(m).Leaf.constraints] and
    [Scope.constraints][(m).Scope.constraints], and the choice between them is a
    choice about what a failure should cost. A check which only ever looks at one
    dataset wants to be on that leaf, so that a failure is local; one comparing the
    datasets of one part of the tree wants to be on that part's scope.
    """

    _accept_any_style = field_validator("where", mode="before")(accept_any_query_style)

    @field_validator("version_pins")
    @classmethod
    def _one_pin_per_ref(cls, value: tuple[VersionPin, ...]) -> tuple[VersionPin, ...]:
        repeated = sorted(
            {
                pin.dataset.describe()
                for pin in value
                if [each.dataset for each in value].count(pin.dataset) > 1
            }
        )
        if repeated:
            msg = (
                f"{readable_list(repeated, quote=False)} "
                f"{'is' if len(repeated) == 1 else 'are'} pinned more than once; a "
                "dataset has one pinned version."
            )
            raise ValueError(msg)

        return value

    def with_version_pins(self, pins: Iterable[VersionPin]) -> Requirement:
        """
        Get this requirement with its version pins replaced

        Parameters
        ----------
        pins
            The pins, e.g. from a solve's
            [version_pins][esmporium.requirements.SolveResult.version_pins]

        Returns
        -------
        :
            A copy, pinned

        Examples
        --------
        Freeze the versions one solve chose, so that solving again gives the same
        versions however much is republished:

        ```python
        result = solve(req, catalogue)
        locked = req.with_version_pins(result.version_pins())
        ```
        """
        return self.model_copy(update={"version_pins": tuple(pins)})

    @model_validator(mode="after")
    def _check_tree(self) -> Requirement:
        check_root_is_not_optional(self.tree)
        check_roles_are_distinct(self.tree)
        check_constraints_accept_their_roles(self.constraints, role_paths(self.tree))
        check_where_agrees_with_leaves(self.tree, self.where)
        check_lineages_do_not_start_at_their_target(self.tree, self.where)
        check_constraints_accept_their_leaves(self.tree, self.where)
        check_grouping_facets_are_modelled(self.group_by, _ranked_facets(self.rank))

        return self

    def canonical_json(self) -> str:
        """
        Get a canonical JSON representation

        "Canonical" here means one exact string per requirement: sorted keys, so the
        order a mapping happens to be written in does not change the answer, and no
        insignificant whitespace. Lists keep their order, so the order of
        [rank][(m).Requirement.rank], which changes the answer, is part of it.
        Together with queries being translated as they are stored, that is what lets
        two requirements which ask the same thing come out byte for byte identical
        whatever style each was written in.

        This is the whole requirement, `name` included, so it is what to write down when
        one has to be rebuilt later.

        Returns
        -------
        :
            The JSON
        """
        return json.dumps(
            self.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
        )

    def identity_json(self) -> str:
        """
        Get a canonical JSON representation of the question alone, without the name

        The same string as [canonical_json][(m).Requirement.canonical_json], with `name`
        removed: a name is the label a human put on a requirement rather than part of
        what it asks for. So two requirements which ask the same thing under different
        names have one of these between them, and two `canonical_json`s.

        This is what [requirement_hash][(m).Requirement.requirement_hash] is taken over,
        and therefore what a stored hash commits to. Keeping it beside the hash lets the
        two be checked against each other.

        Returns
        -------
        :
            The JSON, with no `name` in it
        """
        dumped = self.model_dump(mode="json")
        del dumped["name"]

        return json.dumps(dumped, sort_keys=True, separators=(",", ":"))

    def requirement_hash(self) -> str:
        """
        Get a hash which identifies this requirement

        A *hash* is a fingerprint: a short, fixed-length string computed from content,
        where the same content always gives the same string and a change anywhere gives
        a completely different one. This one is 64 characters whatever the size of the
        requirement.

        What it is for: a requirement is solved now and again later, and the useful
        question is "has this become satisfiable since?". That only means something if
        both solves were of the *same* requirement, and the fingerprint is how that is
        known -- if it matches, an improvement is new data arriving rather than someone
        having quietly edited what was asked for. It also makes a short, stable key for
        the requirement in a database, instead of storing the whole tree again just to
        identify it.

        Returns
        -------
        :
            SHA-256 of [identity_json][(m).Requirement.identity_json]
        """
        return hashlib.sha256(self.identity_json().encode()).hexdigest()


def effective_query(node: Leaf, where: QueryCanonical | None) -> QueryCanonical:
    """
    Get the query which identifies a leaf's datasets

    Parameters
    ----------
    node
        The leaf

    where
        Facets to add, from the requirement

    Returns
    -------
    :
        The combined query

    Raises
    ------
    ConflictingFacetsError
        `where` and the leaf set the same facet to different values

    ClashingFacetsError
        `where` and the leaf agree on a facet's value but keep it in different homes
    """
    if where is None:
        return node.query

    return add_facets(node.query, where, node.role, "where")


# TODO for future: R3 brings the solver, which needs these combined queries for
# real. They are
# worked out here and thrown away because this is a check rather than a
# calculation; if that double work ever matters, the seam is a variant which
# returns them.
def check_where_agrees_with_leaves(tree: Node, where: QueryCanonical | None) -> None:
    """
    Check that a requirement's `where` can be added to every leaf below it

    Returns nothing: this is here to raise. Combining the queries is what finds a
    disagreement, so [effective_query][(m).effective_query] does the work and the
    combined queries are thrown away.

    Called when a requirement is built so that the complaint arrives where the
    mistake was written, rather than later, when the facets are first used.

    Parameters
    ----------
    tree
        The tree whose leaves to check

    where
        Facets the requirement adds to every leaf, if any

    Raises
    ------
    ConflictingFacetsError
        `where` and a leaf set the same facet to different values

    ClashingFacetsError
        `where` and a leaf agree on a facet's value but keep it in different homes
    """
    for _, leaf in walk_leaves(tree):
        effective_query(leaf, where)


def apply_to_leaves(node: NodeT, update: LeafUpdate) -> NodeT:
    """
    Apply an update to every leaf below a node

    Parameters
    ----------
    node
        Node to update

    update
        What to do to each leaf

    Returns
    -------
    :
        Updated node, of the same kind as `node`

    Raises
    ------
    TypeError
        `node` is not a node
    """
    if isinstance(node, Leaf):
        return cast(NodeT, update(node))

    if isinstance(node, (AllOf, AnyOf)):
        children = tuple(apply_to_leaves(child, update) for child in node.children)

        # Checked again here because `model_copy` runs no validators, and an update
        # can make two alternatives the same: `.where()` adding to one leaf the facet
        # which was all that told it from another.
        if isinstance(node, AnyOf):
            check_alternatives_differ(children)

        return cast(NodeT, node.model_copy(update={"children": children}))

    if isinstance(node, (OptionalNode, Scope)):
        child = apply_to_leaves(node.child, update)

        return cast(NodeT, node.model_copy(update={"child": child}))

    raise NotANodeError(node)


def walk_leaves(node: Node, role_prefix: str = "") -> Iterator[tuple[str, Leaf]]:
    """
    Iterate over every leaf in a tree

    Parameters
    ----------
    node
        Node to walk

    role_prefix
        Role path prefix the node sits under, e.g. `"abrupt4x."` giving
        `abrupt4x.field`, for a `node` that has `role="field"`,
        joined with [ROLE_SEPARATOR][esmporium.requirements.roles.ROLE_SEPARATOR]

        Each [Scope][(m).Scope] passed on the way down adds its name.

    Yields
    ------
    :
        The role path prefix each leaf sits under, and the leaf

    Raises
    ------
    TypeError
        `node` is not a node
    """
    if isinstance(node, Leaf):
        yield role_prefix, node
    elif isinstance(node, (AllOf, AnyOf)):
        # Every alternative, not only the one a solve ends up using: which that is
        # depends on the data, so everything which plans or checks has to see them all.
        for child in node.children:
            yield from walk_leaves(child, role_prefix)
    elif isinstance(node, OptionalNode):
        yield from walk_leaves(node.child, role_prefix)
    elif isinstance(node, Scope):
        yield from walk_leaves(node.child, f"{role_prefix}{node.name}{ROLE_SEPARATOR}")
    else:
        raise NotANodeError(node)


def walk_constraints(node: Node) -> Iterator[AnyConstraint]:
    """
    Iterate over every constraint attached in a tree

    Those on its leaves and those on its scopes, in tree order. Not the requirement's
    own, which are not part of the tree.

    Parameters
    ----------
    node
        Node to walk

    Yields
    ------
    :
        Each constraint, as often as it is attached

    Raises
    ------
    TypeError
        `node` is not a node
    """
    if isinstance(node, Leaf):
        yield from node.constraints
    elif isinstance(node, (AllOf, AnyOf)):
        for child in node.children:
            yield from walk_constraints(child)
    elif isinstance(node, OptionalNode):
        yield from walk_constraints(node.child)
    elif isinstance(node, Scope):
        yield from node.constraints
        yield from walk_constraints(node.child)
    else:
        raise NotANodeError(node)


def role_paths(node: Node) -> frozenset[str]:
    """
    Get the role paths a node may fill

    "May", because an `any_of` fills the roles of one alternative only and an
    `optional` part may be absent, so a solved group can fill fewer than these. It
    never fills a path which is not here.

    Parameters
    ----------
    node
        Node to inspect

    Returns
    -------
    :
        Role paths

        The paths a lineage adds come too, which is to say the one it files its last
        member under -- `control.field` for a leaf `field` with
        `Ancestors(role="control")` -- and the paths its aux fill, `field.sftlf` and
        `control.field.sftlf`.

    Raises
    ------
    DuplicateRoleError
        Two leaves which are both used fill the same role

    TypeError
        `node` is not a node
    """
    if isinstance(node, Leaf):
        filled = {node.role: True}
        if node.lineage is not None:
            filled[f"{node.lineage.role}{ROLE_SEPARATOR}{node.role}"] = False

        paths = set(filled)
        for each in node.aux:
            for path, is_the_leaf in filled.items():
                if is_the_leaf or each.for_lineage:
                    paths.add(f"{path}{ROLE_SEPARATOR}{each.role_name}")

        return frozenset(paths)

    if isinstance(node, AllOf):
        return distinct_role_paths(node.children)

    if isinstance(node, AnyOf):
        # Not checked for repeats between the children: only one alternative is ever
        # used, so two of them filling the same role never puts two datasets in it.
        return frozenset().union(*(role_paths(child) for child in node.children))

    if isinstance(node, OptionalNode):
        return role_paths(node.child)

    if isinstance(node, Scope):
        # Prefixed, which is the whole point: `tas` in two scopes is two paths, so
        # an `all_of` holding both finds no repeat.
        return frozenset(
            f"{node.name}{ROLE_SEPARATOR}{path}" for path in role_paths(node.child)
        )

    raise NotANodeError(node)


def distinct_role_paths(nodes: Iterable[Node]) -> frozenset[str]:
    """
    Get the role paths a set of sibling nodes fills, refusing any repeat

    Separate from [role_paths][(m).role_paths] so that [all_of][(m).all_of] can check
    its arguments *before* handing them to pydantic, which would otherwise wrap the
    error in a `ValidationError` and bury the message.

    Parameters
    ----------
    nodes
        Sibling nodes, all of which are used

    Returns
    -------
    :
        Role paths

    Raises
    ------
    DuplicateRoleError
        Two of the nodes fill the same role
    """
    seen: set[str] = set()
    duplicated: set[str] = set()
    for node in nodes:
        node_roles = role_paths(node)
        duplicated |= seen & node_roles
        seen |= node_roles

    if duplicated:
        raise DuplicateRoleError(duplicated)

    return frozenset(seen)


def check_roles_are_distinct(node: Node) -> None:
    """
    Check that no two leaves below a node fill the same role

    Returns nothing: this is here to raise, and exists so that a caller which wants
    the check can ask for the check. Working out the role paths is the same walk as
    checking them for repeats, so [role_paths][(m).role_paths] does both and its
    answer is discarded here -- but a call which reads as though it wanted that
    answer hides what it was really for.

    Parameters
    ----------
    node
        Node to check, together with everything below it

    Raises
    ------
    DuplicateRoleError
        Two leaves which are both used fill the same role

    TypeError
        `node` is not a node
    """
    role_paths(node)


def check_alternatives_differ(alternatives: Sequence[Node]) -> None:
    """
    Check that no two alternatives of an `any_of` are the same

    Parameters
    ----------
    alternatives
        The alternatives, in order

    Raises
    ------
    ValueError
        Two of them are the same, so the later one could never be used: whenever it
        would be satisfied, the earlier one already was
    """
    for later, alternative in enumerate(alternatives):
        if alternative in alternatives[:later]:
            earlier = alternatives.index(alternative)
            msg = (
                f"Alternatives {earlier + 1} and {later + 1} of an `any_of` are the "
                f"same, so alternative {later + 1} could never be used. Remove it, or "
                "say how it differs, e.g. with `.where()` on one of them."
            )
            raise ValueError(msg)


def check_root_is_not_optional(tree: Node) -> None:
    """
    Check that a requirement's whole tree is not optional

    An optional root would be satisfied by finding nothing at all, which is a group
    with no datasets in it rather than an answer.

    Parameters
    ----------
    tree
        The requirement's tree

    Raises
    ------
    ValueError
        `tree` is an `optional`, or a `scope` around one
    """
    # A scope renames what is inside it and changes nothing about whether it is
    # needed, so an optional inside one is still the whole tree.
    while isinstance(tree, Scope):
        tree = tree.child

    if not isinstance(tree, OptionalNode):
        return

    msg = (
        "The whole tree of a requirement cannot be optional: every group would be "
        "satisfied, with no datasets in it, whenever the optional part is missing. "
        "Make the part the analysis cannot do without required, and put `optional` "
        "around the rest."
    )
    raise ValueError(msg)


def check_lineage_role_differs(role: str, lineage: Relation) -> None:
    """
    Check that a leaf's role and its lineage's role are different names

    Parameters
    ----------
    role
        Role of the leaf

    lineage
        The leaf's lineage

    Raises
    ------
    ValueError
        The two roles are the same name
    """
    if lineage.role != role:
        return

    msg = (
        f"Leaf role {role!r} is also the role of this leaf's lineage, so the leaf "
        f"would fill both {role!r} and {role}{ROLE_SEPARATOR}{role}, which are "
        "different datasets. Rename one of them."
    )
    raise ValueError(msg)


def check_lineage_does_not_start_at_target(
    role: str, query: QueryCanonical, lineage: Relation
) -> None:
    """
    Check that a leaf's datasets are not already where its lineage says to stop

    Parameters
    ----------
    role
        Role of the leaf

    query
        The query the leaf will be solved with, i.e. including any facets the
        requirement adds. See [effective_query][(m).effective_query].

    lineage
        The leaf's lineage

    Raises
    ------
    LineageStartsAtTargetError
        `lineage` is an [Ancestors][esmporium.requirements.Ancestors] and every
        dataset the query can select matches its `until`

    SiblingOfItsOwnKindError
        `lineage` is a [Sibling][esmporium.requirements.Sibling] and every dataset the
        query can select matches its `query`
    """
    target = set_facets(
        lineage.until if isinstance(lineage, Ancestors) else lineage.query
    )
    asked = set_facets(query)
    if any(
        facet not in asked or not set(asked[facet]) <= set(values)
        for facet, values in target.items()
    ):
        return

    if isinstance(lineage, Sibling):
        raise SiblingOfItsOwnKindError(role, lineage.role, target)

    raise LineageStartsAtTargetError(role, lineage.role, target)


def check_lineages_do_not_start_at_their_target(
    tree: Node, where: QueryCanonical | None
) -> None:
    """
    Check every lineage in a tree against the leaf it hangs off

    Called when a requirement is built, and *not* only when a leaf is, because a
    requirement's `where` is part of what each leaf selects: a leaf which names no
    experiment under a requirement whose `where` names the control is the same mistake,
    written one level up. See [effective_query][(m).effective_query].

    Parameters
    ----------
    tree
        The tree whose leaves to check

    where
        Facets the requirement adds to every leaf, if any

    Raises
    ------
    LineageStartsAtTargetError
        A leaf selects only datasets which match where its lineage says to stop
    """
    for _, leaf in walk_leaves(tree):
        if leaf.lineage is not None:
            check_lineage_does_not_start_at_target(
                leaf.role, effective_query(leaf, where), leaf.lineage
            )


def check_constraints_accept_a_leaf(
    role: str, query: QueryCanonical, constraints: Iterable[AnyConstraint]
) -> None:
    """
    Let each of a leaf's checks refuse it, before any data is involved

    A check which can refuse one says so by implementing
    [ChecksItsLeaf][esmporium.requirements.ChecksItsLeaf]; one which does not is
    simply not asked.

    Returns nothing: this is here to raise, with whatever the check chose to raise.

    Parameters
    ----------
    role
        Role of the leaf, which the check names in its error

    query
        The query the leaf will be solved with. Which query that is depends on where
        this is called from: a leaf's own, or its effective one once a requirement's
        `where` is folded in -- see
        [check_constraints_accept_their_leaves][(m).check_constraints_accept_their_leaves].

    constraints
        The checks attached to the leaf

    Raises
    ------
    Exception
        A check refused the leaf. The type is the check's own, named for the mistake.
    """
    for constraint in constraints:
        if isinstance(constraint, ChecksItsLeaf):
            constraint.check_leaf(role, query)


def check_constraints_accept_a_lineage(
    role: str, lineage: Relation | None, constraints: Iterable[AnyConstraint]
) -> None:
    """
    Let each of a leaf's checks refuse its lineage, before any data is involved

    A check which can refuse one says so by implementing
    [ChecksItsLineage][esmporium.requirements.ChecksItsLineage]; one which does not is
    simply not asked.

    Returns nothing: this is here to raise, with whatever the check chose to raise.

    Parameters
    ----------
    role
        Role of the leaf, which the check names in its error

    lineage
        The leaf's lineage. `None` only when the requirement is built, which is when a
        leaf having none is final -- see
        [check_constraints_accept_their_leaves][(m).check_constraints_accept_their_leaves].

    constraints
        The checks attached to the leaf

    Raises
    ------
    Exception
        A check refused the lineage. The type is the check's own, named for the
        mistake.
    """
    for constraint in constraints:
        if isinstance(constraint, ChecksItsLineage):
            constraint.check_lineage(role, lineage)


def check_constraints_accept_their_leaves(
    tree: Node, where: QueryCanonical | None
) -> None:
    """
    Check every leaf of a tree against the checks attached to it

    [check_constraints_accept_a_leaf][(m).check_constraints_accept_a_leaf] is the one
    which does the asking; this is it applied to a whole tree, with each leaf's
    *effective* query.

    Returns nothing: this is here to raise, with whatever a check chose to raise.

    Called when a requirement is built, and *not* only when a leaf is, because a
    requirement's `where` is part of what each leaf selects -- the same reason
    [check_lineages_do_not_start_at_their_target][(m).check_lineages_do_not_start_at_their_target]
    is. See [effective_query][(m).effective_query].

    A leaf checks its own constraints against its own query as it is built, so the
    common mistake is refused unwrapped at the point it is written; this is the half
    which needs the requirement in hand.

    Parameters
    ----------
    tree
        The tree whose leaves to check

    where
        Facets the requirement adds to every leaf, if any

    Raises
    ------
    Exception
        A check refused its leaf. The type is the check's own, named for the mistake.
    """
    # Only the checks on the leaves themselves. A check attached higher up judges
    # several leaves at once, so "the leaf it is attached to" is not a thing it has,
    # and asking it about each leaf below would refuse requirements where one leaf is
    # fine and another is the subject.
    for role_prefix, each_leaf in walk_leaves(tree):
        check_constraints_accept_a_leaf(
            f"{role_prefix}{each_leaf.role}",
            effective_query(each_leaf, where),
            each_leaf.constraints,
        )
        # With the lineage as it is now, `None` included: the tree is finished, so a
        # leaf which has none is one which will never have one.
        check_constraints_accept_a_lineage(
            f"{role_prefix}{each_leaf.role}", each_leaf.lineage, each_leaf.constraints
        )


def check_constraints_accept_their_roles(
    constraints: Iterable[AnyConstraint], roles: frozenset[str]
) -> None:
    """
    Let each check attached to a scope or a requirement refuse the roles it would see

    A check which names roles says so by implementing
    [ChecksItsRoles][esmporium.requirements.ChecksItsRoles]; one which does not is
    simply not asked.

    Returns nothing: this is here to raise, with whatever the check chose to raise.

    Parameters
    ----------
    constraints
        The checks attached to the scope or requirement

    roles
        The role paths it may fill, relative to it, as
        [role_paths][(m).role_paths] gives them

    Raises
    ------
    Exception
        A check refused the roles, e.g. because it names one which is not there. The
        type is the check's own, named for the mistake.
    """
    for constraint in constraints:
        if isinstance(constraint, ChecksItsRoles):
            constraint.check_roles(roles)


def _ranked_facets(rankers: Iterable[Ranker]) -> tuple[str, ...]:
    """Get the modelled facets some rankers rank on, i.e. each checked `FacetRank`'s"""
    return tuple(
        ranker.facet
        for ranker in rankers
        if isinstance(ranker, FacetRank) and not ranker.other_terms
    )


def check_grouping_facets_are_modelled(
    group_by: Iterable[str], rank: Iterable[str]
) -> None:
    """
    Check that every facet a requirement groups or ranks on is one we model

    Returns nothing: this is here to raise, and exists so that a caller which wants
    the check can ask for the check, the way
    [check_roles_are_distinct][(m).check_roles_are_distinct] does.

    Only the modelled ones are checked. `group_by_other_terms` and a
    `FacetRank(..., other_terms=True)` are the escape hatch and are never checked,
    which is the whole reason they are separate.

    Parameters
    ----------
    group_by
        Facets to group on, as
        [Requirement.group_by][(m).Requirement.group_by] holds them

    rank
        Facets to break ties on, i.e. each `FacetRank`'s in
        [Requirement.rank][(m).Requirement.rank] which is not `other_terms`

    Raises
    ------
    UnmodelledFacetError
        A name is not one
        [modelled_facet_names][esmporium.query.modelled_facet_names] knows

        Raised for `group_by` first if both are wrong, so that one fix at a time is
        what the message asks for.
    """
    modelled = modelled_facet_names()
    for field_name, facets in (("group_by", group_by), ("rank", rank)):
        unmodelled = [facet for facet in facets if facet not in modelled]
        if unmodelled:
            raise UnmodelledFacetError(unmodelled, field_name)


def leaf(query: QueryProtocol, role: str) -> Leaf:
    """
    Require one dataset, in a role

    Parameters
    ----------
    query
        Query identifying the dataset, in any query style.
        Stored canonical, see [Leaf.query][(m).Leaf.query].

    role
        Role the dataset fills, see [Leaf.role][(m).Leaf.role]

    Returns
    -------
    :
        Leaf

    Raises
    ------
    EmptyLeafQueryError
        `query` sets no facets
    """
    # Translated here rather than left to the field's own validator, so that what is
    # handed over is what the field says it holds. The validator does it again on the
    # way in, which costs nothing: canonicalising is idempotent.
    canonical = to_stored_query(query)

    # As with `all_of`, checked here so the error arrives as itself rather than wrapped
    # in a `ValidationError` by the model validator which backs it up.
    if not set_facets(canonical):
        raise EmptyLeafQueryError(role)

    return Leaf(query=canonical, role=role)


def all_of(*nodes: Node) -> AllOf:
    """
    Require all of the given nodes

    Parameters
    ----------
    *nodes
        Nodes

    Returns
    -------
    :
        Node

    Raises
    ------
    NotANodeError
        Something which is not a node was given

    DuplicateRoleError
        Two of the nodes fill the same role
    """
    for node in nodes:
        if not isinstance(node, NODE_TYPES):
            raise NotANodeError(node)

    # As with `Leaf`, checked here so the error arrives as itself rather than wrapped
    # in a `ValidationError` by the model validator which backs it up.
    distinct_role_paths(nodes)

    return AllOf(children=nodes)


def any_of(*nodes: Node) -> AnyOf:
    """
    Require one of the given nodes: the first, or failing that the next, and so on

    Parameters
    ----------
    *nodes
        The alternatives, most preferred first. At least two.

    Returns
    -------
    :
        Node

    Raises
    ------
    NotANodeError
        Something which is not a node was given

    ValueError
        Two of the alternatives are the same
    """
    for node in nodes:
        if not isinstance(node, NODE_TYPES):
            raise NotANodeError(node)

    # No check for repeated roles: they may repeat between alternatives, and each
    # alternative refused its own repeats when it was built.
    # As with `all_of`, checked here so the error arrives as itself rather than wrapped
    # in a `ValidationError` by the model validator which backs it up.
    check_alternatives_differ(nodes)

    return AnyOf(children=nodes)


def optional(node: Node) -> OptionalNode:
    """
    Use a node if it is satisfied, and leave it out otherwise

    Parameters
    ----------
    node
        The node

    Returns
    -------
    :
        Node

    Raises
    ------
    NotANodeError
        `node` is not a node
    """
    if not isinstance(node, NODE_TYPES):
        raise NotANodeError(node)

    return OptionalNode(child=node)


def scope(name: str, node: Node, *, constraints: Iterable[AnyConstraint] = ()) -> Scope:
    """
    Name a part of the tree, putting the name in front of every role below it

    Parameters
    ----------
    name
        Name of the part, e.g. `"abrupt4x"`, giving `abrupt4x.tas`.
        See [Scope.name][(m).Scope.name].

    node
        What is inside the scope

    constraints
        Judgements the datasets inside the scope have to pass together, which see
        roles named relative to the scope.
        See [Scope.constraints][(m).Scope.constraints].

    Returns
    -------
    :
        Node

    Raises
    ------
    NotANodeError
        `node` is not a node

    ValueError
        `name` is not a name a role could have

    NotAConstraintError
        One of `constraints` cannot act as one

    Exception
        One of `constraints` refuses the roles inside the scope, e.g. because it
        names one which is not there. The type is that constraint's own -- see
        [ChecksItsRoles][esmporium.requirements.ChecksItsRoles].

    Examples
    --------
    The same leaves twice, once per experiment, which without the scopes would fill
    `tas` twice:

    >>> from esmporium.query import Query
    >>> def gregory(experiment: str) -> Node:
    ...     return all_of(
    ...         leaf(Query(variable="tas"), "tas"),
    ...         leaf(Query(variable="rlut"), "rlut"),
    ...     ).where(Query(experiment=experiment))
    >>> tree = all_of(
    ...     scope("abrupt4x", gregory("abrupt-4xCO2")),
    ...     optional(scope("abrupt2x", gregory("abrupt-2xCO2"))),
    ... )
    >>> sorted(role_paths(tree))
    ['abrupt2x.rlut', 'abrupt2x.tas', 'abrupt4x.rlut', 'abrupt4x.tas']
    """
    if not isinstance(node, NODE_TYPES):
        raise NotANodeError(node)

    # As with `all_of`, checked here so the errors arrive as themselves rather than
    # wrapped in a `ValidationError` by the validators which back them up.
    check_role(name)
    checked = tuple(check_constraint(each) for each in constraints)
    check_constraints_accept_their_roles(checked, role_paths(node))

    return Scope(name=name, child=node, constraints=checked)


def requirement(  # noqa: PLR0913 - one argument per field of the requirement
    name: str,
    tree: Node,
    group_by: tuple[str, ...],
    *,
    where: QueryProtocol | None = None,
    group_by_other_terms: tuple[str, ...] = (),
    rank: Iterable[Ranker] = (),
    version_rank: Iterable[Ranker] = DEFAULT_VERSION_RANK,
    allow_retracted: bool = False,
    version_pins: Iterable[VersionPin] = (),
    cardinality: Cardinality = Cardinality.ONE,
    constraints: Iterable[AnyConstraint] = (),
) -> Requirement:
    """
    Create a [Requirement][(m).Requirement]

    `where`, `rank` and `cardinality` are keyword-only: each is a refinement of what
    the first three already say, and read at a call site as a bare value none of them
    would say which it was.

    Parameters
    ----------
    name
        Name of the analysis, see [Requirement.name][(m).Requirement.name]

    tree
        The datasets needed

    group_by
        Facets which define a group.
        See [Requirement.group_by][(m).Requirement.group_by]; it has no default
        deliberately.

    where
        Facets added to every leaf's query, in any query style. Stored canonical, see
        [Requirement.where][(m).Requirement.where]. `None`, the default, adds nothing.

    group_by_other_terms
        Further grouping facets, named exactly as a search document names them.
        See
        [Requirement.group_by_other_terms][(m).Requirement.group_by_other_terms];
        unchecked, so spell them as the documents do.


    allow_retracted
        Whether retracted versions count.
        See [Requirement.allow_retracted][(m).Requirement.allow_retracted].

    version_pins
        Datasets whose version is fixed.
        See [Requirement.version_pins][(m).Requirement.version_pins].

    rank
        How to choose between datasets which could fill a role.
        See [Requirement.rank][(m).Requirement.rank].

    version_rank
        How to choose between the versions of one dataset.
        See [Requirement.version_rank][(m).Requirement.version_rank].

    cardinality
        How many datasets fill each leaf's role, per group.
        See [Requirement.cardinality][(m).Requirement.cardinality].

    constraints
        Judgements the whole group has to pass.
        See [Requirement.constraints][(m).Requirement.constraints]. A judgement about
        one dataset belongs on its leaf instead, so that a failure is local; put one
        here when it compares roles.

    Returns
    -------
    :
        Requirement

    Raises
    ------
    NotANodeError
        `tree` is not a node

    NotAConstraintError
        One of `constraints` cannot act as one

    DuplicateRoleError
        Two leaves which are both used fill the same role

    ConflictingFacetsError
        `where` and a leaf set the same facet to different values

    ClashingFacetsError
        `where` and a leaf agree on a facet's value but keep it in different homes

    Examples
    --------
    Two arguments decide the *shape* of the answer: `group_by`, which splits the
    datasets into groups, and `cardinality`, which says how many datasets one role
    holds inside a group. Here is the difference, over one model which published
    `tas` three times, once per variant:

    >>> from esmporium.query import Query
    >>> from esmporium.requirements import (
    ...     Cardinality,
    ...     CatalogueEntry,
    ...     InMemoryCatalogue,
    ...     solve,
    ... )
    >>> def published(entry_id: int, variant_label: str) -> CatalogueEntry:
    ...     return CatalogueEntry(
    ...         id=entry_id,
    ...         version="20190429",
    ...         is_latest=True,
    ...         retracted=False,
    ...         id_project_specific=f"CMIP6.CanESM5.historical.tas.{variant_label}",
    ...         project="CMIP6",
    ...         model="CanESM5",
    ...         institution="CCCma",
    ...         experiment="historical",
    ...         variant_label=variant_label,
    ...         variable="tas",
    ...         reporting_interval="mon",
    ...         grid_label="gn",
    ...         processing_id="Amon",
    ...     )
    >>> catalogue = InMemoryCatalogue(
    ...     entries=tuple(
    ...         published(index, label)
    ...         for index, label in enumerate(("r1i1p1f1", "r2i1p1f1", "r3i1p1f1"))
    ...     )
    ... )

    Grouping on the variant, with the default `Cardinality.ONE`, is three groups of
    one dataset each. This is the right answer when the analysis is per-variant and
    simply repeats itself:

    >>> per_variant = requirement(
    ...     name="variant-spread",
    ...     tree=leaf(Query(variable="tas"), "tas"),
    ...     group_by=("model", "variant_label"),
    ... )
    >>> solved = solve(per_variant, catalogue)
    >>> len(solved.satisfied)
    3
    >>> [len(group.roles["tas"]) for group in solved.satisfied.values()]
    [1, 1, 1]

    Dropping `variant_label` from `group_by` asks for one group instead, but leaves
    `cardinality` at `Cardinality.ONE`, so the single `tas` slot now has three
    candidates and
    nothing to choose between them. The group is `ambiguous` rather than satisfied:

    >>> still_one = requirement(
    ...     name="variant-spread",
    ...     tree=leaf(Query(variable="tas"), "tas"),
    ...     group_by=("model",),
    ... )
    >>> solved = solve(still_one, catalogue)
    >>> len(solved.satisfied), len(solved.ambiguous)
    (0, 1)

    `Cardinality.ALL` is what that group was missing: one group, with every variant
    in it. An analysis which takes the variance across a model's ensemble needs its
    datasets this way round, because the answer is one number computed from all of
    them, not three numbers computed one at a time:

    >>> together = requirement(
    ...     name="variant-spread",
    ...     tree=leaf(Query(variable="tas"), "tas"),
    ...     group_by=("model",),
    ...     cardinality=Cardinality.ALL,
    ... )
    >>> solved = solve(together, catalogue)
    >>> len(solved.satisfied)
    1
    >>> [len(group.roles["tas"]) for group in solved.satisfied.values()]
    [3]

    `roles` holds a tuple whichever cardinality was used, so reading the result does
    not change shape. [Solution.one][esmporium.requirements.Solution.one] is
    the way to ask for the single dataset in a role, and refuses when there are three.
    """
    canonical_where = QueryCanonical() if where is None else to_stored_query(where)

    # As with `all_of`, checked here so the errors arrive as themselves rather than
    # wrapped in a `ValidationError` by the model validator which backs them up.
    # Same order as that validator, so the two agree on which complaint comes first.
    check_root_is_not_optional(tree)
    check_roles_are_distinct(tree)
    checked = tuple(check_constraint(each) for each in constraints)
    check_constraints_accept_their_roles(checked, role_paths(tree))
    check_where_agrees_with_leaves(tree, canonical_where)
    check_lineages_do_not_start_at_their_target(tree, canonical_where)
    check_constraints_accept_their_leaves(tree, canonical_where)
    check_grouping_facets_are_modelled(group_by, _ranked_facets(rank))

    return Requirement(
        name=name,
        tree=tree,
        where=canonical_where,
        group_by=group_by,
        group_by_other_terms=group_by_other_terms,
        allow_retracted=allow_retracted,
        version_pins=tuple(version_pins),
        rank=tuple(rank),
        version_rank=tuple(version_rank),
        cardinality=cardinality,
        constraints=checked,
    )


for _model in (Leaf, AllOf, AnyOf, OptionalNode, Scope, Requirement):
    _model.model_rebuild()
