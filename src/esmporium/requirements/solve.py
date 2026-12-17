"""
Solving a requirement: filling roles with datasets, group by group

The requirements tree says what is needed,
the catalogue says what exists,
and the solver works out whether the one can be satisfied from the other.

We attempt to solve the same tree multiple times, one attempt per group.
A group is a set of datasets from which we try to meet the requirement.
The grouping is set by
[Requirement.group_by][esmporium.requirements.Requirement.group_by].
Each attempt either leads to a solution ([Solution][(m).Solution])
or not ([UnsolvedGroup][(m).UnsolvedGroup]).

Within an attempt, each node of the tree is also given a status
(see [ExplanationStatus][(m).ExplanationStatus]).
The group's outcome is the outcome of the root of the tree,
with whether that status is [ExplanationStatusOk][(m).ExplanationStatusOk]
or [ExplanationStatusNotOk][(m).ExplanationStatusNotOk]
defining whether we found a solution or not.
"""

# A note for whoever adds the next node type: [_eval][(m)._eval] is the fourth of the
# dispatch functions named in the note at the top of
# [esmporium.requirements.tree][]. Like the other three it ends in a `TypeError`
# rather than a silent fallthrough, so a forgotten branch fails loudly.

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum

from esmporium.datasets import DATASET_FACET_COLUMNS, BranchPoint
from esmporium.formatting import readable_list
from esmporium.query import QueryCanonical, QueryProtocol, project_specific_facet_names
from esmporium.requirements.catalogue import (
    AmbiguousVersions,
    Catalogue,
    CatalogueEntry,
    FoundDatasets,
    ParentStatus,
    UnhonouredPin,
    asked_facets,
    dataset_key,
    matches,
    set_facets,
)
from esmporium.requirements.constraints import (
    AnyConstraint,
    ConstraintNotEvaluableError,
    ConstraintView,
    Degraded,
    EnrichmentInput,
    Fail,
    MissingFeature,
    NeedsEnrichment,
    Pass,
    reads_time_info,
)
from esmporium.requirements.dataset_ref import DatasetRef, VersionPin
from esmporium.requirements.relations import (
    Ancestors,
    Lineage,
    Relation,
    Sibling,
    sibling_query,
)
from esmporium.requirements.roles import ROLE_SEPARATOR
from esmporium.requirements.sibling_fixes import (
    SIBLING_FIX_FACETS,
    SiblingFix,
    SiblingFixes,
    SiblingFixKey,
    no_sibling_fixes,
)
from esmporium.requirements.sibling_matching import (
    DEFAULT_SIBLING_MATCHER,
    SIBLING_MATCHERS_BY_PROJECT,
    SiblingMatcher,
    sibling_matcher_for,
)
from esmporium.requirements.tree import (
    AllOf,
    AnyOf,
    Cardinality,
    Leaf,
    Node,
    NotANodeError,
    OptionalNode,
    Requirement,
    Scope,
    effective_query,
    walk_constraints,
    walk_leaves,
)

GroupKey = tuple[tuple[str, str | None], ...]
"""
`(facet, value)` pairs identifying a group

A value can be `None` because a facet can be: CMIP5 has no concept of a grid, so
[CatalogueEntry.grid_label][esmporium.requirements.CatalogueEntry.grid_label] is
`None` for every CMIP5 dataset.
"""


class ExplanationStatusOk(str, Enum):
    """
    Ways in which (part of) a requirement can be met
    """

    SATISFIED = "satisfied"
    """Everything asked for was found"""

    DEGRADED = "degraded"
    """
    A constraint was met, but not as well as it could be

    On the *ok* side, deliberately: the group is satisfied and the analysis can be run.
    This marks the line in the explanation which says what is not ideal about it, and
    the same message is on the solution's
    [notes][(m).Solution.notes] for anything which wants to act on it.
    """

    ABSENT = "absent"
    """
    An optional part was not satisfied, so it was left out

    On the *ok* side, for the same reason as `DEGRADED`: leaving it out is what
    `optional` asked for, so the group is satisfied without it. Its roles are missing
    from the solution's roles, and the solution's [notes][(m).Solution.notes] say
    which part was left out and why.

    Only an *unsatisfied* part is left out. One which is ambiguous, or which could not
    be answered yet, is reported as that instead, so that "we have not looked yet" is
    never read as "it is not there".
    """


class ExplanationStatusNotOk(str, Enum):
    """
    Ways in which (part of) a requirement can fail to be met

    An enum of its own,
    so that a field which can only have failed says so in its type.
    """

    UNSATISFIED = "unsatisfied"
    """There is no dataset, or one was found and a constraint ruled it out"""

    AMBIGUOUS = "ambiguous"
    """There are too many datasets and nothing to choose between them"""

    NEEDS_ENRICHMENT = "needs_enrichment"
    """
    A check could have answered, and the facts it needs are not recorded yet

    Not a failure. A dataset nobody has enriched
    and a dataset nobody has published used to land in the same bucket, so "we have
    not looked yet" was reported as "there is no data" and whoever read it went
    looking for data which was there all along.

    The remedy is concrete: run the enricher over
    [SolveResult.enrich_by_id_inputs][(m).SolveResult.enrich_by_id_inputs] and solve
    again.
    """

    NEEDS_FIND_PARENTS = "needs_find_parents"
    """
    A lineage could be followed, once somebody records the parent it stopped at

    Not a failure. Either nothing has read a parent for a dataset version on the chain
    ([ParentStatus.NOT_LOOKED_FOR][esmporium.requirements.ParentStatus.NOT_LOOKED_FOR]),
    or the parent it names has not been matched to a dataset we hold
    ([ParentStatus.UNRESOLVED][esmporium.requirements.ParentStatus.UNRESOLVED]).

    The remedy is concrete: run [esmporium.db.find_parents_by_id][] over
    [SolveResult.find_parents_by_id_inputs][(m).SolveResult.find_parents_by_id_inputs]
    and solve again.
    """

    MISSING_FEATURE_PLEASE_RAISE_ISSUE = "missing_feature_please_raise_issue"
    """
    The requirement is a fair thing to want and we have not built it
    """


ExplanationStatus = ExplanationStatusOk | ExplanationStatusNotOk
"""
Statuses an [Explanation][(m).Explanation] can carry

A union so that every status has to decide whether it is ok or not
and there is no ambiguity about which is which.
"""

_STATUS_PRIORITY: dict[ExplanationStatusNotOk, int] = {
    ExplanationStatusNotOk.UNSATISFIED: 0,
    ExplanationStatusNotOk.AMBIGUOUS: 1,
    ExplanationStatusNotOk.MISSING_FEATURE_PLEASE_RAISE_ISSUE: 2,
    ExplanationStatusNotOk.NEEDS_FIND_PARENTS: 3,
    ExplanationStatusNotOk.NEEDS_ENRICHMENT: 4,
}
"""
Which status a group takes when its parts fail in different ways, lowest first

One rule orders all five: **the status which wins is the one the others' remedies
would not clear.** A group missing a dataset cannot be satisfied however the ambiguity
is settled, nor however much is enriched, so the missing dataset is the honest
headline. By the same reasoning an ambiguity outranks the three "could not answer"
statuses, and an unsupported requirement outranks both of the others -- recording
facts will not make a feature exist. Finding parents outranks enrichment because it
comes first: until a parent is recorded, the facts it would need enriching cannot be
named.
"""

_COULDNT_ANSWER_STATUSES: tuple[ExplanationStatusNotOk, ...] = (
    ExplanationStatusNotOk.MISSING_FEATURE_PLEASE_RAISE_ISSUE,
    ExplanationStatusNotOk.NEEDS_FIND_PARENTS,
    ExplanationStatusNotOk.NEEDS_ENRICHMENT,
)
"""
The statuses which mean we did not answer, rather than answering "no"
"""

_STATUS_PHRASES: dict[ExplanationStatusNotOk, str] = {
    ExplanationStatusNotOk.UNSATISFIED: "is unsatisfied",
    ExplanationStatusNotOk.AMBIGUOUS: "is ambiguous",
    ExplanationStatusNotOk.NEEDS_ENRICHMENT: "is waiting to be enriched",
    ExplanationStatusNotOk.NEEDS_FIND_PARENTS: "is waiting for a parent to be recorded",
    ExplanationStatusNotOk.MISSING_FEATURE_PLEASE_RAISE_ISSUE: (
        "needs something esmporium cannot check yet"
    ),
}
"""
How each status reads in a sentence, after the thing it is about

For messages, e.g. "sfcWind (alternative 1 of 2) is waiting to be enriched". The raw
value stays what an explanation line is tagged with (`[needs_enrichment]`), which is
short and is what code compares against. Says nothing about what to do, because the
group's own explanation already does.
"""


# A note for developers: these two raise rather than being reported as an unsolved
# group, and the dividing line is worth stating because it is the same line
# `solve` draws everywhere. An unsatisfied or ambiguous group is a fact about the
# *data*: more searching could change it, so it is a result. These are facts about the
# *requirement*: no amount of new data makes a grouping work when nothing records the
# facet it groups on, and reporting it group by group would make one mistake look like
# missing data everywhere.
#
# They are also the second half of a pair. A name we do not model is caught when the
# requirement is built, by
# [UnmodelledFacetError][esmporium.requirements.UnmodelledFacetError], because that
# needs no data. These are the half which does: a name we *do* model, which nothing in
# this catalogue happens to record.
class UngroupableFacetError(ValueError):
    """
    Raised when nothing in the catalogue records a facet the requirement groups on

    Only for [Requirement.group_by][esmporium.requirements.Requirement.group_by].
    `group_by_other_terms` is the escape hatch and is never checked, so a name there
    which nothing records simply puts every dataset in one group.
    """

    def __init__(self, facets: Iterable[str], candidates: int) -> None:
        """
        Initialise the error

        Parameters
        ----------
        facets
            The facets no candidate can answer for

        candidates
            How many datasets were looked at, which is what makes the message
            actionable: it says the search found data and this facet was missing from
            it, rather than that nothing was found at all
        """
        self.facets = tuple(sorted(facets))
        self.candidates = candidates
        them = "it" if len(self.facets) == 1 else "them"
        super().__init__(
            f"Cannot group on {readable_list(self.facets)}: "
            f"none of the {candidates} datasets found records {them}. "
            "A group needs a value for every facet it is keyed on, so no group can "
            "be formed and the requirement cannot be solved as written. "
            "These are facets we can search but store only in the raw search "
            f"documents, so re-searching may populate {them}; "
            "otherwise group on a facet the datasets do record. "
            "Note that a facet whose value is a list of several (a multi-realm "
            "dataset, say) counts as unrecorded, because a group key needs one value. "
            "For a facet only a search document knows, use `group_by_other_terms`, "
            "which is never checked."
        )


class UnrankableFacetError(ValueError):
    """
    Raised when nothing in a tie records a facet the requirement prefers on

    Only for [Requirement.prefer][esmporium.requirements.Requirement.prefer].
    `prefer_other_terms` is the escape hatch: a name there which nothing records
    ranks every candidate equally, so it narrows nothing and the tie is reported as
    [ExplanationStatusNotOk.AMBIGUOUS][(m).ExplanationStatusNotOk] instead.
    """

    def __init__(self, facets: Iterable[str], subject: str, candidates: int) -> None:
        """
        Initialise the error

        Parameters
        ----------
        facets
            The facets no remaining candidate can answer for

        subject
            What was being filled, e.g. a role path

        candidates
            How many candidates were tied
        """
        self.facets = tuple(sorted(facets))
        self.subject = subject
        self.candidates = candidates
        super().__init__(
            f"Cannot rank the {candidates} candidates for {subject} "
            f"on {readable_list(self.facets)}: none of them records "
            f"{'it' if len(self.facets) == 1 else 'them'}, so the preference cannot "
            "break the tie. "
            "We can search these facets but store them only in the raw search "
            "documents, so re-searching may populate them; otherwise prefer on a "
            "facet the datasets do record, narrow the query, or use "
            "`Cardinality.ALL` if every candidate is wanted. "
            "For a facet only a search document knows, use `prefer_other_terms`, "
            "which is never checked and ranks unanswerable candidates equally "
            "rather than raising."
        )


