"""
Expressing and solving the data requirements of an analysis

[esmporium.search][] answers "what exists that matches these facets?".
An analysis, for example, is "everything I need to calculate the ECS". This
needs something more sophisticated than a single search query:
"do I have everything I need, and if not, what is missing?", i.e.
all of these and optionally those, or else that one.
It reaches across datasets (the control an experiment branched from,
its sibling experiment, the
cell areas it is weighted by), and it involves judgements rather than matches
(the control has to actually cover the period being analysed).
"""

# A note for developers:
# This package must never import from [esmporium.search][]. That is a hard rule,
# and the reason is circular imports: `search` takes `Requirement` objects. Add an
# import the other way and both packages stop importing at all, with
# "cannot import name ... from partially initialized module".
#
# Nor may it import [esmporium.db][], for the same reason one step removed.
# `esmporium.db.__init__` imports `results_to_database`, which imports
# [esmporium.search.result_normalisation][], which initialises the whole of
# `esmporium.search`. So a db import from here reaches `search` anyway:
#
#     requirements -> db -> search -> requirements
#                                     ^ still half-built, so this raises
#
# That chain is why the rule bites at *import* time rather than only in principle.
# `tests/unit/requirements/test_package.py` checks it two ways, because the obvious
# check is not enough: one test walks each module's AST (and so cannot see a
# transitive edge like the one above), and the other imports this package in a
# subprocess and looks at what landed in `sys.modules` (and so can).
#
# It is not a rule against sharing, and there are two places to share from.
# Something about *queries* which `search`, `db` and this package all need goes in
# [esmporium.query][], which they all already depend on:
# [ClashingFacetsError][esmporium.query.ClashingFacetsError] is the worked example,
# having started out defined twice, once here and once in `search`.
# Something about *datasets* goes in [esmporium.datasets][], which imports nothing
# else from esmporium and so can never point back this way:
# [DATASET_FACET_COLUMNS][esmporium.datasets.DATASET_FACET_COLUMNS] is the worked
# example there, describing a `db` table it cannot live beside, because this package
# needs it and the import above is what reading it from `db` would cost.
# Do the same with the next one.
#
# The whole esmporium surface this package uses is therefore
# [esmporium.query][], [esmporium.datasets][] and [esmporium.formatting][], and
# nothing else. The last two are safe because they import nothing but the standard
# library, so neither can be half of a cycle. That is the test to apply to anything
# proposed for this list: not "is it useful here?" but "could importing it ever
# point back this way?".
#
# The database-backed catalogue is on the other side of this line, in
# [esmporium.db.database_catalogue][]: `db` may import this package freely, because
# db -> requirements -> query has no cycle in it.
from esmporium.requirements.aux_linking import (
    CLOSEST_FIRST,
    DEFAULT_AUX_LINKER,
    FIXED_FIRST,
    NEWEST_VERSION,
    AuxLinkDecision,
    AuxLinker,
    AuxNewestVersion,
    AuxRanker,
    AuxRankers,
    Closeness,
    FindAuxInput,
    FixedFirst,
    SameModelGrid,
    SameRun,
    same_model_grid,
    same_run,
)
from esmporium.requirements.catalogue import (
    AmbiguousVersions,
    AskedFacets,
    AuxLookup,
    AuxStatus,
    Catalogue,
    CatalogueEntry,
    DuplicateEntryIDError,
    FoundDatasets,
    InMemoryCatalogue,
    OwnBranch,
    ParentDeclaration,
    ParentLookup,
    ParentStatus,
    RecordedAuxLink,
    UnhonouredPin,
    UnknownReferenceError,
    UnloadedFacetError,
    UnloadedTimeInfoError,
    UnrecordedFacetError,
    VersionChoice,
    accept_any_query_style,
    asked_facets,
    choose_version_per_dataset,
    dataset_key,
    matches,
    matches_facets,
    set_facets,
    to_stored_query,
)
from esmporium.requirements.constraints import (
    CONSTRAINT_TYPE_KEY,
    ISSUE_TRACKER_URL,
    AnyConstraint,
    ChecksItsLeaf,
    ChecksItsLineage,
    ChecksItsRoles,
    Constraint,
    ConstraintNotEvaluableError,
    Constraints,
    ConstraintView,
    Degraded,
    EnrichmentInput,
    Fail,
    MissingFeature,
    MissingTimeFact,
    NeedsEnrichment,
    NotAConstraintError,
    NotSerialisableConstraintError,
    Outcome,
    Pass,
    UnresolvableConstraintError,
    check_constraint,
    reads_time_info,
)
from esmporium.requirements.covers import (
    NO_PADDING,
    Covers,
    CoversModeError,
    CoversNeedsATimeAxisError,
    CoversOnASiblingError,
)
from esmporium.requirements.dataset_ref import (
    DatasetRef,
    DatasetRefMismatchError,
    DatasetRefNotFoundError,
    VersionPin,
)
from esmporium.requirements.facet_checks import (
    MixedProjectFacetError,
    UnrankableFacetError,
)
from esmporium.requirements.ranking import (
    DEFAULT_VERSION_RANK,
    FacetRank,
    LatestFirst,
    NewestVersion,
    NotARankerError,
    NotSerialisableRankerError,
    Ranker,
    Rankers,
    UnresolvableRankerError,
    best_by,
    describe_rankers,
)
from esmporium.requirements.relations import (
    LINEAGE_END,
    RELATION_MODEL_CONFIG,
    Ancestors,
    Aux,
    DuplicateAuxRoleError,
    EmptySiblingQueryError,
    EmptyUntilError,
    Lineage,
    Relation,
    Sibling,
    sibling_query,
)
from esmporium.requirements.roles import RESERVED_ROLES, ROLE_SEPARATOR, check_role
from esmporium.requirements.same_time_range import (
    SameTimeRange,
    SameTimeRangeNotInLineageError,
    SameTimeRangeOnALeafError,
    SameTimeRangeUnknownRolesError,
)
from esmporium.requirements.sibling_fixes import (
    EmptySiblingFixReasonError,
    SiblingFix,
    SiblingFixes,
    SiblingFixesConflictError,
    SiblingFixKey,
    no_sibling_fixes,
    sibling_fixes_from_mapping,
)
from esmporium.requirements.sibling_matching import (
    DEFAULT_SIBLING_MATCHER,
    SIBLING_MATCHERS_BY_PROJECT,
    FacetSiblingMatcher,
    SiblingMatcher,
    SiblingMatchOutcome,
)
from esmporium.requirements.solve import (
    Explanation,
    ExplanationStatus,
    ExplanationStatusNotOk,
    ExplanationStatusOk,
    Solution,
    SolveResult,
    TwoPinsForOneDatasetError,
    UngroupableFacetError,
    UnsolvedGroup,
    describe_query,
    facets_read,
    group_facets,
    solve,
)
from esmporium.requirements.spans import (
    Spans,
    SpansLengthError,
    SpansNeedsATimeAxisError,
    SpansNotInLineageError,
    SpansOnAScopeError,
)
from esmporium.requirements.spans_from_branch_point import SpansFromBranchPoint
from esmporium.requirements.tree import (
    AllOf,
    AnyOf,
    Cardinality,
    ConflictingFacetsError,
    ConflictingLineageError,
    DuplicateRoleError,
    EmptyLeafQueryError,
    Leaf,
    LineageStartsAtTargetError,
    Node,
    NotANodeError,
    OptionalNode,
    Requirement,
    Scope,
    SiblingOfItsOwnKindError,
    UnmodelledFacetError,
    all_of,
    any_of,
    check_alternatives_differ,
    check_constraints_accept_a_leaf,
    check_constraints_accept_a_lineage,
    check_constraints_accept_their_leaves,
    check_constraints_accept_their_roles,
    check_grouping_facets_are_modelled,
    check_lineage_does_not_start_at_target,
    check_lineage_role_differs,
    check_lineages_do_not_start_at_their_target,
    check_root_is_not_optional,
    effective_query,
    leaf,
    optional,
    requirement,
    role_paths,
    scope,
    walk_constraints,
    walk_leaves,
)

