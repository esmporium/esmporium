"""
Relations: how the datasets around a chosen dataset are found

A leaf's query says which datasets could fill its role, and
[Requirement.group_by][esmporium.requirements.Requirement.group_by] splits those into
groups. Everything else an analysis needs hangs off one of the datasets so chosen: the
control it branched from, the sibling experiment it is compared against, the cell areas
it is weighted by. A *relation* is how one of those is found.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from esmporium.datasets import BranchPoint
from esmporium.query import CANONICAL_FACETS, QueryCanonical
from esmporium.requirements.catalogue import (
    CatalogueEntry,
    accept_any_query_style,
    set_facets,
)
from esmporium.requirements.roles import check_role

RELATION_MODEL_CONFIG = ConfigDict(frozen=True, extra="forbid")
"""
Model config shared by the relations

*Frozen*, for the reason
[NODE_MODEL_CONFIG][esmporium.requirements.tree.NODE_MODEL_CONFIG] is: a relation is
part of a requirement, a requirement is fingerprinted by
[requirement_hash][esmporium.requirements.Requirement.requirement_hash], and anything
which could be edited afterwards would leave that fingerprint describing something
which no longer exists.
"""

LINEAGE_END = "end"
"""
Name a lineage accepts for its last member, whatever that member's role is called
"""


class EmptyUntilError(ValueError):
    """
    Raised when a lineage is told to walk back to a query which sets no facets
    """

    def __init__(self, role: str) -> None:
        """
        Initialise the error

        Parameters
        ----------
        role
            Role the lineage files its last member under
        """
        self.role = role
        super().__init__(
            f"The `until` of the lineage filed under {role!r} sets no facets, "
            "so it matches the first parent found and the walk stops after one hop. "
            "Name the experiment to stop at, e.g. "
            '`until=Query(experiment=("piControl", "esm-piControl"))`.'
        )


class Ancestors(BaseModel):
    """
    Follow parent links back until a dataset matching `until` is reached

    Parent links are read off the published data rather than guessed at, so this is
    only as good as what the archive recorded. A dataset for which nothing has read a
    parent yet is reported as such rather than as a dataset with no parent --
    see [ParentStatus][esmporium.requirements.ParentStatus].
    """

    model_config = RELATION_MODEL_CONFIG

    kind: Literal["ancestors"] = "ancestors"
    """
    Which relation this is
    """

    until: QueryCanonical
    """
    Where to stop, e.g. `Query(experiment=("piControl", "esm-piControl"))`

    Written and stored as [Leaf.query][esmporium.requirements.Leaf.query] is: any query
    style is accepted and translated on the way in.

    Every facet it sets has to match, so in practice it names the experiment and
    nothing else -- that is what "walk back to the control" means. Naming more is
    allowed and sometimes right (a particular variant of `historical`, say), but note
    that a query style written in a project's own names sets `project` for you, which
    then has to match as well.
    """

    role: str
    """
    Role the dataset which matched `until` is filed under

    Yours to choose, subject to the same rules as a leaf's role (see
    [check_role][esmporium.requirements.roles.check_role]), and it may not be the role
    of the leaf it is attached to.
    """

    max_hops: int = Field(default=16, ge=1)
    """
    How many parent links to follow before giving up

    A guard, not the stopping rule -- `until` is. It is insurance against a chain which
    never ends, and the default is set well above any real lineage, so reaching it
    means something is wrong rather than that a chain was simply long.
    """

    _accept_any_style = field_validator("until", mode="before")(accept_any_query_style)

    @field_validator("role")
    @classmethod
    def _valid_role(cls, value: str) -> str:
        return check_role(value)

    @model_validator(mode="after")
    def _until_sets_a_facet(self) -> Ancestors:
        # After the field validators, so `until` is already canonical and `role` is
        # available to name in the error.
        if not set_facets(self.until):
            raise EmptyUntilError(self.role)

        return self


class EmptySiblingQueryError(ValueError):
    """
    Raised when a sibling is described by a query which sets no facets
    """

    def __init__(self, role: str) -> None:
        """
        Initialise the error

        Parameters
        ----------
        role
            Role the sibling is filed under
        """
        self.role = role
        super().__init__(
            f"The `query` of the sibling filed under {role!r} sets no facets, so the "
            "sibling would be asked for exactly as the dataset it hangs off is, and "
            "the only dataset which matches that is the dataset itself. Name what "
            'differs, e.g. `query=Query(experiment="piClim-control")`.'
        )


class Sibling(BaseModel):
    """
    Find a related dataset by matching facets, rather than by following parent links

    For a reference run which is not an ancestor. piClim-4xCO2 and piClim-control are
    both children of piControl, so walking back from piClim-4xCO2 reaches piControl and
    never piClim-control; an ERF calculation needs piClim-control all the same.

    Nothing published says which dataset is a run's sibling, so the match is a rule of
    ours rather than something read off the data, and it is chosen per project: see
    [esmporium.requirements.sibling_matching][]. Each dataset the leaf chooses gets one
    sibling, filed under [role][(c).role].

    No time is checked here. Whether the sibling has to span the same period is the
    analysis's call, made with a constraint such as
    [SameTimeRange][esmporium.requirements.SameTimeRange]. There is no branch point
    between siblings, so a check which maps a run onto its ancestor through one
    refuses a sibling.
    """

    model_config = RELATION_MODEL_CONFIG

    kind: Literal["sibling"] = "sibling"
    """
    Which relation this is
    """

    query: QueryCanonical
    """
    The facets in which the sibling differs, e.g. `Query(experiment="piClim-control")`

    Written and stored as [Leaf.query][esmporium.requirements.Leaf.query] is: any query
    style is accepted and translated on the way in.

    Each facet it sets replaces the same facet of the leaf's query, and every other
    facet of the leaf's query is kept, so the sibling is the same variable, reported
    the same way, from the other experiment. See
    [sibling_query][esmporium.requirements.sibling_query].
    """

    role: str
    """
    Role the sibling is filed under

    Yours to choose, subject to the same rules as a leaf's role (see
    [check_role][esmporium.requirements.roles.check_role]), and it may not be the role
    of the leaf it is attached to.
    """

    _accept_any_style = field_validator("query", mode="before")(accept_any_query_style)

    @field_validator("role")
    @classmethod
    def _valid_role(cls, value: str) -> str:
        return check_role(value)

    @model_validator(mode="after")
    def _query_sets_a_facet(self) -> Sibling:
        # After the field validators, so `query` is already canonical and `role` is
        # available to name in the error.
        if not set_facets(self.query):
            raise EmptySiblingQueryError(self.role)

        return self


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
        `other_terms`, in that order
    """
    declared = {
        name: values
        for name in sorted(CANONICAL_FACETS)
        if (values := getattr(query, name))
    }

    return declared, dict(query.query_specific_facets), dict(query.other_terms)