# A note for developers: a `NotImplementedError` rather than a `ValueError`, because
# the requirement is a fair thing to want and the answer is "not yet" rather than "no".
# Grouping CMIP5 by `product` is right, and grouping CMIP5 *and* CMIP6 by it has an
# answer we have not decided on: every CMIP6 dataset would land in one group keyed
# `product=None`, which is either exactly what you meant or a silent accident, and we
# are not guessing which.
#
# Only project-specific facets, and only when *some* candidates answer. The three cases
# at the one site are worth seeing together:
#
#     none of the candidates records it  -> UngroupableFacetError
#     some do, some do not               -> this
#     all of them do                     -> proceed
#
# The last case is the one to be careful not to break: `sub_experiment_id` is
# project-specific and both CMIP6 and CMIP6Plus declare it, so a catalogue holding both
# can be grouped on it throughout. "Spans more than one project" would refuse that,
# which is why the test is what the candidates can answer rather than what projects
# they come from.
#
# Canonical facets with no column (`realm`, `activity`, `resolution`) are deliberately
# left out: partial coverage there is ordinary -- two mirrors of one project return
# different fields, and a multi-valued facet is recorded as nothing at all -- and the
# one-`None`-group answer is the honest one. It is only a facet which belongs to some
# projects and not others where the `None` group means "wrong project" rather than
# "not recorded".
class MixedProjectFacetError(NotImplementedError):
    """
    Raised when a project-specific facet is used across datasets of several projects

    Naming `project` in
    [group_by][esmporium.requirements.Requirement.group_by] is the way through: each
    group then holds one project, so the question does not arise.
    """

    def __init__(
        self, facets: Iterable[str], field_name: str, knowing: int, total: int
    ) -> None:
        """
        Initialise the error

        Parameters
        ----------
        facets
            The project-specific facets only some candidates can answer for

        field_name
            Field they were set on, e.g. `"group_by"`

        knowing
            How many candidates can answer for them

        total
            How many candidates there were
        """
        self.facets = tuple(sorted(facets))
        self.field_name = field_name
        self.knowing = knowing
        self.total = total
        super().__init__(
            f"{field_name} names {readable_list(self.facets)}, which "
            f"{'is' if len(self.facets) == 1 else 'are'} specific to some projects, "
            f"but only {knowing} of the {total} datasets found "
            f"{'records' if knowing == 1 else 'record'} "
            f"{'it' if len(self.facets) == 1 else 'them'} -- so the datasets span "
            "more than one project and the rest have no value for it. "
            "We have not decided what that should mean, so this stops rather than "
            "quietly putting every dataset of the other projects into one group. "
            "Either restrict the requirement to one project "
            "(`where=Query(project=...)`), or add `project` to `group_by` so that "
            "each group holds a single project and the facet is answerable within it."
        )


@dataclass(frozen=True)
class Explanation:
    """
    Why (part of) a requirement was or was not met

    Output rather than diagnostics: [SolveResult.explain][(m).SolveResult.explain]
    renders these for a person to read. Most groups in a real archive are not satisfied,
    and `"unsatisfied"` on its own does not say whether to widen a query, set `prefer`,
    or accept the loss.
    """

    subject: str
    """What this explanation is about, e.g. a role path or a group"""

    status: ExplanationStatus
    """Status"""

    message: str = ""
    """Details, if there are any to add"""

    parts: tuple[Explanation, ...] = ()
    """Explanations of the parts, in the order they were evaluated"""

    def render(self, indent: int = 0) -> str:
        """
        Render as indented text, one line per explanation

        Parameters
        ----------
        indent
            Indentation level to start at

        Returns
        -------
        :
            The rendered explanation

        Examples
        --------
        >>> satisfied = ExplanationStatusOk.SATISFIED
        >>> unsatisfied = ExplanationStatusNotOk.UNSATISFIED
        >>> print(
        ...     Explanation(
        ...         "model=MIROC6",
        ...         unsatisfied,
        ...         parts=(
        ...             Explanation("tas", satisfied, "#1 ('CMIP6.a.tas')"),
        ...             Explanation("rlut", unsatisfied, "no dataset matches ..."),
        ...         ),
        ...     ).render()
        ... )
        [unsatisfied] model=MIROC6
          [satisfied] tas: #1 ('CMIP6.a.tas')
          [unsatisfied] rlut: no dataset matches ...
        """
        line = f"{'  ' * indent}[{self.status.value}] {self.subject}"
        if self.message:
            line = f"{line}: {self.message}"

        return "\n".join([line, *(part.render(indent + 1) for part in self.parts)])


# A note for developers: which alternative an `any_of` used is deliberately not a field
# here. It is in the explanation and the notes, and an analysis which needs to know
# can read which roles were filled.
@dataclass(frozen=True)
class NodeResultOk:
    """
    A node of the tree which is satisfied, within one group
    """

    roles: Mapping[str, tuple[CatalogueEntry, ...]]
    """Role path -> the datasets filling it"""

    explanation: Explanation
    """How this node was satisfied"""

    lineages: Mapping[str, tuple[Lineage, ...]] = field(default_factory=dict)
    """
    Role path of a leaf -> the chain behind each dataset filling it

    Empty when no leaf below asked for a lineage, which is every requirement that does
    not mention one. The datasets in these chains are also in `roles`, under the paths
    the lineage names; this is the same datasets in the shape a check reads them, where
    the order of the chain and which end is which are what matter.

    Keyed rather than a flat tuple, which [Solution.lineages][(m).Solution.lineages] is,
    because a check names the role it is talking about and so has to be handed the
    chains under those names. Working the key back out from the chains would mean
    searching `roles` for each anchor, which two leaves holding the same dataset would
    make ambiguous.
    """

    notes: tuple[str, ...] = ()
    """
    What is worth knowing about this node, where it is satisfied anyway

    What is not ideal about it, which also appears in the explanation on the lines
    marked [ExplanationStatusOk.DEGRADED][(m).ExplanationStatusOk], and what a
    constraint which passed said about how it reached its answer, such as an
    assumption it rests on. They are collected flat here so that a caller can read them
    without walking the tree, which is the difference between acting on them and only
    printing them.
    """


@dataclass(frozen=True)
class NodeResultNotOk:
    """
    Why one node of the tree was not satisfied, within one group
    """

    status: ExplanationStatusNotOk
    """Status"""

    explanation: Explanation
    """Explanation"""

    enrich_by_id_inputs: tuple[EnrichmentInput, ...] = ()
    """
    What has to be recorded before this node can be judged

    Empty for every status but
    [NEEDS_ENRICHMENT][(m).ExplanationStatusNotOk], and carried flat rather than left
    in the explanation because the whole value of it is being handed to the enricher
    unread. See
    [SolveResult.enrich_by_id_inputs][(m).SolveResult.enrich_by_id_inputs].
    """

    find_parents_by_id_inputs: tuple[int, ...] = ()
    """
    The dataset versions whose parents have to be recorded to judge this node

    Empty for every status but [NEEDS_FIND_PARENTS][(m).ExplanationStatusNotOk], and
    carried flat. See
    [SolveResult.find_parents_by_id_inputs][(m).SolveResult.find_parents_by_id_inputs].
    """


NodeResult = NodeResultOk | NodeResultNotOk
"""The result of evaluating one node of the tree, within one group"""


@dataclass(frozen=True)
class Solution:
    """
    The datasets which satisfy the requirement for one group
    """

    key: GroupKey
    """Values of the `group_by` facets"""

    roles: Mapping[str, tuple[CatalogueEntry, ...]]
    """
    Role path -> the datasets filling it

    Always a tuple, whatever the
    [cardinality][esmporium.requirements.Requirement.cardinality], so that everything
    reading this has one shape to handle. [one][(m).Solution.one] is the way to
    ask for the single dataset in a role.
    """

    explanation: Explanation
    """How the group was satisfied"""

    lineages: tuple[Lineage, ...] = ()
    """
    The chains behind the datasets in this group, one per dataset which has one

    See [NodeResultOk.lineages][(m).NodeResultOk.lineages].
    """

    notes: tuple[str, ...] = ()
    """
    What is worth knowing about this solution, which is satisfied regardless

    What is not ideal about it, and what any constraint which passed said about how
    it reached its answer. Empty for a group which met every constraint outright and
    had nothing to say. A non-empty one is still a solution -- the datasets in
    `roles` are the answer and the analysis can be run -- with something worth
    recording alongside the result. See
    [NodeResultOk.notes][(m).NodeResultOk.notes].
    """

    def one(self, role: str) -> CatalogueEntry:
        """
        Get the single dataset in a role

        Parameters
        ----------
        role
            Role path

        Returns
        -------
        :
            The dataset filling `role`

        Raises
        ------
        KeyError
            `role` is not a role path of the requirement

        ValueError
            `role` holds more than one dataset, i.e. the requirement was probably
            solved with `cardinality=Cardinality.ALL`
        """
        entries = self.roles[role]
        if len(entries) != 1:
            msg = (
                f"{role!r} holds {len(entries)} datasets, so there is no single one to "
                "return. Read `roles` directly (solving with "
                "`cardinality=Cardinality.ONE` may also fix this)."
            )
            raise ValueError(msg)

        return entries[0]


@dataclass(frozen=True)
class UnsolvedGroup:
    """
    A group for which no solution was found

    "Not found" rather than "does not exist": a group in
    [SolveResult.couldnt_answer][(m).SolveResult.couldnt_answer] is one we did not
    answer for, and [status][(m).UnsolvedGroup.status] is what says which of the two
    this is.
    """

    key: GroupKey
    """Values of the `group_by` facets"""

    status: ExplanationStatusNotOk
    """Status"""

    explanation: Explanation
    """Explanation"""

    enrich_by_id_inputs: tuple[EnrichmentInput, ...] = ()
    """
    What has to be recorded before this group can be judged

    See [NodeResultNotOk.enrich_by_id_inputs][(m).NodeResultNotOk.enrich_by_id_inputs].
    """

    find_parents_by_id_inputs: tuple[int, ...] = ()
    """
    The dataset versions whose parents have to be recorded to judge this group

    See
    [NodeResultNotOk.find_parents_by_id_inputs][(m).NodeResultNotOk.find_parents_by_id_inputs].
    """