__all__ = [
    "CLOSEST_FIRST",
    "CONSTRAINT_TYPE_KEY",
    "DEFAULT_AUX_LINKER",
    "DEFAULT_SIBLING_MATCHER",
    "DEFAULT_VERSION_RANK",
    "FIXED_FIRST",
    "ISSUE_TRACKER_URL",
    "LINEAGE_END",
    "NEWEST_VERSION",
    "NO_PADDING",
    "RELATION_MODEL_CONFIG",
    "RESERVED_ROLES",
    "ROLE_SEPARATOR",
    "SIBLING_MATCHERS_BY_PROJECT",
    "AllOf",
    "AmbiguousVersions",
    "Ancestors",
    "AnyConstraint",
    "AnyOf",
    "AskedFacets",
    "Aux",
    "AuxLinkDecision",
    "AuxLinker",
    "AuxLookup",
    "AuxNewestVersion",
    "AuxRanker",
    "AuxRankers",
    "AuxStatus",
    "Cardinality",
    "Catalogue",
    "CatalogueEntry",
    "ChecksItsLeaf",
    "ChecksItsLineage",
    "ChecksItsRoles",
    "Closeness",
    "ConflictingFacetsError",
    "ConflictingLineageError",
    "Constraint",
    "ConstraintNotEvaluableError",
    "ConstraintView",
    "Constraints",
    "Covers",
    "CoversModeError",
    "CoversNeedsATimeAxisError",
    "CoversOnASiblingError",
    "DatasetRef",
    "DatasetRefMismatchError",
    "DatasetRefNotFoundError",
    "Degraded",
    "DuplicateAuxRoleError",
    "DuplicateEntryIDError",
    "DuplicateRoleError",
    "EmptyLeafQueryError",
    "EmptySiblingFixReasonError",
    "EmptySiblingQueryError",
    "EmptyUntilError",
    "EnrichmentInput",
    "Explanation",
    "ExplanationStatus",
    "ExplanationStatusNotOk",
    "ExplanationStatusOk",
    "FacetRank",
    "FacetSiblingMatcher",
    "Fail",
    "FindAuxInput",
    "FixedFirst",
    "FoundDatasets",
    "InMemoryCatalogue",
    "LatestFirst",
    "Leaf",
    "Lineage",
    "LineageStartsAtTargetError",
    "MissingFeature",
    "MissingTimeFact",
    "MixedProjectFacetError",
    "NeedsEnrichment",
    "NewestVersion",
    "Node",
    "NotAConstraintError",
    "NotANodeError",
    "NotARankerError",
    "NotSerialisableConstraintError",
    "NotSerialisableRankerError",
    "OptionalNode",
    "Outcome",
    "OwnBranch",
    "ParentDeclaration",
    "ParentLookup",
    "ParentStatus",
    "Pass",
    "Ranker",
    "Rankers",
    "RecordedAuxLink",
    "Relation",
    "Requirement",
    "SameModelGrid",
    "SameRun",
    "SameTimeRange",
    "SameTimeRangeNotInLineageError",
    "SameTimeRangeOnALeafError",
    "SameTimeRangeUnknownRolesError",
    "Scope",
    "Sibling",
    "SiblingFix",
    "SiblingFixKey",
    "SiblingFixes",
    "SiblingFixesConflictError",
    "SiblingMatchOutcome",
    "SiblingMatcher",
    "SiblingOfItsOwnKindError",
    "Solution",
    "SolveResult",
    "Spans",
    "SpansFromBranchPoint",
    "SpansLengthError",
    "SpansNeedsATimeAxisError",
    "SpansNotInLineageError",
    "SpansOnAScopeError",
    "TwoPinsForOneDatasetError",
    "UngroupableFacetError",
    "UnhonouredPin",
    "UnknownReferenceError",
    "UnloadedFacetError",
    "UnloadedTimeInfoError",
    "UnmodelledFacetError",
    "UnrankableFacetError",
    "UnrecordedFacetError",
    "UnresolvableConstraintError",
    "UnresolvableRankerError",
    "UnsolvedGroup",
    "VersionChoice",
    "VersionPin",
    "accept_any_query_style",
    "all_of",
    "any_of",
    "asked_facets",
    "best_by",
    "check_alternatives_differ",
    "check_constraint",
    "check_constraints_accept_a_leaf",
    "check_constraints_accept_a_lineage",
    "check_constraints_accept_their_leaves",
    "check_constraints_accept_their_roles",
    "check_grouping_facets_are_modelled",
    "check_lineage_does_not_start_at_target",
    "check_lineage_role_differs",
    "check_lineages_do_not_start_at_their_target",
    "check_role",
    "check_root_is_not_optional",
    "choose_version_per_dataset",
    "dataset_key",
    "describe_query",
    "describe_rankers",
    "effective_query",
    "facets_read",
    "group_facets",
    "leaf",
    "matches",
    "matches_facets",
    "no_sibling_fixes",
    "optional",
    "reads_time_info",
    "requirement",
    "role_paths",
    "same_model_grid",
    "same_run",
    "scope",
    "set_facets",
    "sibling_fixes_from_mapping",
    "sibling_query",
    "solve",
    "to_stored_query",
    "walk_constraints",
    "walk_leaves",
]