def sibling_query(query: QueryCanonical, sibling: Sibling) -> QueryCanonical:
    """
    Get the query a sibling is looked for with

    Parameters
    ----------
    query
        The query of the leaf the sibling hangs off, as it will be solved, i.e. its
        effective query (see [effective_query][esmporium.requirements.effective_query])

    sibling
        The sibling

    Returns
    -------
    :
        `query`, with every facet [Sibling.query][(m).Sibling.query] sets replaced by
        the sibling's values, in the sibling's home

        A facet is replaced whichever home either side keeps it in, so a leaf which
        put `experiment` in `other_terms` is not asked for both experiments at once.

    Examples
    --------
    >>> from esmporium.query import Query, QueryCanonical
    >>> from esmporium.requirements import set_facets
    >>> leaf_query = QueryCanonical(
    ...     variable=("rlut",),
    ...     experiment=("piClim-4xCO2", "piClim-aer"),
    ...     reporting_interval=("mon",),
    ... )
    >>> control = Sibling(query=Query(experiment="piClim-control"), role="control")
    >>> set_facets(sibling_query(leaf_query, control))
    {'experiment': ('piClim-control',), 'reporting_interval': ('mon',), \
'variable': ('rlut',)}
    """
    replaced = set_facets(sibling.query).keys()
    kept = tuple(
        {name: values for name, values in home.items() if name not in replaced}
        for home in _homes(query)
    )
    declared, query_specific, other = (
        {**mine, **theirs}
        for mine, theirs in zip(kept, _homes(sibling.query), strict=True)
    )

    # `model_validate` for the reason `esmporium.requirements.tree.add_facets` gives.
    return QueryCanonical.model_validate(
        {
            **declared,
            "query_specific_facets": query_specific,
            "other_terms": other,
        }
    )