@dataclass(frozen=True)
class SolveResult:
    """
    The result of solving a requirement: every group, sorted into what became of it

    Every group which was discovered appears in exactly one of the four mappings,
    one per status.
    """

    requirement: Requirement
    """
    The requirement which was solved

    Kept so that a result can answer for itself, which is what makes "has this become
    satisfiable?" a comparison of two results:
    [requirement_hash][esmporium.requirements.Requirement.requirement_hash] tells you
    whether both solves asked the same question, so that a group which moved from
    `unsatisfied` to `satisfied` means new data arrived rather than someone having
    quietly edited what was asked for.
    """

    satisfied: Mapping[GroupKey, Solution] = field(default_factory=dict)
    """Solutions, i.e. groups for which the requirement is satisfied"""

    unsatisfied: Mapping[GroupKey, UnsolvedGroup] = field(default_factory=dict)
    """Groups missing a dataset"""

    ambiguous: Mapping[GroupKey, UnsolvedGroup] = field(default_factory=dict)
    """Groups where a role had several candidates and nothing to choose between them"""

    notes: tuple[str, ...] = ()
    """
    What the solve as a whole has to say, rather than any one group

    About the requirement's version pins: a pin which matched no dataset, a pin whose
    version could not be used, and a pinned dataset also reached as a parent, at its
    link's version rather than the pinned one.
    """

    couldnt_answer: Mapping[GroupKey, UnsolvedGroup] = field(default_factory=dict)
    """
    Groups we did not answer for, each carrying which status applied and why

    The fourth bucket, and the one which is not a verdict. The other three say what
    became of a group; this one says we did not get that far, and
    [UnsolvedGroup.status][(m).UnsolvedGroup.status] says which of the three reasons
    applied -- the facts are not recorded yet
    ([NEEDS_ENRICHMENT][(m).ExplanationStatusNotOk]), a parent on a lineage is not
    recorded yet ([NEEDS_FIND_PARENTS][(m).ExplanationStatusNotOk]), or the
    requirement is one we have not built
    ([MISSING_FEATURE_PLEASE_RAISE_ISSUE][(m).ExplanationStatusNotOk]).
    """

    @property
    def enrich_by_id_inputs(self) -> tuple[EnrichmentInput, ...]:
        """
        Get what to hand the enricher to clear every group we could not judge

        Returns
        -------
        :
            One entry per (dataset, missing fact), deduplicated, in group order

            Flat and deduplicated on purpose: a dataset which two groups both need
            enriched is enriched once. It names *which* fact is missing, so the
            enricher knows whether it has a filename to parse or a header to fetch,
            and it is shaped to pass straight back rather than to be read and retyped.

        Examples
        --------
        The round trip this exists for, written out:

        ```python
        result = solve(requirement, catalogue)
        if result.enrich_by_id_inputs:
            enrich_by_id(result.enrich_by_id_inputs)
            result = solve(requirement, catalogue)
        ```
        """
        found: dict[EnrichmentInput, None] = {}
        for group in self.couldnt_answer.values():
            found.update(dict.fromkeys(group.enrich_by_id_inputs))

        return tuple(found)

    @property
    def find_parents_by_id_inputs(self) -> tuple[int, ...]:
        """
        Get the version ids to hand `find_parents_by_id`, to follow stopped lineages

        Returns
        -------
        :
            Dataset version ids, deduplicated, in group order

            Each is the version a lineage stopped at, which is the one to start
            [esmporium.db.find_parents_by_id][] from, and they are ids of
            [DatasetVersion][esmporium.db.schema.DatasetVersion] rows because that is
            what `find_parents_by_id` takes.

        Examples
        --------
        `find_parents_by_id` also needs to be told where to stop, which is the
        experiment the lineage's `until` names:

        ```python
        result = solve(requirement, catalogue)
        if result.find_parents_by_id_inputs:
            find_parents_by_id(
                session,
                result.find_parents_by_id_inputs,
                until_experiment=("piControl",),
            )
            result = solve(requirement, catalogue)
        ```
        """
        found: dict[int, None] = {}
        for group in self.couldnt_answer.values():
            found.update(dict.fromkeys(group.find_parents_by_id_inputs))

        return tuple(found)

    @property
    def download_by_id_inputs(self) -> tuple[int, ...]:
        """
        Get the versions to hand `download_by_id`, to download what the solve chose

        Returns
        -------
        :
            Dataset version ids, deduplicated, in group order

            Every dataset filling a role in a [satisfied][(m).SolveResult.satisfied]
            group, and every member of its lineages, so the parents in between are
            downloaded too. Only satisfied groups: the others are not an answer yet.
            A parent two groups share (one `historical` behind two scenarios) is
            named once.

        Examples
        --------
        ```python
        result = solve(requirement, DatabaseCatalogue(session))
        download_by_id(engine, result.download_by_id_inputs, root)
        ```
        """
        found: dict[int, None] = {}
        for solution in self.satisfied.values():
            for entries in solution.roles.values():
                found.update(dict.fromkeys(entry.id for entry in entries))

            for lineage in solution.lineages:
                found.update(dict.fromkeys(entry.id for entry in lineage.members))

        return tuple(found)

    def version_pins(self) -> tuple[VersionPin, ...]:
        """
        Get a pin for every version the satisfied groups chose

        Every dataset a leaf or a sibling filled, never a parent (whose version is its
        link's) or an aux dataset. Each pin names its dataset by our database ID and
        by its columns, so it reads and is double-checked when it is resolved.

        Returns
        -------
        :
            The pins, one per dataset, in a stable order

        Examples
        --------
        Freeze an analysis, so that solving again gives the same versions however
        much is republished:

        ```python
        result = solve(req, catalogue)
        locked = req.with_version_pins(result.version_pins())
        ```
        """
        parents = {
            member.id
            for solution in self.satisfied.values()
            for lineage in solution.lineages
            if lineage.kind == "ancestors"
            for member in lineage.members[1:]
        }
        chosen: dict[int, CatalogueEntry] = {}
        for solution in self.satisfied.values():
            for entries in solution.roles.values():
                for entry in entries:
                    if entry.id not in parents and entry.dataset_id is not None:
                        chosen.setdefault(entry.dataset_id, entry)

        return tuple(
            VersionPin(
                DatasetRef(
                    id=dataset_id,
                    **{name: getattr(entry, name) for name in DATASET_FACET_COLUMNS},
                ),
                entry.version,
            )
            for dataset_id, entry in sorted(chosen.items())
        )

    def explain(self) -> str:
        """
        Explain every group

        Returns
        -------
        :
            A title naming the requirement, then one block per group, in a
            stable order.

            The title is there because the blocks name only their group: two
            requirements solved against the same catalogue are otherwise
            indistinguishable once the output is pasted somewhere else.

            When no group was discovered at all there is nothing to render, so the
            answer says why instead: an empty string would read as a bug.
        """
        groups: list[Solution | UnsolvedGroup] = [
            *self.satisfied.values(),
            *self.unsatisfied.values(),
            *self.ambiguous.values(),
            *self.couldnt_answer.values(),
        ]
        notes = [f"note: {note}" for note in self.notes]
        if not groups:
            # `_no_groups` names the requirement itself, so it needs no title.
            return "\n\n".join([self._no_groups(), *notes])

        title = (
            f"Requirement {self.requirement.name!r}, grouped by "
            f"{readable_list(group_facets(self.requirement))}:"
        )

        return "\n\n".join(
            [
                title,
                *(
                    group.explanation.render()
                    for group in sorted(groups, key=lambda group: _sortable(group.key))
                ),
                *notes,
            ]
        )

    def _no_groups(self) -> str:
        where = self.requirement.where
        asked = "; ".join(
            f"{role_prefix}{leaf.role} ({describe_query(effective_query(leaf, where))})"
            for role_prefix, leaf in walk_leaves(self.requirement.tree)
        )

        return (
            "No groups were discovered, so nothing was solved: no dataset in the "
            f"catalogue matched any leaf of requirement {self.requirement.name!r}. "
            "A group is discovered from the candidates the leaves find, grouped by "
            f"{readable_list(group_facets(self.requirement))}, so no candidates means "
            f"no groups. The leaves asked for: {asked}."
        )


@dataclass(frozen=True)
class _Context:
    """What stays the same while one group is evaluated"""

    requirement: Requirement
    catalogue: Catalogue
    """
    The datasets available

    Kept because a lineage is followed *during* the evaluation of a leaf rather than
    before it: which dataset's parent to ask for is only known once the leaf has
    chosen, so unlike a leaf's candidates these lookups cannot be done up front.
    """
    found: Mapping[LookupKey, FoundDatasets]
    """
    What a leaf asks the catalogue -> its answer, before grouping

    Built once by [_candidates_by_lookup][(m)._candidates_by_lookup], because a leaf's
    candidates are the same in every group. Keyed by the question rather than by role
    path, because two alternatives of an `any_of` can fill the same role with
    different queries. Read with [_lookup_key][(m)._lookup_key].
    """
    needs_facets: frozenset[str]
    """
    The facets this solve will ask an entry about, i.e. [facets_read][(m).facets_read]

    Held rather than recomputed because every hop of every lineage has to pass it on.
    """
    needs_time_info: bool
    """
    Whether a constraint in this solve reads time, i.e.
    [time_info_read][(m).time_info_read]

    Held for the same reason as `needs_facets`.
    """
    group: dict[str, str | None]
    sibling_matchers: Mapping[str, SiblingMatcher] = field(
        default_factory=lambda: SIBLING_MATCHERS_BY_PROJECT
    )
    """
    The rule choosing a sibling, per project, as [solve][(m).solve] was given them
    """
    sibling_fixes: SiblingFixes = no_sibling_fixes
    """
    The user's choices of sibling, as [solve][(m).solve] was given them
    """


def _sortable(key: GroupKey) -> tuple[str, ...]:
    return tuple("" if value is None else value for _, value in key)


def _describe_group(group: Mapping[str, str | None]) -> str:
    """
    Describe a group, for a message a person is going to read

    One spelling, used by the group's own explanation and by the messages of the
    leaves inside it. Two spellings would be free to drift, and a leaf which named
    the group differently to the block it sits under would read as a second group.

    Parameters
    ----------
    group
        Facet -> value, as [_Context.group][(m)._Context] holds it

    Returns
    -------
    :
        The group, e.g. `model=ACCESS-CM2, variant_label=r1i1p1f1`
    """
    return ", ".join(f"{facet}={value}" for facet, value in group.items())


def describe_query(query: QueryProtocol) -> str:
    """
    Describe a query briefly, for a message a person is going to read

    Every facet the query sets, whichever of the three homes it sits in, since
    [set_facets][esmporium.requirements.set_facets] flattens all three.

    Parameters
    ----------
    query
        Query to describe

    Returns
    -------
    :
        The query's facets, e.g. `experiment=abrupt-4xCO2|abrupt4xCO2, variable=tas`,
        with `|` between the values of one facet because several values are an "or"

    Examples
    --------
    >>> from esmporium.query import Query
    >>> describe_query(
    ...     Query(variable="tas", experiment=("abrupt-4xCO2", "abrupt4xCO2"))
    ... )
    'experiment=abrupt-4xCO2|abrupt4xCO2, variable=tas'
    """
    return ", ".join(
        f"{facet}={'|'.join(values)}" for facet, values in set_facets(query).items()
    )


def _describe_entry(entry: CatalogueEntry) -> str:
    # The ID, id_project_specific and the version. The integer is the key to the
    # version's row, for anyone going to look it up or link to it; the project-specific
    # ID is the dataset in the project's own language, which is what a user can search
    # for; and the version says which release of it this is.
    return f"#{entry.id} ({entry.id_project_specific!r}, v{entry.version})"


def _differing_facets(candidates: Sequence[CatalogueEntry]) -> tuple[str, ...]:
    """
    Get the facets on which candidates disagree

    What is worth printing when a role is ambiguous. Every candidate matched the same
    query and the same group, so the facets they have in common say nothing about why
    there is more than one; the facets they differ on are exactly what `prefer` would
    have to name.

    Parameters
    ----------
    candidates
        The candidates, at least one

    Returns
    -------
    :
        The facets which take more than one value across `candidates`
    """
    # Only facets every candidate can answer for. A facet one of them does not know
    # reads as `None`, so including it would report a difference between "gn" and
    # "nothing recorded", which is not a difference the user can act on with `prefer`.
    shared = frozenset.intersection(
        *(candidate.known_facets() for candidate in candidates)
    ) - frozenset(DATASET_FACET_COLUMNS)

    return tuple(
        facet
        for facet in (*DATASET_FACET_COLUMNS, *sorted(shared))
        if len({candidate.facet(facet) for candidate in candidates}) > 1
    )


def _pending_constraints(constraints: Sequence[AnyConstraint]) -> str:
    """
    Say that constraints were never reached, when there were any

    Parameters
    ----------
    constraints
        The constraints attached to whatever could not be narrowed down

    Returns
    -------
    :
        A sentence to append to an ambiguity message, or `""` when there is nothing to
        say
    """
    if not constraints:
        return ""

    named = readable_list([type(each).__name__ for each in constraints])

    return (
        f" Note that {named} was not evaluated, because a check judges the dataset "
        "which was chosen and nothing was: one of these candidates may well be the one "
        "that passes."
        if len(constraints) == 1
        else (
            f" Note that {named} were not evaluated, because a check judges the "
            "dataset which was chosen and nothing was: one of these candidates may "
            "well be the one that passes."
        )
    )


def _ambiguous_message(
    candidates: Sequence[CatalogueEntry],
    ctx: _Context,
    pending: Sequence[AnyConstraint] = (),
) -> str:
    """
    Explain an ambiguity in terms of what the user can do about it

    Parameters
    ----------
    candidates
        The candidates left over, more than one

    ctx
        What is being solved

    pending
        Constraints attached to what was being filled, which were therefore never
        reached. Named in the message, because "narrow this down and the checks will
        run" is the actionable part and is not otherwise visible.

    Returns
    -------
    :
        The message
    """
    unreached = _pending_constraints(pending)
    differing = _differing_facets(candidates)
    if not differing:
        listed = ", ".join(_describe_entry(candidate) for candidate in candidates)

        # Whether anything was left unread decides which of these two is true, and
        # they are not variations on one message. A solve which read everything has
        # found a hole in our data model; a solve which was told to read only some
        # facets has simply not looked, and pointing that at the issue tracker would
        # send us bug reports about an optimisation working as intended.
        if any(candidate.facets_loaded is not None for candidate in candidates):
            named = readable_list(sorted(facets_read(ctx.requirement)))

            return (
                f"{len(candidates)} candidates which agree on every facet this solve "
                f"read, so nothing in hand can choose between them: {listed}. "
                f"This requirement names {named}, so nothing else was read: a facet "
                "which tells these apart may exist and simply not have been looked "
                "at. Name it in the requirement to have it read -- in "
                "`group_by_other_terms` or `prefer_other_terms` for a facet only a "
                "search document knows -- or use `cardinality=Cardinality.ALL` to "
                f"keep them all.{unreached}"
            )

        # The issue tracker rather than advice, because a catalogue backed by our
        # database cannot get here: ingestion refuses two datasets which agree on
        # every column, `id_project_specific` included (see
        # [UnhandledDatasetClashError][esmporium.db.UnhandledDatasetClashError]),
        # so these two differ in a facet which exists but reached neither a column
        # nor `project_facets` nor `other_terms`. That is ours to fix, not the
        # user's to work around, and
        # "narrow the query" is not offered because there is nothing visible to
        # narrow on.
        return (
            f"{len(candidates)} candidates which agree on every facet, so no facet can "
            f"choose between them: {listed}. They differ only in their "
            "project-specific ID, which cannot be used to break a tie."
            "This should not happen: datasets agreeing on every column are stored "
            "separately only when their project-specific IDs differ, so the facet "
            "which tells these apart exists but has not reached the solver. Please "
            "raise an issue at https://github.com/esmporium/esmporium/issues quoting "
            "the message above. `cardinality=Cardinality.ALL` keeps them all in "
            f"the meantime.{unreached}"
        )

    listed = ", ".join(
        f"{_describe_entry(candidate)} with "
        + ", ".join(f"{facet}={candidate.facet(facet)!r}" for facet in differing)
        for candidate in candidates
    )
    lead = (
        f"{len(candidates)} candidates, differing in {readable_list(differing)}: "
        f"{listed}"
    )
    # Both preference fields, because either could be the one that was tried and came
    # up short, and a message which named only `prefer` would read as though
    # `prefer_other_terms` had been ignored.
    all_preferences = {
        **ctx.requirement.prefer,
        **ctx.requirement.prefer_other_terms,
    }
    if not all_preferences:
        example = differing[0]

        return (
            f"{lead}. Nothing was given to choose between them: set `prefer` on the "
            f"requirement (e.g. `prefer={{{example!r}: (...)}}`), narrow the query, or "
            f"use `cardinality=Cardinality.ALL` to keep them all.{unreached}"
        )

    preferences = "; ".join(
        f"{facet} in the order {readable_list(order)}"
        for facet, order in all_preferences.items()
    )

    return (
        f"{lead}. Preferring {preferences} did not narrow this to one, since the "
        "candidates left over are equally preferred: add the facet they differ on to "
        f"`prefer`, or narrow the query.{unreached}"
    )


def _choose(
    candidates: Sequence[CatalogueEntry],
    ctx: _Context,
    subject: str,
    cardinality: Cardinality,
    pending: Sequence[AnyConstraint] = (),
) -> tuple[CatalogueEntry, ...] | NodeResultNotOk:
    """
    Narrow candidates to the datasets which fill a role

    Parameters
    ----------
    candidates
        The candidates, at least one

    ctx
        What is being solved

    subject
        What is being filled, used in the explanation

    cardinality
        How many datasets may fill the role

    pending
        Constraints which will judge whatever is chosen, named in the message if
        nothing is. They are not applied here: a check judges the dataset which was
        picked rather than deciding which to pick, so an ambiguity is reported rather
        than resolved by them.

    Returns
    -------
    :
        The datasets, or why they could not be narrowed down
    """
    remaining = list(candidates)

    # Nothing below is reached unless there is a choice, which is the whole reason
    # `prefer` fails later than `group_by`: a preference which was never needed is not
    # a mistake worth stopping for. One consequence to know about: this makes an
    # unanswerable `prefer` facet depend on the data, so the same requirement can raise
    # against one catalogue and not another.
    #
    # Only the modelled field is checked. `prefer_other_terms` is unchecked by
    # construction, and an unanswerable facet there ranks every candidate equally (all
    # `None`, so all unlisted), which narrows nothing and leaves the tie to be reported
    # as ambiguous.
    if len(remaining) > 1 and ctx.requirement.prefer:
        unrankable = _unanswerable_facets(ctx.requirement.prefer, remaining)
        if unrankable:
            raise UnrankableFacetError(unrankable, subject, len(remaining))

        # The mixed-project case matters more here than it does for grouping, and is
        # the reason this check is not grouping's alone. An unlisted value ranks behind
        # every listed one, so a project-specific facet whose value is `None` for the
        # projects which do not have it ranks every one of their datasets last --
        # `prefer={"product": ("output2",)}` quietly becomes "prefer CMIP5 over CMIP6".
        # Grouping at least leaves a visible `product=None` in the key; this leaves
        # nothing at all, just a different dataset chosen.
        #
        # No `project not in group_by` carve-out is needed: if `project` is a group
        # facet then every candidate in a group shares a project, so either all of them
        # know the facet or none do and this cannot fire.
        _check_project_facets_are_shared(ctx.requirement.prefer, remaining, "prefer")

    # This way of doing preferences is tightly coupled to using a list of values.
    # If we ever open this up to allowing more custom injections,
    # this will need to be extracted out and re-written.
    #
    # The modelled preferences are applied before the escape-hatch ones, so a facet we
    # model always out-ranks one we do not rather than the two interleaving
    # alphabetically. Within each, the order is alphabetical, which means facet
    # priority is not the user's to choose -- a known limit, and the thing to fix if
    # preferences ever become pluggable (see `Requirement.prefer`).
    for preferences in (ctx.requirement.prefer, ctx.requirement.prefer_other_terms):
        for facet in sorted(preferences):
            order = preferences[facet]
            ranks = [
                order.index(value)
                if (value := candidate.facet(facet)) in order
                # Unlisted values rank behind every listed one, rather than being
                # dropped: `prefer` says which is better, not which is allowed.
                else len(order)
                for candidate in remaining
            ]
            best = min(ranks)
            remaining = [
                candidate
                for candidate, rank in zip(remaining, ranks, strict=True)
                if rank == best
            ]

    if cardinality is Cardinality.ONE and len(remaining) > 1:
        return NodeResultNotOk(
            ExplanationStatusNotOk.AMBIGUOUS,
            Explanation(
                subject,
                ExplanationStatusNotOk.AMBIGUOUS,
                _ambiguous_message(remaining, ctx, pending),
            ),
        )

    return tuple(remaining)


@dataclass(frozen=True)
class _Hop:
    """One step up a lineage"""

    parent: CatalogueEntry
    """The dataset which was found"""

    provenance: str
    """
    How the catalogue came to it, as a phrase for a person to read

    Carried through to the explanation rather than acted on. See
    [ParentLookup.provenance][esmporium.requirements.ParentLookup.provenance].
    """

    branch_points: tuple[BranchPoint, ...] | None = None
    """
    Where the dataset below branched from this one, when the solve loaded it

    See [ParentLookup.branch_points][esmporium.requirements.ParentLookup.branch_points].
    """


def _no_parent_message(
    current: CatalogueEntry, ancestors: Ancestors, status: ParentStatus
) -> str:
    """
    Explain why a lineage could not take its next step

    One message per [ParentStatus][esmporium.requirements.ParentStatus], because what
    to do about each is different and a single message would have to be vague enough to
    fit all six.

    Parameters
    ----------
    current
        Dataset whose parent was asked for

    ancestors
        The relation being followed

    status
        What the catalogue answered. Never
        [ParentStatus.FOUND][esmporium.requirements.ParentStatus.FOUND], which is not a
        failure.

    Returns
    -------
    :
        The message

    Raises
    ------
    ValueError
        `status` is `FOUND`, i.e. there was nothing to explain
    """
    subject = _describe_entry(current)
    target = f"a dataset matching {describe_query(ancestors.until)}"

    if status is ParentStatus.NOT_LOOKED_FOR:
        return (
            f"nothing has read a parent for {subject} yet, so the chain back to "
            f"{target} cannot be followed. This is work waiting to be done rather "
            "than missing data: run `esmporium.db.find_parents_by_id` over this "
            "dataset, with `until_experiment` naming the experiments `until` names, "
            "and solve again."
        )

    if status is ParentStatus.ROOT:
        return (
            f"{subject} declares no parent, so its chain ends there, before reaching "
            f"{target}. Either the lineage is asking for an ancestor this simulation "
            "does not have, or `until` names the wrong experiment."
        )

    if status is ParentStatus.UNRESOLVED:
        return (
            f"{subject} names a parent which has not been matched to a dataset we "
            f"hold, so the chain back to {target} stops here. This is work waiting "
            "to be done rather than missing data: run "
            "`esmporium.db.find_parents_by_id` over this dataset, which searches for "
            "the parent, and solve again."
        )

    if status is ParentStatus.PARENT_NOT_FOUND:
        return (
            f"the parent {subject} names was searched for and the archive published "
            f"nothing for it, so the chain cannot reach {target}. A chain can end in "
            "a parent which is named and does not exist."
        )

    if status is ParentStatus.VARIABLE_MISSING:
        return (
            f"the parent {subject} names does not publish its variable, so there is "
            f"no dataset to fill the role. The simulation is there; this variable of "
            "it is not."
        )

    if status is ParentStatus.NO_USABLE_VERSION:
        return (
            f"the release of {subject}'s parent which the parent link records is "
            "retracted, and the requirement does not allow retracted data, so the "
            f"chain back to {target} stops here. Solve with `allow_retracted=True`, "
            "or record a different release by running "
            "`esmporium.db.find_parents_by_id` with a `version_chooser`."
        )

    msg = f"{status!r} is not a reason a parent was not found"
    raise ValueError(msg)


_NOT_YET_PARENT_STATUSES: frozenset[ParentStatus] = frozenset(
    {ParentStatus.NOT_LOOKED_FOR, ParentStatus.UNRESOLVED}
)
"""
The parent lookups which mean "not recorded yet" rather than "no"

Both are cleared by [esmporium.db.find_parents_by_id][], so a lineage which stops at one
is reported as [NEEDS_FIND_PARENTS][(m).ExplanationStatusNotOk] rather than as
unsatisfied.
"""


def _ancestor_lineage(
    entry: CatalogueEntry, ancestors: Ancestors, ctx: _Context, subject: str
) -> tuple[_Hop, ...] | NodeResultNotOk:
    """
    Follow parent links up from a dataset until one matches `until`

    Parameters
    ----------
    entry
        Dataset to start from, i.e. the one filling the leaf's role

    ancestors
        The relation to follow

    ctx
        What is being solved

    subject
        Role path being filled, used in the explanation

    Returns
    -------
    :
        One hop per parent, closest first, the last of which matched `until`.
        At least one long.

        Or why the chain could not be followed: `needs_find_parents` when a parent on
        the way is not recorded yet, carrying the version the walk stopped at, and
        `unsatisfied` otherwise. Never `ambiguous`: a lineage either reaches what it
        was told to reach or it does not, and a dataset has one parent.
    """
    if matches(ancestors.until, entry):
        # A chain ends at a dataset matching `until`, so it cannot start at one.
        # `check_lineage_does_not_start_at_target` refuses this when the requirement
        # is written, wherever the query settles it; this is the same rule for the
        # datasets where only the data says so, and it is reported rather than raised
        # because which datasets a query found is not the requirement's mistake.
        return NodeResultNotOk(
            ExplanationStatusNotOk.UNSATISFIED,
            Explanation(
                subject,
                ExplanationStatusNotOk.UNSATISFIED,
                f"{_describe_entry(entry)} already matches "
                f"{describe_query(ancestors.until)}, which is where this lineage "
                "says to stop, so there is no chain to walk back. "
                "`esmporium.db.find_parents_by_id` stops at such a dataset and records "
                "no parent for it, so nothing would resolve this lineage. Either this "
                "dataset is not one the requirement meant to select, or `until` "
                "names the wrong place to stop.",
            ),
        )

    hops: list[_Hop] = []
    current = entry
    for _ in range(ancestors.max_hops):
        lookup = ctx.catalogue.parent_of(
            current,
            allow_retracted=ctx.requirement.allow_retracted,
            needs_facets=ctx.needs_facets,
            needs_time_info=ctx.needs_time_info,
        )
        if lookup.parent is None:
            if lookup.status in _NOT_YET_PARENT_STATUSES:
                return NodeResultNotOk(
                    ExplanationStatusNotOk.NEEDS_FIND_PARENTS,
                    Explanation(
                        subject,
                        ExplanationStatusNotOk.NEEDS_FIND_PARENTS,
                        _no_parent_message(current, ancestors, lookup.status),
                    ),
                    find_parents_by_id_inputs=(current.id,),
                )

            return NodeResultNotOk(
                ExplanationStatusNotOk.UNSATISFIED,
                Explanation(
                    subject,
                    ExplanationStatusNotOk.UNSATISFIED,
                    _no_parent_message(current, ancestors, lookup.status),
                ),
            )

        hops.append(_Hop(lookup.parent, lookup.provenance, lookup.branch_points))

        # Tested against the parent rather than against `current`, so a chain can pass
        # through a dataset of the kind it is looking for -- an abrupt-4xCO2 which
        # branched from a piControl which branched from another one stops at the first.
        # The dataset the lineage hangs off is handled before the walk starts, where a
        # chain which begins at its own target is refused rather than walked.
        if matches(ancestors.until, lookup.parent):
            return tuple(hops)

        current = lookup.parent

    return NodeResultNotOk(
        ExplanationStatusNotOk.UNSATISFIED,
        Explanation(
            subject,
            ExplanationStatusNotOk.UNSATISFIED,
            f"did not reach {describe_query(ancestors.until)} within "
            f"{ancestors.max_hops} parents of {_describe_entry(entry)}. "
            "`max_hops` is a guard rather than the stopping rule, and is set well "
            "above any real lineage, so reaching it means the chain is not going "
            "where `until` says.",
        ),
    )


def _sibling_lineage(
    entry: CatalogueEntry,
    sibling: Sibling,
    query: QueryCanonical,
    ctx: _Context,
    subject: str,
) -> tuple[_Hop, ...] | NodeResultNotOk:
    """
    Find a dataset's sibling by matching facets

    Parameters
    ----------
    entry
        Dataset whose sibling is wanted, i.e. the one filling the leaf's role

    sibling
        The relation to resolve

    query
        The leaf's effective query, which the sibling's query is built from

    ctx
        What is being solved

    subject
        Role path being filled, used in the explanation

    Returns
    -------
    :
        One hop, the sibling, with no branch points: there is no link between the two
        to have one.

        Or why there is none: `unsatisfied` when nothing matches, and `ambiguous` when
        several match equally well, naming them. Never `needs_find_parents`: a sibling
        is found from what a search saved, with no parent links involved.
    """
    looked_for = sibling_query(query, sibling)
    if matches(sibling.query, entry):
        # The same rule `check_lineage_does_not_start_at_target` applies when the
        # requirement is built, for the datasets where only the data says so.
        return NodeResultNotOk(
            ExplanationStatusNotOk.UNSATISFIED,
            Explanation(
                subject,
                ExplanationStatusNotOk.UNSATISFIED,
                f"{_describe_entry(entry)} already matches "
                f"{describe_query(sibling.query)}, which is what its sibling is "
                "looked for with, so the only sibling it could have is itself. "
                "Either this dataset is not one the requirement meant to select, or "
                "the sibling's `query` names the wrong experiment.",
            ),
        )

    candidates = [
        candidate
        for candidate in ctx.found[
            _query_lookup_key(looked_for, ctx.requirement.allow_retracted)
        ]
        if candidate.id != entry.id
    ]
    fixed = _sibling_fix(entry, looked_for, candidates, ctx.sibling_fixes)
    if isinstance(fixed, str):
        return NodeResultNotOk(
            ExplanationStatusNotOk.AMBIGUOUS,
            Explanation(subject, ExplanationStatusNotOk.AMBIGUOUS, fixed),
        )

    fix, fixed_candidates = fixed
    matcher = sibling_matcher_for(entry.project, ctx.sibling_matchers)
    outcome = matcher(entry, fixed_candidates, fix)
    if outcome.sibling is not None:
        return (_Hop(outcome.sibling, outcome.basis or "", ()),)

    if outcome.is_ambiguous:
        return NodeResultNotOk(
            ExplanationStatusNotOk.AMBIGUOUS,
            Explanation(
                subject,
                ExplanationStatusNotOk.AMBIGUOUS,
                f"the sibling of {_describe_entry(entry)} could be any of "
                f"{', '.join(_describe_entry(each) for each in outcome.candidates)}: "
                f"{outcome.reason}",
            ),
        )

    return NodeResultNotOk(
        ExplanationStatusNotOk.UNSATISFIED,
        Explanation(
            subject,
            ExplanationStatusNotOk.UNSATISFIED,
            f"no sibling of {_describe_entry(entry)} matching "
            f"{describe_query(looked_for)}: {outcome.reason}",
        ),
    )