Relation = Annotated[Union[Ancestors, Sibling], Field(discriminator="kind")]
"""
How a leaf's related datasets -- its control, its sibling -- are found
"""


@dataclass(frozen=True)
class Lineage:
    """
    The datasets a leaf's lineage resolved to, and what they are called
    """

    members: tuple[CatalogueEntry, ...]
    """
    The chain, as `(anchor, *parents_in_between, end)`

    The *anchor* is the dataset which filled the leaf's role, and `end` is the one the
    relation was looking for. At least two long: a relation which resolved to nothing
    is not a lineage, it is an unsatisfied leaf. A sibling's lineage is always exactly
    two long, `(anchor, sibling)`.
    """

    end_role: str
    """
    Role the last member is filed under, i.e. the relation's own `role`
    """

    kind: Literal["ancestors", "sibling"] = "ancestors"
    """
    The kind of relation which was resolved, i.e. its `kind`

    Says whether each member is the parent of the one before it (`"ancestors"`), so
    that there is a branch point between them, or a dataset found by matching facets
    (`"sibling"`), with no branch point between it and the anchor.
    """

    branch_points: tuple[tuple[BranchPoint, ...], ...] | None = None
    """
    Where each member branched from the next, one tuple per hop, closest first

    `branch_points[i]` is where `members[i]` branched from `members[i + 1]`, once per
    pair of axes it was placed on (see
    [ParentLookup.branch_points][esmporium.requirements.ParentLookup.branch_points]).
    A branch point belongs to the link between two versions rather than to either, so
    it is carried here, on the chain, rather than on an entry.

    `None` when the lineage was resolved without loading them, i.e. no check on time
    asked for them.
    """

    def __post_init__(self) -> None:
        """
        Check there is one set of branch points per hop, when there are any

        Raises
        ------
        ValueError
            `branch_points` is given and is not one shorter than `members`
        """
        if self.branch_points is not None and len(self.branch_points) != (
            len(self.members) - 1
        ):
            msg = (
                f"A lineage of {len(self.members)} members has "
                f"{len(self.members) - 1} hops, so it needs that many sets of branch "
                f"points, and was given {len(self.branch_points)}."
            )
            raise ValueError(msg)

    def branch_points_of(self, index: int) -> tuple[BranchPoint, ...]:
        """
        Get where one member branched from the next one up

        Parameters
        ----------
        index
            Position of the child in [members][(c).members]

        Returns
        -------
        :
            Every branch point recorded for that hop, which may be none

        Raises
        ------
        ValueError
            The branch points were not loaded with this lineage
        """
        if self.branch_points is None:
            msg = (
                "This lineage was resolved without its branch points. A solve loads "
                "them whenever a constraint reads time (see "
                "`esmporium.requirements.reads_time_info`); a lineage built by hand "
                "has to be given them."
            )
            raise ValueError(msg)

        return self.branch_points[index]

    def index_of(self, role: str) -> int:
        """
        Get the position in this lineage a name refers to

        Parameters
        ----------
        role
            `"self"` for the anchor, `"chain.<i>"` for a parent in between (`chain.0`
            is the anchor's own parent), or [end_role][(m).Lineage.end_role] -- or
            [LINEAGE_END][(m).LINEAGE_END] -- for the last member

        Returns
        -------
        :
            Position in [members][(m).Lineage.members]

        Raises
        ------
        ValueError
            `role` is not a member of this lineage, which includes a `chain.<i>`
            beyond the end of a chain shorter than the check expected

        Examples
        --------
        >>> lineage = Lineage(members=(1, 2, 3, 4), end_role="control")
        >>> [
        ...     lineage.index_of(name)
        ...     for name in ("self", "chain.0", "chain.1", "control", "end")
        ... ]
        [0, 1, 2, 3, 3]

        A chain with nothing in between has no `chain.<i>` at all, and says so rather
        than answering with one of its two ends:

        >>> short = Lineage(members=(1, 2), end_role="control")
        >>> short.index_of("self"), short.index_of("control")
        (0, 1)
        >>> try:
        ...     short.index_of("chain.0")
        ... except ValueError as exc:
        ...     print(str(exc).split(". ")[0])
        'chain.0' is not in this lineage: use 'self', 'control' or 'end'
        """
        if role == "self":
            return 0

        if role in (self.end_role, LINEAGE_END):
            return len(self.members) - 1

        head, _, index = role.partition(".")
        if head == "chain" and index.isdigit():
            # `+ 1` because `chain.0` is the anchor's own parent, and the anchor is
            # member 0. The upper bound excludes the last member, which is `end_role`'s
            # and is not reachable under a `chain` name -- two names for one dataset
            # would make a check's subject depend on how long the chain turned out to
            # be.
            position = int(index) + 1
            if position < len(self.members) - 1:
                return position

        raise ValueError(self._not_a_member(role))

    def _not_a_member(self, role: str) -> str:
        """
        Explain that a name is not one of this lineage's members

        Parameters
        ----------
        role
            The name which was asked for

        Returns
        -------
        :
            The message
        """
        names = f"use 'self', {self.end_role!r} or {LINEAGE_END!r}"
        in_between = len(self.members) - 2
        if in_between < 1:
            return (
                f"{role!r} is not in this lineage: {names}. This lineage has no "
                "parents in between, so there is no 'chain.<i>' to ask for."
            )

        return (
            f"{role!r} is not in this lineage: {names}, or 'chain.<i>' with "
            f"i < {in_between}."
        )