def _sibling_fix(
    entry: CatalogueEntry,
    looked_for: QueryCanonical,
    candidates: Sequence[CatalogueEntry],
    fixes: SiblingFixes,
) -> tuple[SiblingFix | None, Sequence[CatalogueEntry]] | str:
    """
    Find the user's choice of sibling for one dataset, if they made one

    Parameters
    ----------
    entry
        Dataset whose sibling is wanted

    looked_for
        The query the sibling is looked for with

    candidates
        What that query found, the dataset itself excluded

    fixes
        The user's choices

    Returns
    -------
    :
        The fix, and the candidates in the experiment it is for. Or no fix, and every
        candidate.

        Or, as a message, why no one fix applies: a sibling looked for in several
        experiments can have a fix in more than one of them, and which to use is not
        something to guess.
    """
    model = entry.facet("model")
    if model is None:
        return None, candidates

    experiments = sorted(
        {
            *set_facets(looked_for).get("experiment", ()),
            *(
                experiment
                for candidate in candidates
                if (experiment := candidate.facet("experiment")) is not None
            ),
        }
    )
    found = {
        experiment: fix
        for experiment in experiments
        if (
            fix := fixes(
                SiblingFixKey(
                    project=entry.project,
                    model=model,
                    sibling_experiment=experiment,
                    experiment=entry.facet("experiment"),
                    variant_label=entry.facet("variant_label"),
                )
            )
        )
        is not None
    }
    if not found:
        return None, candidates

    if len(found) > 1:
        return (
            f"the sibling of {_describe_entry(entry)} is looked for in "
            f"{readable_list(experiments)}, and fixes choose a sibling in more than "
            f"one of them ({readable_list(list(found))}), so which applies is not "
            "clear. Narrow the sibling's query to one experiment."
        )

    ((experiment, fix),) = found.items()

    return fix, [
        candidate
        for candidate in candidates
        if candidate.facet("experiment") == experiment
    ]


def _lineage(
    entry: CatalogueEntry,
    lineage: Relation,
    query: QueryCanonical,
    ctx: _Context,
    subject: str,
) -> tuple[_Hop, ...] | NodeResultNotOk:
    """
    Resolve one dataset's related datasets

    Parameters
    ----------
    entry
        Dataset the relation hangs off

    lineage
        The relation to resolve

    query
        The effective query of the leaf the relation hangs off

    ctx
        What is being solved

    subject
        Role path being filled, used in the explanation

    Returns
    -------
    :
        One hop per related dataset, in the order the chain runs, or why they could not
        be found

    Raises
    ------
    TypeError
        `lineage` is not a relation this function knows
    """
    if isinstance(lineage, Ancestors):
        return _ancestor_lineage(entry, lineage, ctx, subject)

    if isinstance(lineage, Sibling):
        return _sibling_lineage(entry, lineage, query, ctx, subject)

    # Unreachable while every member of `Relation` has a branch above, which is why
    # the type checkers are told to allow it. It is here so that a relation added to
    # that union without a branch fails loudly instead of being walked as if it were
    # ancestry, which is the same bargain the node dispatches make.
    msg = (  # type: ignore[unreachable]
        f"Expected a relation, got {type(lineage).__name__}: {lineage!r}. "
        "Every member of `Relation` needs a branch here."
    )
    raise TypeError(msg)


def _lineage_paths(
    leaf: Leaf, lineage: Relation, role_prefix: str, hops: Sequence[_Hop]
) -> list[tuple[str, _Hop]]:
    """
    Work out the role path each hop of a lineage fills

    Parameters
    ----------
    leaf
        The leaf whose role the lineage hangs beneath

    lineage
        The relation which was followed, whose role names the last hop

    role_prefix
        Role path prefix the leaf sits under

    hops
        The hops, closest parent first, at least one

    Returns
    -------
    :
        Role path and hop, in chain order

        The last hop takes the lineage's own role, e.g. `control.tas`. The ones before
        it take `chain.<i>`, numbered from the leaf's dataset outwards, so `chain.0` is
        always its own parent however long the chain is.
    """

    def path(*parts: str) -> str:
        return ROLE_SEPARATOR.join((*parts, leaf.role))

    paths = [
        f"{role_prefix}{path('chain', str(index))}" for index in range(len(hops) - 1)
    ]
    paths.append(f"{role_prefix}{path(lineage.role)}")

    return list(zip(paths, hops, strict=True))


def _eval_lineage(
    leaf: Leaf,
    lineage: Relation,
    chosen: Sequence[CatalogueEntry],
    ctx: _Context,
    role_prefix: str,
) -> (
    tuple[dict[str, tuple[CatalogueEntry, ...]], list[Lineage], list[Explanation]]
    | NodeResultNotOk
):
    """
    Resolve the lineage of every dataset filling a leaf's role

    Parameters
    ----------
    leaf
        The leaf whose role is being filled

    lineage
        Its lineage, which its caller has established it has

    chosen
        The datasets filling its role, at least one

    ctx
        What is being solved

    role_prefix
        Role path prefix the leaf sits under

    Returns
    -------
    :
        The role paths the lineages fill, the lineages themselves, and one explanation
        per resolved dataset

        Or why a lineage could not be resolved. **One dataset without a chain fails the
        whole leaf**, which matters under
        [Cardinality.ALL][esmporium.requirements.Cardinality]: an analysis whose subject
        is the spread across every variant wants every variant traced back, and
        quietly computing the spread over the ones which happened to have a parent
        recorded would answer a different question.
    """
    roles: dict[str, tuple[CatalogueEntry, ...]] = {}
    lineages: list[Lineage] = []
    parts: list[Explanation] = []
    query = effective_query(leaf, ctx.requirement.where)
    for entry in chosen:
        hops = _lineage(entry, lineage, query, ctx, f"{role_prefix}{leaf.role}")
        if isinstance(hops, NodeResultNotOk):
            return hops

        lineages.append(
            Lineage(
                members=(entry, *(hop.parent for hop in hops)),
                end_role=lineage.role,
                kind=lineage.kind,
                branch_points=(
                    tuple(hop.branch_points or () for hop in hops)
                    if ctx.needs_time_info
                    else None
                ),
            )
        )
        for member_path, hop in _lineage_paths(leaf, lineage, role_prefix, hops):
            roles[member_path] = (*roles.get(member_path, ()), hop.parent)
            described = _describe_entry(hop.parent)
            parts.append(
                Explanation(
                    member_path,
                    ExplanationStatusOk.SATISFIED,
                    f"{described} -- {hop.provenance}" if hop.provenance else described,
                )
            )

    return roles, lineages, parts


def _in_group(entry: CatalogueEntry, ctx: _Context) -> bool:
    return all(entry.facet(facet) == value for facet, value in ctx.group.items())


def _constraint_view(
    result: NodeResultOk, role_prefix: str, leaf: str | None = None
) -> ConstraintView:
    """
    Get what a constraint attached at a prefix can see

    Parameters
    ----------
    result
        What the node below it resolved to

    role_prefix
        Prefix of the part of the tree being checked

    leaf
        Role of the leaf the constraint is attached to, if it is attached to one

    Returns
    -------
    :
        The view, with role names relative to `role_prefix`
    """
    return ConstraintView(
        prefix=role_prefix,
        roles={
            path.removeprefix(role_prefix): entries
            for path, entries in result.roles.items()
            if path.startswith(role_prefix)
        },
        lineages={
            path.removeprefix(role_prefix): chains
            for path, chains in result.lineages.items()
            if path.startswith(role_prefix)
        },
        leaf=leaf,
    )


def _evaluate_constraints(  # noqa: PLR0913 - the view's parts, and what is judged
    constraints: Sequence[AnyConstraint],
    result: NodeResultOk,
    ctx: _Context,
    subject: str,
    role_prefix: str,
    leaf: str | None = None,
) -> NodeResult:
    """
    Run the constraints attached to a node against what it resolved to

    Every constraint is run in order, and the first which fails ends it.
    This is unlike [_eval_all_of][(m)._eval_all_of],
    which evaluates every child
    so that the explanation says everything wrong with a group,
    because a failed check means the datasets the later checks would judge
    are not the ones which will be used.

    A constraint which cannot answer **says so as an outcome** and is reported under
    its own status: the facts it needs are not recorded yet
    ([NEEDS_ENRICHMENT][(m).ExplanationStatusNotOk]), or the requirement is one we have
    not built ([MISSING_FEATURE_PLEASE_RAISE_ISSUE][(m).ExplanationStatusNotOk]).

    Parameters
    ----------
    constraints
        The constraints attached at this node, in the order they were given

    result
        What the node resolved to, which is what they judge

    ctx
        What is being solved

    subject
        What is being judged, used in the explanation

    role_prefix
        Prefix of the part of the tree being checked

    leaf
        Role of the leaf they are attached to, relative to `role_prefix`, or `None`
        for a scope or the requirement. See
        [ConstraintView.leaf][esmporium.requirements.ConstraintView.leaf].

    Returns
    -------
    :
        `result`, with the notes of any degraded or commented pass added, or why a
        constraint was not met
    """
    view = _constraint_view(result, role_prefix, leaf)
    notes = list(result.notes)
    degraded: list[Explanation] = []

    for constraint in constraints:
        name = type(constraint).__name__
        try:
            outcome = constraint.evaluate(view, ctx.catalogue)
        except ConstraintNotEvaluableError as exc:
            outcome = Fail(f"could not be evaluated: {exc}")

        not_ok = _not_ok_status(outcome)
        if not_ok is not None:
            return NodeResultNotOk(
                not_ok,
                Explanation(
                    subject,
                    not_ok,
                    f"{name}: {outcome.message}",
                    parts=(result.explanation, *degraded),
                ),
                enrich_by_id_inputs=(
                    outcome.inputs if isinstance(outcome, NeedsEnrichment) else ()
                ),
            )

        if isinstance(outcome, Degraded):
            notes.append(f"{subject}: {name}: {outcome.message}")
            degraded.append(
                Explanation(name, ExplanationStatusOk.DEGRADED, outcome.message)
            )

        # A pass which has something to say, e.g. what it assumed, is a note and not a
        # line in the explanation: nothing about the node is less than ideal.
        if isinstance(outcome, Pass) and outcome.message:
            notes.append(f"{subject}: {name}: {outcome.message}")

    if not degraded and len(notes) == len(result.notes):
        return result

    # The degraded lines hang off the explanation of the thing they judged, rather than
    # that explanation being nested under a new one of its own. Both would carry the
    # same information; this way the tree does not gain a level, and the complaint about
    # a dataset reads directly underneath it.
    return NodeResultOk(
        result.roles,
        replace(result.explanation, parts=(*result.explanation.parts, *degraded)),
        lineages=result.lineages,
        notes=tuple(notes),
    )


def _not_ok_status(outcome: object) -> ExplanationStatusNotOk | None:
    """
    Get the status an outcome which is not ok reports under

    One place, so that an outcome added to
    [Outcome][esmporium.requirements.Outcome] without a status here fails loudly at
    the point it is returned rather than being read as `Pass`.

    Parameters
    ----------
    outcome
        What a constraint answered

    Returns
    -------
    :
        The status, or `None` for an outcome which does not stop the node being
        satisfied -- which is
        [Pass][esmporium.requirements.Pass] and
        [Degraded][esmporium.requirements.Degraded]

    Raises
    ------
    TypeError
        `outcome` is not an outcome this knows
    """
    if isinstance(outcome, Fail):
        return ExplanationStatusNotOk.UNSATISFIED

    if isinstance(outcome, NeedsEnrichment):
        return ExplanationStatusNotOk.NEEDS_ENRICHMENT

    if isinstance(outcome, MissingFeature):
        return ExplanationStatusNotOk.MISSING_FEATURE_PLEASE_RAISE_ISSUE

    if isinstance(outcome, (Pass, Degraded)):
        return None

    # The same bargain the node dispatches make: a member added to the union without a
    # branch here fails loudly instead of being quietly treated as having passed.
    msg = (
        f"Expected an outcome, got {type(outcome).__name__}: {outcome!r}. "
        "Every member of `Outcome` needs a branch here."
    )
    raise TypeError(msg)


def _eval_leaf(leaf: Leaf, ctx: _Context, role_prefix: str) -> NodeResult:
    path = f"{role_prefix}{leaf.role}"
    query = effective_query(leaf, ctx.requirement.where)

    # The candidates were found once, before any group was evaluated; a group is a
    # filter applied to them here rather than part of the question asked for them.
    found = ctx.found[_lookup_key(leaf, ctx.requirement)]
    candidates = [entry for entry in found if _in_group(entry, ctx)]
    unsettled = [
        each
        for each in found.ambiguous
        if any(_in_group(version, ctx) for version in each.versions)
    ]
    if unsettled:
        return NodeResultNotOk(
            ExplanationStatusNotOk.AMBIGUOUS,
            Explanation(
                path,
                ExplanationStatusNotOk.AMBIGUOUS,
                _ambiguous_versions_message(unsettled),
            ),
        )

    if not candidates:
        return NodeResultNotOk(
            ExplanationStatusNotOk.UNSATISFIED,
            Explanation(
                path,
                ExplanationStatusNotOk.UNSATISFIED,
                f"no dataset matches {describe_query(query)} "
                f"for {_describe_group(ctx.group)}",
            ),
        )

    chosen = _choose(
        candidates, ctx, path, ctx.requirement.cardinality, leaf.constraints
    )
    if isinstance(chosen, NodeResultNotOk):
        return chosen

    described = ", ".join(_describe_entry(entry) for entry in chosen)
    if leaf.lineage is None:
        filled = NodeResultOk(
            {path: chosen},
            Explanation(path, ExplanationStatusOk.SATISFIED, described),
        )
    else:
        resolved = _eval_lineage(leaf, leaf.lineage, chosen, ctx, role_prefix)
        if isinstance(resolved, NodeResultNotOk):
            return resolved

        lineage_roles, lineages, parts = resolved
        filled = NodeResultOk(
            {path: chosen, **lineage_roles},
            Explanation(
                path,
                ExplanationStatusOk.SATISFIED,
                described,
                parts=tuple(parts),
            ),
            lineages={path: tuple(lineages)},
        )

    # After the lineage, because a leaf's checks see the chain as well as the dataset:
    # "the control covers this run" is a fact about both ends of it. The view holds only
    # what this leaf filled -- its own role and the roles its lineage named -- which is
    # what makes a failure here local to this leaf.
    return _evaluate_constraints(
        leaf.constraints, filled, ctx, path, role_prefix, leaf.role
    )


def _distinguishing_facets(alternatives: Sequence[Node]) -> list[str]:
    """
    Name each of several alternatives by the facets which tell it apart from the others

    For alternatives which fill the same roles, and so would get the same label: what
    separates them is in their queries, e.g. daily data or monthly.

    Parameters
    ----------
    alternatives
        The alternatives, which fill the same roles

    Returns
    -------
    :
        For each alternative, every facet its leaves set to a value the same role does
        not have in all of the others, as `facet=value`, deduplicated and sorted, or
        an empty string if nothing in their queries differs
    """
    facets_by_role = [
        {
            f"{role_prefix}{each_leaf.role}": set_facets(each_leaf.query)
            for role_prefix, each_leaf in walk_leaves(alternative)
        }
        for alternative in alternatives
    ]

    names = []
    for mine in facets_by_role:
        differing: set[str] = set()
        for role, facets in mine.items():
            for facet, values in facets.items():
                if any(
                    other.get(role, {}).get(facet) != values for other in facets_by_role
                ):
                    differing.add(f"{facet}={'|'.join(values)}")

        names.append(", ".join(sorted(differing)))

    return names


def _alternative_names(node: AnyOf) -> tuple[str, ...]:
    """
    Name each alternative of an `any_of`, so that a reader can tell them apart

    An alternative is named by its label, i.e. the roles below it. Alternatives which
    would share a label -- the same roles, asked for differently -- are named by
    what differs in their queries instead, e.g. `reporting_interval=day` and
    `reporting_interval=mon`, because that is what a reader needs to know.

    Parameters
    ----------
    node
        The `any_of`

    Returns
    -------
    :
        One name per alternative, in order

        A name falls back to the label when the alternatives sharing it differ in
        nothing but their lineage or checks, which is legitimate (a strict check
        first, a looser one second) but has no facet to name it by.
    """
    labels = [_label(child) for child in node.children]
    names = list(labels)
    for label in set(labels):
        sharing = [index for index, each in enumerate(labels) if each == label]
        if len(sharing) == 1:
            continue

        distinguished = _distinguishing_facets([node.children[i] for i in sharing])
        for index, name in zip(sharing, distinguished, strict=True):
            if name:
                names[index] = name

    return tuple(names)


def _joined_alternatives(node: AnyOf) -> str:
    """
    Get an `any_of`'s alternatives, named and joined with `|`

    An alternative named by the several roles of an `all_of` is bracketed, so that
    what is one alternative reads as one: `(rlut & rsdt & rsut) | rtmt` rather than
    `rlut & rsdt & rsut | rtmt`, which asks the reader to know which of `&` and `|`
    binds tighter. Only here, where alternatives sit side by side; a name on its own,
    as in "used uas & vas", needs no brackets.

    Parameters
    ----------
    node
        The `any_of`

    Returns
    -------
    :
        The alternatives, e.g. `sfcWind | (uas & vas)`
    """
    joined = []
    for child, name in zip(node.children, _alternative_names(node), strict=True):
        several_roles = isinstance(child, AllOf) and len(child.children) > 1
        named_by_roles = name == _label(child)
        joined.append(f"({name})" if several_roles and named_by_roles else name)

    return " | ".join(joined)


def _label(node: Node) -> str:
    """
    Name a node in a way which says which node it is

    Parameters
    ----------
    node
        Node to name

    Returns
    -------
    :
        The name, built from the roles below it

    Raises
    ------
    TypeError
        `node` is not a node
    """
    if isinstance(node, Leaf):
        return node.role

    if isinstance(node, AllOf):
        return " & ".join(_label(child) for child in node.children)

    if isinstance(node, AnyOf):
        # Bracketed, so that one inside an `all_of` reads unambiguously:
        # `tas & ((rlut & rsdt & rsut) | rtmt)`.
        return f"({_joined_alternatives(node)})"

    if isinstance(node, OptionalNode):
        # Bracketed for the same reason, so that it is clear how much is optional:
        # `optional(rlut & rsdt)` rather than `optional rlut & rsdt`.
        return f"optional({_label(node.child)})"

    if isinstance(node, Scope):
        # Its name, which is what it was given to say: `optional(abrupt2x)` rather
        # than the roles inside it, which every scope of the same shape shares.
        return node.name

    raise NotANodeError(node)


# Concatenating rather than replacing. Two used parts of a tree never share a role:
# `all_of` refuses it, and the alternatives of an `any_of`, which may repeat one, are
# never used together. Should that ever stop being true, a role holding too many
# datasets is a much easier way to find out than half of it silently dropped.
def _merge(results: Sequence[NodeResultOk], explanation: Explanation) -> NodeResultOk:
    roles: dict[str, tuple[CatalogueEntry, ...]] = {}
    lineages: dict[str, tuple[Lineage, ...]] = {}
    notes: list[str] = []
    for result in results:
        for role, entries in result.roles.items():
            roles[role] = (*roles.get(role, ()), *entries)

        for role, chains in result.lineages.items():
            lineages[role] = (*lineages.get(role, ()), *chains)

        notes.extend(result.notes)

    return NodeResultOk(roles, explanation, lineages=lineages, notes=tuple(notes))


def _worst(results: Sequence[NodeResultNotOk]) -> ExplanationStatusNotOk:
    return min((result.status for result in results), key=_STATUS_PRIORITY.__getitem__)


def _eval_all_of(node: AllOf, ctx: _Context, role_prefix: str) -> NodeResult:
    # Every child is evaluated, even once one has failed, so that the explanation says
    # everything that is wrong with the group rather than the first thing.
    results = [_eval_tree(child, ctx, role_prefix) for child in node.children]
    explanations = tuple(result.explanation for result in results)
    label = f"all_of({_label(node)})"

    failures = [result for result in results if isinstance(result, NodeResultNotOk)]
    if failures:
        status = _worst(failures)

        # Every failure's inputs, not just those of the one whose status won: a group
        # which is unsatisfied *and* needs enrichment still has datasets worth
        # enriching, and the next solve is the one which will say whether they help.
        return NodeResultNotOk(
            status,
            Explanation(label, status, parts=explanations),
            enrich_by_id_inputs=tuple(
                each for failure in failures for each in failure.enrich_by_id_inputs
            ),
            find_parents_by_id_inputs=tuple(
                each
                for failure in failures
                for each in failure.find_parents_by_id_inputs
            ),
        )

    # Everything left is `NodeResultOk`,
    # because `failures` returned above if anything was not.
    # The filter is for the type checkers, which cannot see that:
    # passing `results` straight through is a
    # `list[NodeResultOk | NodeResultNotOk]`
    # where `_merge` takes a `Sequence[NodeResultOk]`,
    # and both mypy and ty reject it.
    return _merge(
        [result for result in results if isinstance(result, NodeResultOk)],
        Explanation(label, ExplanationStatusOk.SATISFIED, parts=explanations),
    )


def _why(explanation: Explanation) -> str:
    """
    Get the first reason given anywhere in an explanation which is not ok

    Parameters
    ----------
    explanation
        Explanation of something which was not satisfied

    Returns
    -------
    :
        `subject: message` of the first explanation, depth first, which is not ok and
        says why, or the top-level status if none does
    """
    if isinstance(explanation.status, ExplanationStatusNotOk) and explanation.message:
        return f"{explanation.subject}: {explanation.message}"

    for part in explanation.parts:
        if isinstance(part.status, ExplanationStatusNotOk):
            return _why(part)

    if isinstance(explanation.status, ExplanationStatusNotOk):
        return f"{explanation.subject} {_STATUS_PHRASES[explanation.status]}"

    return str(explanation.status.value)


def _failure_inputs(
    failures: Sequence[NodeResultNotOk],
) -> tuple[tuple[EnrichmentInput, ...], tuple[int, ...]]:
    """
    Get every failure's enrichment and find-parents inputs, in order

    Parameters
    ----------
    failures
        The failures

    Returns
    -------
    :
        Their enrichment inputs, then their find-parents inputs
    """
    return (
        tuple(each for failure in failures for each in failure.enrich_by_id_inputs),
        tuple(
            each for failure in failures for each in failure.find_parents_by_id_inputs
        ),
    )


def _eval_any_of(node: AnyOf, ctx: _Context, role_prefix: str) -> NodeResult:
    names = _alternative_names(node)
    label = f"any_of({_joined_alternatives(node)})"
    total = len(names)
    tried: list[NodeResultNotOk] = []

    def ranked(index: int) -> str:
        return f"{names[index]} (alternative {index + 1} of {total})"

    # In order, stopping at the first which is not plainly unsatisfied. Unlike
    # `_eval_all_of`, the later children are deliberately not evaluated: they are not
    # used, so what is wrong with them is not what is wrong with the group.
    for index, child in enumerate(node.children):
        result = _eval_tree(child, ctx, role_prefix)
        explanations = (*(each.explanation for each in tried), result.explanation)

        if isinstance(result, NodeResultOk):
            notes = result.notes
            if index > 0:
                # The alternatives passed over are named as well as the one used,
                # because "why not my first choice?" is what a reader will ask.
                notes = (
                    f"{label}: used {ranked(index)}; "
                    f"{', '.join(names[:index])} unsatisfied",
                    *notes,
                )

            return replace(
                result,
                explanation=Explanation(
                    label,
                    ExplanationStatusOk.SATISFIED,
                    f"used {ranked(index)}",
                    parts=explanations,
                ),
                notes=notes,
            )

        tried.append(result)

        # Ambiguous, or not answered yet: the next alternative might well be
        # satisfied, but using it would be reading "we could not tell" as "no".
        if result.status is not ExplanationStatusNotOk.UNSATISFIED:
            enrich_inputs, find_parents_inputs = _failure_inputs(tried)
            message = f"{ranked(index)} {_STATUS_PHRASES[result.status]}"
            untried = names[index + 1 :]
            if untried:
                were = "was" if len(untried) == 1 else "were"
                message = f"{message}, so {', '.join(untried)} {were} not tried"

            return NodeResultNotOk(
                result.status,
                Explanation(label, result.status, message, parts=explanations),
                enrich_by_id_inputs=enrich_inputs,
                find_parents_by_id_inputs=find_parents_inputs,
            )

    enrich_inputs, find_parents_inputs = _failure_inputs(tried)

    return NodeResultNotOk(
        ExplanationStatusNotOk.UNSATISFIED,
        Explanation(
            label,
            ExplanationStatusNotOk.UNSATISFIED,
            f"none of {', '.join(names)} is satisfied",
            parts=tuple(each.explanation for each in tried),
        ),
        enrich_by_id_inputs=enrich_inputs,
        find_parents_by_id_inputs=find_parents_inputs,
    )