class Aux(BaseModel):
    """
    A leaf's dataset needs an aux dataset: its cell areas, or its land or sea fraction

    For example `Aux(variable="sftlf", required=True)` on a land leaf, `nbp`: the flux
    is per square metre of land, so a total needs the land fraction. The variable is
    named explicitly; nothing infers it from `cell_methods`.

    Which aux dataset is used is not said here: it is the link
    [find_aux_by_id][esmporium.db.find_aux_by_id] recorded, decided by a linker. A
    solve only reads it, and says `NEEDS_FIND_AUX` where nobody has looked yet.

    An aux role sits below the role it belongs to: `nbp.sftlf`, and with a lineage
    `control.nbp.sftlf`. One aux version may fill several of these.
    """

    model_config = RELATION_MODEL_CONFIG

    variable: str
    """The aux variable, e.g. `areacella`, `sftlf`, `sftof`"""

    required: bool
    """
    Whether a leaf with no linked aux is unsatisfied (`True`), or satisfied and listed
    in [SolveResult.missing_aux][esmporium.requirements.SolveResult.missing_aux]
    (`False`, e.g. a global mean which falls back to cos(latitude) weights)

    No default: which one an analysis needs is a decision about the analysis.
    """

    role: str | None = None
    """What it is filed under, below the leaf's role; the variable by default"""

    for_lineage: bool = True
    """Whether each member of the leaf's lineage needs its own (the default) too"""

    @field_validator("role")
    @classmethod
    def _valid_role(cls, value: str | None) -> str | None:
        return None if value is None else check_role(value)

    @property
    def role_name(self) -> str:
        """The role it is filed under: `role`, or the variable"""
        return self.variable if self.role is None else self.role


class DuplicateAuxRoleError(ValueError):
    """
    Raised when two aux of one leaf would be filed under the same role
    """

    def __init__(self, role: str, repeated: tuple[str, ...]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        role
            Role of the leaf

        repeated
            The aux roles named more than once
        """
        self.role = role
        self.repeated = repeated
        super().__init__(
            f"Leaf {role!r} has more than one aux filed under "
            + ", ".join(repr(each) for each in repeated)
            + ". Give one of them a `role`."
        )


def check_aux_roles(role: str, aux: tuple[Aux, ...]) -> tuple[Aux, ...]:
    """
    Refuse two aux of one leaf filed under one role

    Parameters
    ----------
    role
        Role of the leaf

    aux
        Its aux

    Returns
    -------
    :
        `aux`, unchanged

    Raises
    ------
    DuplicateAuxRoleError
        Two of them share a role
    """
    names = [each.role_name for each in aux]
    repeated = tuple(sorted({name for name in names if names.count(name) > 1}))
    if repeated:
        raise DuplicateAuxRoleError(role, repeated)

    return aux