def _eval_optional(node: OptionalNode, ctx: _Context, role_prefix: str) -> NodeResult:
    result = _eval_tree(node.child, ctx, role_prefix)

    # Only a plain "no" makes the part absent. Ambiguous, or not answered yet, goes up
    # as it is, so that it is settled rather than quietly dropped.
    if (
        not isinstance(result, NodeResultNotOk)
        or result.status is not ExplanationStatusNotOk.UNSATISFIED
    ):
        return result

    label = _label(node)

    return NodeResultOk(
        {},
        Explanation(label, ExplanationStatusOk.ABSENT, parts=(result.explanation,)),
        notes=(f"{label} absent: {_why(result.explanation)}",),
    )


def _eval_scope(node: Scope, ctx: _Context, role_prefix: str) -> NodeResult:
    path = f"{role_prefix}{node.name}"
    inner_prefix = f"{path}{ROLE_SEPARATOR}"
    result = _eval_tree(node.child, ctx, inner_prefix)
    if isinstance(result, NodeResultNotOk):
        return replace(
            result,
            explanation=Explanation(path, result.status, parts=(result.explanation,)),
        )

    scoped = replace(
        result,
        explanation=Explanation(
            path, ExplanationStatusOk.SATISFIED, parts=(result.explanation,)
        ),
    )

    # After the child, because a scope's checks compare what it chose. The view holds
    # only the roles inside this scope, named relative to it, which is what makes a
    # failure here local to the scope: an `optional` around it drops the whole part.
    checked = _evaluate_constraints(node.constraints, scoped, ctx, path, inner_prefix)
    if isinstance(checked, NodeResultNotOk):
        # The failed check's line already names the scope, so the scope's own line
        # beneath it would say the same thing twice; what was inside it goes there.
        explanation = checked.explanation
        return replace(
            checked,
            explanation=replace(
                explanation,
                parts=(*scoped.explanation.parts, *explanation.parts[1:]),
            ),
        )

    return checked


def _eval_tree(node: Node, ctx: _Context, role_prefix: str) -> NodeResult:
    if isinstance(node, Leaf):
        return _eval_leaf(node, ctx, role_prefix)

    if isinstance(node, AllOf):
        return _eval_all_of(node, ctx, role_prefix)

    if isinstance(node, AnyOf):
        return _eval_any_of(node, ctx, role_prefix)

    if isinstance(node, OptionalNode):
        return _eval_optional(node, ctx, role_prefix)

    if isinstance(node, Scope):
        return _eval_scope(node, ctx, role_prefix)

    raise NotANodeError(node)


def group_facets(requirement: Requirement) -> tuple[str, ...]:
    """
    Get the facets a group is keyed on, in the order the key uses

    The modelled facets first, then the escape-hatch ones, so that reading a group key
    does not depend on how the two happen to sort against each other.

    Parameters
    ----------
    requirement
        Requirement being solved

    Returns
    -------
    :
        [Requirement.group_by][esmporium.requirements.Requirement.group_by] followed by
        [group_by_other_terms][esmporium.requirements.Requirement.group_by_other_terms]
    """
    return (*requirement.group_by, *requirement.group_by_other_terms)


def facets_read(
    requirement: Requirement,
    sibling_matchers: Mapping[str, SiblingMatcher] = SIBLING_MATCHERS_BY_PROJECT,
) -> frozenset[str]:
    """
    Get every facet a solve of this requirement will ask an entry about

    What [needs_facets][esmporium.requirements.Catalogue.find] wants: name these and a
    catalogue can leave everything else unread, which for
    [esmporium.db.DatabaseCatalogue][] means not opening the stored search documents at
    all.

    Parameters
    ----------
    requirement
        Requirement being solved

    sibling_matchers
        The rules which will choose any sibling, whose facets are read on every
        candidate. See [solve][(m).solve].

    Returns
    -------
    :
        The facet names, under the spelling the requirement used

        Facets we model under their canonical names, and the escape-hatch ones exactly
        as they were written, which is how a catalogue holds the two and so how it has
        to be asked for them.

    Examples
    --------
    >>> from esmporium.query import Query
    >>> from esmporium.requirements import leaf, requirement
    >>> req = requirement(
    ...     name="one",
    ...     tree=leaf(Query(variable="tas"), "tas"),
    ...     group_by=("model",),
    ...     prefer={"grid_label": ("gn",)},
    ... )
    >>> sorted(facets_read(req))
    ['grid_label', 'model', 'variable']

    The escape hatches come too, spelled as they were given:

    >>> req = requirement(
    ...     name="two",
    ...     tree=leaf(Query(variable="tas"), "tas"),
    ...     group_by=("model",),
    ...     group_by_other_terms=("cordex-cmip6:driving_source_id",),
    ... )
    >>> sorted(facets_read(req))
    ['cordex-cmip6:driving_source_id', 'model', 'variable']

    So does the experiment a lineage walks back to, because each parent is matched
    against it:

    >>> from esmporium.requirements import Ancestors
    >>> req = requirement(
    ...     name="three",
    ...     tree=leaf(Query(variable="tas"), "tas").with_lineage(
    ...         Ancestors(until=Query(experiment="piControl"), role="control")
    ...     ),
    ...     group_by=("model",),
    ... )
    >>> sorted(facets_read(req))
    ['experiment', 'model', 'variable']

    And a sibling's query, with every facet the rules choosing a sibling compare,
    because those are read on the dataset and on each candidate:

    >>> from esmporium.requirements import Sibling
    >>> req = requirement(
    ...     name="four",
    ...     tree=leaf(Query(variable="rlut"), "rlut").with_lineage(
    ...         Sibling(query=Query(experiment="piClim-control"), role="control")
    ...     ),
    ...     group_by=("model",),
    ... )
    >>> sorted(facets_read(req))  # doctest: +NORMALIZE_WHITESPACE
    ['experiment', 'grid_label', 'institution', 'model', 'processing_id', 'project',
     'reporting_interval', 'variable', 'variant_label']
    """
    named = {
        *group_facets(requirement),
        *requirement.prefer,
        *requirement.prefer_other_terms,
    }
    # The leaves' own facets as well, although a lookup matches on those whatever it is
    # told. Naming them costs nothing and means this is simply "every facet this
    # requirement mentions", which is a great deal easier to check than a rule about
    # which of them a catalogue works out for itself.
    for _, each_leaf in walk_leaves(requirement.tree):
        named |= set_facets(effective_query(each_leaf, requirement.where)).keys()

        # A lineage's `until` is matched against each parent, so a parent which was
        # not built to answer for those facets cannot answer the question which
        # decides whether the walk has finished.
        if isinstance(each_leaf.lineage, Ancestors):
            named |= set_facets(each_leaf.lineage.until).keys()

        # A sibling is chosen by comparing facets of the dataset and each candidate,
        # whichever project's rule ends up doing it, so every rule's facets are read.
        # A fix is looked up by the dataset's model, experiment and variant, and the
        # experiment of each candidate, whether or not any fix was given.
        if isinstance(each_leaf.lineage, Sibling):
            named |= set_facets(each_leaf.lineage.query).keys()
            named |= SIBLING_FIX_FACETS
            for matcher in (*sibling_matchers.values(), DEFAULT_SIBLING_MATCHER):
                named |= matcher.facets_read

    return frozenset(named)


LookupKey = tuple[
    tuple[tuple[str, tuple[str, ...]], ...],
    tuple[tuple[str, tuple[str, ...]], ...],
    bool,
]
"""
What decides a lookup's answer: the modelled facets asked, the literal ones, and
`allow_retracted`

The version pins and `one_version_only` decide it too, and are left out because they
are the same for every lookup of one solve.

The two groups of facets are kept apart rather than flattened because a facet we model
and the same name in `other_terms` are different questions -- see the note above
[Catalogue][esmporium.requirements.Catalogue] -- so two leaves asking them must not
share an answer.
"""


def time_info_read(requirement: Requirement) -> bool:
    """
    Determine whether a solve of this requirement reads what is recorded about time

    Parameters
    ----------
    requirement
        Requirement being solved

    Returns
    -------
    :
        `True` if any constraint on it, on one of its scopes or on one of its leaves
        [reads_time_info][esmporium.requirements.reads_time_info], in which case every
        lookup of the solve loads entries' time ranges and lineages' branch points
    """
    constraints = [*requirement.constraints, *walk_constraints(requirement.tree)]

    return any(reads_time_info(constraint) for constraint in constraints)


def _lookup_key(leaf: Leaf, requirement: Requirement) -> LookupKey:
    """
    Get what decides the answer to a leaf's lookup

    Parameters
    ----------
    leaf
        The leaf

    requirement
        Requirement being solved

    Returns
    -------
    :
        The key, the same for every leaf which asks the same question

    Raises
    ------
    ClashingFacetsError
        The leaf's effective query sets the same facet in more than one place
    """
    return _query_lookup_key(
        effective_query(leaf, requirement.where), requirement.allow_retracted
    )


def _query_lookup_key(query: QueryCanonical, allow_retracted: bool) -> LookupKey:
    """
    Get what decides the answer to a lookup of one query

    Parameters
    ----------
    query
        The query asked

    allow_retracted
        Whether retracted versions count

    Returns
    -------
    :
        The key

    Raises
    ------
    ClashingFacetsError
        `query` sets the same facet in more than one place
    """
    asked = asked_facets(query)

    return (
        tuple(sorted(asked.modelled.items())),
        tuple(sorted(asked.literal.items())),
        allow_retracted,
    )


def _candidates_by_lookup(
    requirement: Requirement,
    catalogue: Catalogue,
    sibling_matchers: Mapping[str, SiblingMatcher] = SIBLING_MATCHERS_BY_PROJECT,
    version_pins: Mapping[int, str] | None = None,
) -> dict[LookupKey, FoundDatasets]:
    """
    Ask the catalogue once per distinct question

    A leaf's candidates do not depend on the group: the group is a filter applied to
    them afterwards, in [_in_group][(m)._in_group]. So the lookup a leaf needs is the
    same in every group, and one requirement needs one lookup per distinct question
    rather than one per leaf per group.

    Parameters
    ----------
    requirement
        Requirement being solved

    catalogue
        Datasets available

    sibling_matchers
        The rules which will choose any sibling, so that their facets are loaded

    version_pins
        Dataset ID -> its pinned version, as resolved from the requirement's pins

    Returns
    -------
    :
        Each distinct question (see [_lookup_key][(m)._lookup_key]) -> the datasets
        it matches, before grouping

        A sibling's query is one of the questions, because which dataset needs a
        sibling is only known per group but what the sibling could be is not.

        Two leaves asking the same question share one answer, and so one lookup.
        Keyed by the question rather than the role path, because two alternatives of
        an `any_of` may fill one role with different questions.

    Raises
    ------
    ClashingFacetsError
        A leaf's effective query sets the same facet in more than one place
    """
    needs = facets_read(requirement, sibling_matchers)
    needs_time_info = time_info_read(requirement)

    questions: list[QueryCanonical] = []
    for _, each_leaf in walk_leaves(requirement.tree):
        query = effective_query(each_leaf, requirement.where)
        questions.append(query)
        if isinstance(each_leaf.lineage, Sibling):
            questions.append(sibling_query(query, each_leaf.lineage))

    answers: dict[LookupKey, FoundDatasets] = {}
    for query in questions:
        key = _query_lookup_key(query, requirement.allow_retracted)
        if key not in answers:
            answers[key] = catalogue.find(
                query,
                allow_retracted=requirement.allow_retracted,
                version_pins=version_pins,
                one_version_only=requirement.one_version_only,
                needs_facets=needs,
                needs_time_info=needs_time_info,
            )

    return answers


def _unanswerable_facets(
    facets: Iterable[str], candidates: Sequence[CatalogueEntry]
) -> list[str]:
    """
    Get the modelled facets not one of the candidates can answer for

    Parameters
    ----------
    facets
        The facets to check, i.e. the modelled ones a requirement named

    candidates
        The datasets in hand, at least one

    Returns
    -------
    :
        Those of `facets` which no candidate knows, in the order given
    """
    answerable: set[str] = set()
    for entry in candidates:
        answerable |= entry.modelled_facets()

    return [facet for facet in facets if facet not in answerable]


def _check_project_facets_are_shared(
    facets: Iterable[str], candidates: Sequence[CatalogueEntry], field_name: str
) -> None:
    """
    Check that any project-specific facet is answerable by every candidate

    Returns nothing: this is here to raise. Called after
    [_unanswerable_facets][(m)._unanswerable_facets], so a facet no candidate knows has
    already been reported as the clearer problem and what is left is the genuinely
    mixed case.

    Parameters
    ----------
    facets
        The facets to check, i.e. the modelled ones a requirement named

    candidates
        The datasets in hand, at least one

    field_name
        Field the facets were set on, for the message, e.g. `"group_by"`

    Raises
    ------
    MixedProjectFacetError
        A project-specific facet is answerable by some candidates and not others
    """
    # Nothing to do for the overwhelmingly common case, and no pass over the candidates
    # for it either: most requirements group and rank on canonical facets only.
    named = [facet for facet in facets if facet in project_specific_facet_names()]
    if not named:
        return

    for facet in named:
        knowing = sum(1 for entry in candidates if facet in entry.modelled_facets())
        if knowing != len(candidates):
            raise MixedProjectFacetError([facet], field_name, knowing, len(candidates))


# A note for developers: grouping never looks at `entry.project`,
# and neither does [_in_group][(m)._in_group].
# Mixing projects is instead caught by what the candidates can answer:
# `group_by=("product",)` over CMIP5 and CMIP6 raises
# [MixedProjectFacetError][(m).MixedProjectFacetError],
# because only the CMIP5 candidates record `product`
# (see the note above that class for why the test is
# what the candidates answer rather than which projects they come from).
# `group_by=("project", "product")` is the way through,
# and costs nothing because `project` is a column.
def _group_values(
    requirement: Requirement, found: Mapping[LookupKey, FoundDatasets]
) -> list[tuple[str | None, ...]]:
    """
    Discover the groups, as the group facets' values every leaf's candidates take

    Parameters
    ----------
    requirement
        Requirement being solved

    found
        Each distinct question -> its candidates, as
        [_candidates_by_lookup][(m)._candidates_by_lookup] built them

    Returns
    -------
    :
        One tuple of group facet values per group, in a stable order

        Empty when no leaf matched anything, in which case there is nothing to group
        and [SolveResult.explain][(m).SolveResult.explain] says so rather than this
        complaining about the facets.

    Raises
    ------
    UngroupableFacetError
        No candidate can answer for one of `requirement.group_by`

    MixedProjectFacetError
        Only some candidates can answer for a project-specific facet in
        `requirement.group_by`
    """
    facets = group_facets(requirement)

    # One leaf's candidates at a time, duplicates included: a dataset which matches two
    # leaves is counted once per leaf. That is what the counts in
    # [UngroupableFacetError][(m).UngroupableFacetError] and
    # [_check_project_facets_are_shared][(m)._check_project_facets_are_shared] are
    # counts of, so collapsing them here would change what those say.
    candidates: list[CatalogueEntry] = []
    for _, leaf in walk_leaves(requirement.tree):
        answer = found[_lookup_key(leaf, requirement)]
        candidates.extend(answer)
        # A dataset whose versions were not settled still makes its group, where it
        # is reported as ambiguous rather than vanishing.
        candidates.extend(each.versions[0] for each in answer.ambiguous)

    if not candidates:
        return []

    unanswerable = _unanswerable_facets(requirement.group_by, candidates)
    if unanswerable:
        raise UngroupableFacetError(unanswerable, len(candidates))

    # Not raised when `project` is one of the group facets: each group then holds a
    # single project, so a facet only that project has is answerable throughout it and
    # the `None` group for the others is the group for those projects, which is
    # legible rather than accidental.
    if "project" not in requirement.group_by:
        _check_project_facets_are_shared(requirement.group_by, candidates, "group_by")

    values = {tuple(entry.facet(facet) for facet in facets) for entry in candidates}

    # Sorted so that the groups, and so the explanations, come out in the same order
    # every time.
    return sorted(
        values, key=lambda group: tuple("" if v is None else v for v in group)
    )


class TwoPinsForOneDatasetError(ValueError):
    """
    Raised when two of a requirement's version pins resolve to one dataset
    """

    def __init__(self, dataset_id: int, pins: Sequence[VersionPin]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        dataset_id
            The dataset

        pins
            The pins naming it
        """
        self.dataset_id = dataset_id
        self.pins = tuple(pins)
        named = readable_list(
            [f"{pin.dataset.describe()} at {pin.version}" for pin in self.pins],
            quote=False,
        )
        super().__init__(
            f"Dataset #{dataset_id} is pinned more than once ({named}); a dataset has "
            "one pinned version."
        )


def _resolved_pins(requirement: Requirement, catalogue: Catalogue) -> dict[int, str]:
    """
    Resolve a requirement's version pins to dataset IDs, before anything is found

    Parameters
    ----------
    requirement
        Requirement being solved

    catalogue
        The catalogue the refs are resolved against

    Returns
    -------
    :
        Dataset ID -> its pinned version

    Raises
    ------
    DatasetRefNotFoundError
        A pin names no dataset, or several

    DatasetRefMismatchError
        A pin's ID names a dataset its filters do not

    TwoPinsForOneDatasetError
        Two pins resolve to one dataset
    """
    by_dataset: dict[int, list[VersionPin]] = {}
    for pin in requirement.version_pins:
        by_dataset.setdefault(catalogue.resolve(pin.dataset), []).append(pin)

    for dataset_id, pins in by_dataset.items():
        if len(pins) > 1:
            raise TwoPinsForOneDatasetError(dataset_id, pins)

    return {dataset_id: pins[0].version for dataset_id, pins in by_dataset.items()}


def _pin_notes(
    pins: Mapping[int, str],
    found: Mapping[LookupKey, FoundDatasets],
    satisfied: Mapping[GroupKey, Solution],
) -> tuple[str, ...]:
    """
    Say what became of the version pins, where it is worth saying

    Parameters
    ----------
    pins
        Dataset ID -> its pinned version

    found
        What every lookup found

    satisfied
        The satisfied groups, whose lineages may reach a pinned dataset as a parent

    Returns
    -------
    :
        One note per pin which matched nothing, per pin whose version could not be
        used, and per pinned dataset reached as a parent at another version
    """
    if not pins:
        return ()

    notes: list[str] = []
    unhonoured: dict[int, UnhonouredPin] = {}
    seen: set[int] = set()
    for answer in found.values():
        seen.update(dataset_key(entry) for entry in answer)
        seen.update(each.dataset_id for each in answer.ambiguous)
        for pin in answer.unhonoured_pins:
            unhonoured.setdefault(pin.dataset_id, pin)

    for dataset_id, pin in sorted(unhonoured.items()):
        notes.append(
            f"dataset #{dataset_id} is pinned to {pin.version}, which {pin.reason}, "
            "so it was not used. An index which keeps old versions (ESGF1 Solr) may "
            "hold it where one which keeps only the latest (STAC, for CMIP6) does not."
        )

    unused = sorted(set(pins) - seen - set(unhonoured))
    if unused:
        notes.append(
            "the version pins on "
            + readable_list([f"#{each}" for each in unused], quote=False)
            + " matched no dataset any leaf or sibling looked for, so they did nothing"
        )

    for solution in satisfied.values():
        for lineage in solution.lineages:
            if lineage.kind != "ancestors":
                continue
            for parent in lineage.members[1:]:
                pinned = pins.get(dataset_key(parent))
                if pinned is not None and pinned != parent.version:
                    notes.append(
                        f"dataset #{dataset_key(parent)} is pinned to {pinned}, and is "
                        f"also the parent of #{lineage.members[0].id}, where it is "
                        f"{parent.version}, the version its parent link records: "
                        "pins never reach parents"
                    )

    return tuple(dict.fromkeys(notes))


def _ambiguous_versions_message(unsettled: Sequence[AmbiguousVersions]) -> str:
    """
    Say which datasets have several versions left, and nothing to choose between them

    Parameters
    ----------
    unsettled
        The datasets

    Returns
    -------
    :
        One clause per dataset, naming its versions
    """
    return "; ".join(
        f"dataset #{each.dataset_id} has "
        + readable_list([entry.version for entry in each.versions])
        + " left, and the requirement asks for one version only "
        "(`one_version_only`), so nothing chooses between them. Pin one with "
        "`version_pins`"
        for each in unsettled
    )


def solve(
    requirement: Requirement,
    catalogue: Catalogue,
    *,
    sibling_matchers: Mapping[str, SiblingMatcher] = SIBLING_MATCHERS_BY_PROJECT,
    sibling_fixes: SiblingFixes = no_sibling_fixes,
) -> SolveResult:
    """
    Solve a requirement against a catalogue, group by group

    The catalogue is asked once per distinct question the requirement contains, before
    the first group is evaluated, and told which facets will be read
    ([facets_read][(m).facets_read]). Two things follow which a caller can see. One
    solve answers about a single state of the catalogue, so a search saving datasets
    while it runs is picked up by the next solve rather than part-way through this one.
    And the entries it hands back answer for the facets this requirement named; asking
    one about anything else raises
    [UnloadedFacetError][esmporium.requirements.UnloadedFacetError] rather than
    answering `None`, which would be indistinguishable from a dataset that records no
    value.

    Parameters
    ----------
    requirement
        What the analysis needs

    catalogue
        The datasets available

    sibling_matchers
        The rule choosing a [Sibling][esmporium.requirements.Sibling], per project.
        Defaults to the pre-built ones; pass a mapping of your own to replace one,
        e.g. `{**SIBLING_MATCHERS_BY_PROJECT, "CMIP6": my_matcher}`. See
        [esmporium.requirements.sibling_matching][].

    sibling_fixes
        Which sibling to use for the runs where you know better than the rule, e.g.
        `sibling_fixes_from_mapping({SiblingFixKey("CMIP6", "MIROC6",
        "piClim-control"): SiblingFix("r1i1p1f1", reason="...")})`. None by default.
        See [esmporium.requirements.sibling_fixes][].

    Returns
    -------
    :
        Every group which was discovered, sorted into satisfied, unsatisfied,
        ambiguous and couldn't-answer, each with an explanation

        A group in the fourth bucket is one we did not answer for rather than one we
        answered "no" about.
        [SolveResult.enrich_by_id_inputs][(m).SolveResult.enrich_by_id_inputs] is what
        clears the ones which are only waiting on facts nobody has recorded, and
        [SolveResult.find_parents_by_id_inputs][(m).SolveResult.find_parents_by_id_inputs]
        the ones waiting on a parent nobody has recorded.

    Raises
    ------
    UngroupableFacetError
        `group_by` names a facet no dataset can answer for, so no group can be formed.

    MixedProjectFacetError
        A project-specific facet in `group_by` or `prefer` is answerable by only some
        of the datasets found, i.e. they span more than one project.

        A `NotImplementedError`: see
        [MixedProjectFacetError][(m).MixedProjectFacetError] for the way through.

    UnrankableFacetError
        `prefer` names a facet no tied candidate can answer for.

    DatasetRefNotFoundError
        A version pin names no dataset, or several. Raised before anything is looked
        up.

    DatasetRefMismatchError
        A version pin's dataset ID names a dataset its filters do not

    TwoPinsForOneDatasetError
        Two version pins resolve to the same dataset
    """
    satisfied: dict[GroupKey, Solution] = {}
    # Keyed by every status there is, discovered from the enum rather than listed, so
    # that a status added to it cannot be dropped on the floor here.
    unsolved: dict[ExplanationStatusNotOk, dict[GroupKey, UnsolvedGroup]] = {
        status: {} for status in ExplanationStatusNotOk
    }

    pins = _resolved_pins(requirement, catalogue)
    needs = facets_read(requirement, sibling_matchers)
    found = _candidates_by_lookup(requirement, catalogue, sibling_matchers, pins)

    facets = group_facets(requirement)
    for group_values in _group_values(requirement, found):
        group_dict = dict(zip(facets, group_values, strict=True))
        key: GroupKey = tuple(group_dict.items())
        subject = _describe_group(group_dict)
        ctx = _Context(
            requirement=requirement,
            catalogue=catalogue,
            found=found,
            needs_facets=needs,
            needs_time_info=time_info_read(requirement),
            group=group_dict,
            sibling_matchers=sibling_matchers,
            sibling_fixes=sibling_fixes,
        )

        evaluated = _eval_tree(requirement.tree, ctx, role_prefix="")
        if isinstance(evaluated, NodeResultOk):
            # The requirement's own checks run last and see the whole group, which is
            # the only place a check comparing one role against another can stand.
            evaluated = _evaluate_constraints(
                requirement.constraints, evaluated, ctx, subject, ""
            )

        if isinstance(evaluated, NodeResultOk):
            satisfied[key] = Solution(
                key=key,
                roles=evaluated.roles,
                explanation=Explanation(
                    subject,
                    ExplanationStatusOk.SATISFIED,
                    parts=(evaluated.explanation,),
                ),
                lineages=tuple(
                    chain for chains in evaluated.lineages.values() for chain in chains
                ),
                notes=evaluated.notes,
            )

        else:
            unsolved[evaluated.status][key] = UnsolvedGroup(
                key=key,
                status=evaluated.status,
                explanation=Explanation(
                    subject, evaluated.status, parts=(evaluated.explanation,)
                ),
                enrich_by_id_inputs=evaluated.enrich_by_id_inputs,
                find_parents_by_id_inputs=evaluated.find_parents_by_id_inputs,
            )

    return SolveResult(
        requirement=requirement,
        notes=_pin_notes(pins, found, satisfied),
        satisfied=satisfied,
        unsatisfied=unsolved[ExplanationStatusNotOk.UNSATISFIED],
        ambiguous=unsolved[ExplanationStatusNotOk.AMBIGUOUS],
        couldnt_answer={
            key: group
            for status in _COULDNT_ANSWER_STATUSES
            for key, group in unsolved[status].items()
        },
    )
