"""
Tests of the requirement tree
"""

from __future__ import annotations

import hashlib
import re

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError

from esmporium.query import (
    ClashingFacetsError,
    Query,
    QueryCanonical,
    QueryCMIP5,
    QueryCMIP6,
)
from esmporium.requirements import (
    RESERVED_ROLES,
    AllOf,
    Ancestors,
    AnyOf,
    Cardinality,
    ConflictingFacetsError,
    ConflictingLineageError,
    DuplicateRoleError,
    EmptyLeafQueryError,
    EmptyUntilError,
    FacetRank,
    Leaf,
    NotANodeError,
    OptionalNode,
    Requirement,
    SameTimeRange,
    Scope,
    all_of,
    any_of,
    leaf,
    optional,
    requirement,
    scope,
    set_facets,
)
from esmporium.requirements.tree import (
    apply_to_leaves,
    effective_query,
    role_paths,
    walk_constraints,
    walk_leaves,
)

TO_CONTROL = Ancestors(until=Query(experiment="piControl"), role="control")
"""A lineage back to the control, when which control is not the point"""

TO_HISTORICAL = Ancestors(until=Query(experiment="historical"), role="historical")
"""A different lineage, for the tests which need two"""


def a_leaf(role: str = "field", **facets) -> Leaf:
    """Get a leaf which asks for something, when what it asks is not the point."""
    return leaf(Query(variable="tas", **facets), role)


# ------------------------------------------------------------------ the stored query


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        pytest.param(Query(variable="tas"), {"variable": ("tas",)}, id="canonical"),
        pytest.param(
            QueryCMIP6(variable_id="tas"),
            {"project": ("CMIP6",), "variable": ("tas",)},
            id="cmip6",
        ),
        pytest.param(
            QueryCMIP5(variable="tas"),
            {"project": ("CMIP5",), "variable": ("tas",)},
            id="cmip5",
        ),
    ],
)
def test_any_query_style_is_accepted_and_stored_canonical(query, expected):
    stored = leaf(query, "field")

    # Translated on the way in, so what comes back out is not what went in.
    assert isinstance(stored.query, QueryCanonical)
    assert set_facets(stored.query) == expected


def test_a_project_specific_facet_keeps_its_own_home():
    # CMIP5's `product` is modelled, just not under a canonical name, so it has a
    # home of its own and does not belong in the escape hatch.
    stored = leaf(QueryCMIP5(variable="tas", product="output1"), "field")

    assert stored.query.query_specific_facets == {"product": ("output1",)}
    assert stored.query.other_terms == {}


def test_other_terms_is_not_relocated():
    # `variable` is a facet we model, but it was written in the escape hatch, so it
    # stays in the escape hatch. An escape hatch which rewrites what you put in it
    # is not one.
    stored = leaf(Query(other_terms={"variable": ("tas",)}), "field")

    assert stored.query.other_terms == {"variable": ("tas",)}
    assert stored.query.variable == ()


def test_an_already_canonical_query_passes_through_untouched():
    # Canonicalising is idempotent, which matters because `.where()` feeds its own
    # output back in on every call.
    query = QueryCanonical(variable=("tas",))
    stored = leaf(query, "field")

    assert stored.query == query
    assert stored.query.source_query is None


def test_the_stored_query_is_frozen():
    # A leaf is frozen so its hash cannot go stale; that is only true if what it
    # holds is frozen too.
    stored = a_leaf()

    with pytest.raises(ValidationError, match=r"variable\s*\n\s*Instance is frozen"):
        stored.query.variable = ("pr",)


def test_a_query_with_no_facets_is_refused():
    # The role is named in the match rather than checked afterwards: carrying it is
    # only worth anything if it reaches the message, because a tree has many leaves
    # and the reader has to be told which one.
    with pytest.raises(
        EmptyLeafQueryError,
        match=re.escape(
            "The query on leaf 'field' sets no facets, so it identifies no "
            "particular dataset and would claim every dataset in the catalogue"
        ),
    ) as excinfo:
        leaf(Query(), "field")

    assert excinfo.value.role == "field"


def test_an_empty_query_is_still_refused_when_loading():
    # Written by hand the error arrives as itself; loaded, pydantic wraps it, so that
    # one bad leaf is reported alongside everything else wrong with the document.
    # Both paths have to refuse it.
    with pytest.raises(
        ValidationError,
        match=re.escape(
            "The query on leaf 'field' sets no facets, so it identifies no "
            "particular dataset and would claim every dataset in the catalogue"
        ),
    ):
        Leaf.model_validate_json('{"kind":"leaf","query":{},"role":"field"}')


# -------------------------------------------------------------------------- the role


@pytest.mark.parametrize(
    "role",
    [pytest.param("", id="empty"), pytest.param("   ", id="whitespace")],
)
def test_role_must_say_something(role):
    with pytest.raises(
        ValidationError,
        match=re.escape(
            "Roles must have some non-whitespace content and contain no '.'"
        ),
    ) as excinfo:
        leaf(Query(variable="tas"), role)

    # Our own message echoes the role back, which for whitespace is the only way the
    # reader sees what they wrote. `got ...` rather than a bare `repr`, because
    # pydantic appends `input_value=` itself and a bare repr would pass on that alone.
    assert f"got {role!r}" in str(excinfo.value)


def test_role_cannot_contain_a_dot():
    # `.` separates the nested paths which arrive with lineage and scopes.
    with pytest.raises(
        ValidationError,
        match=re.escape(
            "Roles must have some non-whitespace content and contain no '.', "
            "got 'control.field'"
        ),
    ):
        leaf(Query(variable="tas"), "control.field")


def test_a_role_is_a_label_and_not_policed_further():
    # Capitals, spaces within and length are the user's business, not ours.
    assert a_leaf(role="Land area").role == "Land area"


# -------------------------------------------------------------------------- the tree


def test_all_of_needs_nodes_not_facet_values():
    # Writing a facet value where a leaf was meant is the likely mistake, so the
    # message names what arrived and what a node is, and `all_of` raises rather than
    # letting pydantic reject it against the discriminated union.
    with pytest.raises(
        NotANodeError,
        match=re.escape(
            "Expected a node, i.e. one of 'Leaf', 'AllOf', 'AnyOf', 'OptionalNode' and "
            "'Scope', "
            "got str: 'tas'. "
            "A leaf takes a query, everything else takes nodes."
        ),
    ) as excinfo:
        all_of("tas")

    assert excinfo.value.value == "tas"


def test_all_of_needs_at_least_one_child():
    with pytest.raises(
        ValidationError,
        match=(
            r"children\s*\n\s*"
            r"Tuple should have at least 1 item after validation, not 0"
        ),
    ):
        all_of()


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(all_of, id="siblings"),
        pytest.param(
            lambda one, two: all_of(one, all_of(two)),
            id="nested",
        ),
    ],
)
def test_duplicate_roles_are_refused(build):
    # Raised by `all_of` before pydantic sees the children, so it arrives as itself
    # rather than buried in a `ValidationError`.
    with pytest.raises(
        DuplicateRoleError,
        match=re.escape(
            "Roles 'field' are used more than once. A role names one dataset, "
            "so a repeat leaves no way to say which dataset is meant"
        ),
    ) as excinfo:
        build(a_leaf(role="field"), a_leaf(role="field"))

    assert excinfo.value.roles == ("field",)


def test_role_paths_are_flat_without_a_scope():
    # One path per leaf: nesting `all_of`s adds nothing to a role. Only a scope, or a
    # lineage (`control.field`), puts anything in front of one.
    tree = all_of(a_leaf(role="field"), all_of(a_leaf(role="land_area")))

    assert role_paths(tree) == {"field", "land_area"}


@pytest.mark.parametrize(
    "walker",
    [
        pytest.param(role_paths, id="role_paths"),
        pytest.param(lambda node: list(walk_leaves(node)), id="walk_leaves"),
        pytest.param(lambda node: list(walk_constraints(node)), id="walk_constraints"),
        pytest.param(
            lambda node: apply_to_leaves(node, lambda each_leaf: each_leaf),
            id="apply_to_leaves",
        ),
    ],
)
def test_the_walkers_refuse_a_non_node(walker):
    # Each walker ends in a raise rather than falling through, so that a node type
    # added later without a branch fails loudly instead of being skipped.
    with pytest.raises(
        NotANodeError,
        match=re.escape(
            "Expected a node, i.e. one of 'Leaf', 'AllOf', 'AnyOf', 'OptionalNode' and "
            "'Scope', "
            "got str: 'tas'. "
            "A leaf takes a query, everything else takes nodes."
        ),
    ):
        walker("tas")


# ------------------------------------------------------------- any_of and optional


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(lambda: any_of("tas", a_leaf()), id="any_of"),
        pytest.param(lambda: optional("tas"), id="optional"),
    ],
)
def test_any_of_and_optional_need_nodes_not_facet_values(build):
    with pytest.raises(NotANodeError, match="got str: 'tas'"):
        build()


def test_any_of_needs_at_least_two_alternatives():
    # An alternative to nothing is the node itself, so one is refused rather than
    # quietly meaning the same thing.
    with pytest.raises(
        ValidationError,
        match=(
            r"children\s*\n\s*"
            r"Tuple should have at least 2 items after validation, not 1"
        ),
    ):
        any_of(a_leaf())


def test_duplicate_roles_allowed_across_alternatives():
    # Only one alternative is ever used, so two of them filling one role never put two
    # datasets in it. This is how "daily, or else monthly" is written.
    tree = any_of(a_leaf(reporting_interval="day"), a_leaf(reporting_interval="mon"))

    assert role_paths(tree) == {"field"}


def test_an_alternative_cannot_share_a_role_with_what_is_beside_the_any_of():
    # The `any_of` is used, whichever alternative wins, so its roles sit beside the
    # leaf next to it.
    with pytest.raises(DuplicateRoleError):
        all_of(a_leaf(), any_of(a_leaf(), a_leaf(role="other")))


def test_role_paths_are_every_path_which_may_be_filled():
    tree = all_of(
        a_leaf(role="tas"),
        any_of(a_leaf(role="rtmt"), all_of(a_leaf(role="rlut"), a_leaf(role="rsdt"))),
        optional(a_leaf(role="clt")),
    )

    assert role_paths(tree) == {"tas", "rtmt", "rlut", "rsdt", "clt"}


def test_where_and_lineage_reach_every_alternative_and_optional_part():
    tree = (
        all_of(
            any_of(a_leaf(role="one"), a_leaf(role="two")),
            optional(a_leaf(role="three")),
        )
        .where(Query(experiment="historical"))
        .with_lineage(TO_CONTROL)
    )

    leaves = [each for _, each in walk_leaves(tree)]
    assert [each.role for each in leaves] == ["one", "two", "three"]
    assert all(each.query.experiment == ("historical",) for each in leaves)
    assert all(each.lineage == TO_CONTROL for each in leaves)
    assert isinstance(tree.children[0], AnyOf)
    assert isinstance(tree.children[1], OptionalNode)


def test_identical_alternatives_are_refused():
    with pytest.raises(
        ValueError,
        match=re.escape(
            "Alternatives 1 and 2 of an `any_of` are the same, so alternative 2 could "
            "never be used."
        ),
    ):
        any_of(a_leaf(), a_leaf())


def test_alternatives_made_identical_by_where_are_refused():
    # The only thing telling them apart was a facet the second did not set, and
    # `.where()` sets it to the same value.
    alternatives = any_of(a_leaf(reporting_interval="day"), a_leaf())

    with pytest.raises(ValueError, match="could never be used"):
        alternatives.where(Query(reporting_interval="day"))


def test_constraints_reach_every_alternative_and_optional_part():
    check = LongEnough()
    tree = all_of(
        any_of(a_leaf(role="one"), a_leaf(role="two")),
        optional(a_leaf(role="three")),
    ).with_constraints(check)

    assert all(each.constraints == (check,) for _, each in walk_leaves(tree))


def test_a_stored_requirement_with_identical_alternatives_is_refused_on_loading():
    # The factory refuses it, so this is the model validator behind it: the guard for
    # a requirement which was stored, or built without the factory.
    stored = requirement(
        name="stored",
        tree=any_of(a_leaf(reporting_interval="day"), a_leaf()),
        group_by=("model",),
    ).model_dump(mode="json")
    stored["tree"]["children"][1] = stored["tree"]["children"][0]

    with pytest.raises(ValidationError, match="could never be used"):
        Requirement.model_validate(stored)


def test_a_stored_requirement_with_an_optional_root_is_refused_on_loading():
    stored = requirement(name="stored", tree=a_leaf(), group_by=("model",)).model_dump(
        mode="json"
    )
    stored["tree"] = {"kind": "optional", "child": stored["tree"]}

    with pytest.raises(ValidationError, match="cannot be optional"):
        Requirement.model_validate(stored)


def test_an_optional_root_is_refused():
    with pytest.raises(ValueError, match="cannot be optional"):
        requirement(name="nothing", tree=optional(a_leaf()), group_by=("model",))


def test_any_of_and_optional_survive_being_stored():
    stored = requirement(
        name="stored",
        tree=all_of(
            a_leaf(role="tas"),
            any_of(a_leaf(role="one"), a_leaf(role="two")),
            optional(a_leaf(role="clt")),
        ),
        group_by=("model",),
    )

    loaded = Requirement.model_validate_json(stored.model_dump_json())

    assert loaded == stored
    assert loaded.requirement_hash() == stored.requirement_hash()


# ------------------------------------------------------------------------- .where()


def test_where_adds_facets_to_every_leaf():
    tree = all_of(
        a_leaf(role="field"),
        all_of(leaf(Query(variable="sftlf"), "land_fraction")),
    )

    updated = tree.where(Query(experiment="1pctCO2", reporting_interval="mon"))

    for _, each_leaf in walk_leaves(updated):
        facets = set_facets(each_leaf.query)
        assert facets["experiment"] == ("1pctCO2",)
        assert facets["reporting_interval"] == ("mon",)


def test_where_can_add_a_project_specific_facet():
    # The reason `.where()` takes a query rather than keyword facets. Keywords could
    # only name what `Query` declares, so CMIP5's `product` -- which a leaf holds
    # perfectly well -- was a facet no node above it could add.
    tree = all_of(a_leaf(role="field"))

    updated = tree.where(QueryCMIP5(product="output1"))

    # And it lands in its own home, not shoved into the escape hatch, which matters
    # because home is part of the question: the two hash differently.
    query = updated.children[0].query
    assert query.query_specific_facets == {"product": ("output1",)}
    assert query.other_terms == {}


def test_where_contradicting_a_leaf_is_an_error():
    tree = all_of(a_leaf(role="field", reporting_interval="day"))

    with pytest.raises(
        ConflictingFacetsError,
        match=re.escape(
            "where sets 'reporting_interval' differently to leaf 'field'. "
            "Set each facet once: on the leaf or in where, not both"
        ),
    ) as excinfo:
        tree.where(Query(reporting_interval="mon"))

    assert excinfo.value.role == "field"

    # The half most likely to regress: `where` exists to say something about every
    # leaf, so a leaf which already says the same thing is fine, not a clash.
    agreed = tree.where(Query(reporting_interval="day"))
    assert set_facets(agreed.children[0].query)["reporting_interval"] == ("day",)


def test_requirement_where_contradicting_a_leaf_is_an_error():
    # Checked when the requirement is built, rather than when the facets are used.
    with pytest.raises(
        ConflictingFacetsError,
        match=re.escape(
            "where sets 'reporting_interval' differently to leaf 'field'. "
            "Set each facet once: on the leaf or in where, not both"
        ),
    ):
        requirement(
            tree=all_of(a_leaf(role="field", reporting_interval="day")),
            name="clash",
            group_by=("model",),
            where=Query(reporting_interval="mon"),
        )


def test_a_leaf_with_nothing_above_it_keeps_its_own_query():
    # `effective_query` takes `where` as optional, so it has to answer for a leaf
    # which has no requirement above it.
    only_leaf = a_leaf(role="field")

    assert effective_query(only_leaf, None) == only_leaf.query


def test_agreeing_in_a_different_home_is_a_clash():
    # Same facet, same value, two different homes. Nothing disagrees about the value,
    # so it is not a conflict -- it is that where the facet belongs is ambiguous.
    tree = all_of(leaf(Query(other_terms={"experiment": ("historical",)}), "field"))

    with pytest.raises(
        ClashingFacetsError,
        match=re.escape(
            "`other_terms` facet 'experiment' clashes with the query's facet "
            "names. Set each facet either as a query facet or in `other_terms`, "
            "not both"
        ),
    ):
        tree.where(Query(experiment="historical"))


def test_a_value_disagreement_is_reported_before_a_home_one():
    # Both are wrong here. The value disagreement is the more useful complaint, so it
    # is the one raised.
    tree = all_of(leaf(Query(other_terms={"experiment": ("historical",)}), "field"))

    with pytest.raises(
        ConflictingFacetsError,
        match=re.escape(
            "where sets 'experiment' differently to leaf 'field'. "
            "Set each facet once: on the leaf or in where, not both"
        ),
    ):
        tree.where(Query(experiment="1pctCO2"))


# ---------------------------------------------------------- Requirement: storing it


def a_requirement(**overrides) -> Requirement:
    """Get a requirement which uses every field, so round-trips mean something."""
    settings = {
        "name": "an-analysis",
        "where": Query(reporting_interval="mon"),
        "group_by": ("model", "variant_label", "experiment"),
        "rank": (FacetRank("grid_label", ("gn", "gr")),),
        "cardinality": Cardinality.ONE,
        **overrides,
    }

    return requirement(tree=all_of(a_leaf(role="field")), **settings)


def test_round_trip():
    # Also what covers `rank` and `cardinality` being stored and hashed. Neither
    # does anything until the solver reads them, so neither gets a test of its own.
    requirement = a_requirement()

    loaded = Requirement.model_validate_json(requirement.model_dump_json())

    assert loaded == requirement
    assert loaded.requirement_hash() == requirement.requirement_hash()


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"group_by": ("model",)}, id="group_by"),
        pytest.param({"rank": (FacetRank("grid_label", ("gr",)),)}, id="rank"),
        pytest.param({"cardinality": Cardinality.ALL}, id="cardinality"),
        pytest.param({"where": Query(reporting_interval="day")}, id="where"),
    ],
)
def test_hash_changes_with_content(change):
    assert (
        a_requirement(**change).requirement_hash() != a_requirement().requirement_hash()
    )


def test_hash_ignores_name():
    # The counterpart to the test above, and the reason `name` is not in its
    # parameters: a name is the label on a requirement, not part of what it asks for,
    # so renaming one has to leave the fingerprint alone. The database relies on this
    # to tell "the same question under a new name" from "a new question".
    renamed = a_requirement(name="another-analysis")

    assert renamed.requirement_hash() == a_requirement().requirement_hash()
    assert renamed.identity_json() == a_requirement().identity_json()
    # The name is still stored, and so still distinguishes the two.
    assert renamed.canonical_json() != a_requirement().canonical_json()


def test_hash_is_over_identity_json():
    requirement = a_requirement()

    expected = hashlib.sha256(requirement.identity_json().encode()).hexdigest()

    assert requirement.requirement_hash() == expected


def test_hash_ignores_query_style_but_not_home():
    def with_query(query):
        return requirement(
            tree=all_of(leaf(query, "field")),
            name="x",
            group_by=("model",),
        )

    # Style is normalised away: these are one question written two ways.
    in_cmip6_names = with_query(QueryCMIP6(variable_id="tas"))
    in_our_names = with_query(Query(variable="tas", project="CMIP6"))
    assert in_cmip6_names.requirement_hash() == in_our_names.requirement_hash()

    # Home is not, because a home is chosen rather than guessed at, so choosing
    # another one asks a different question.
    declared = with_query(Query(variable="tas"))
    escaped = with_query(Query(other_terms={"variable": ("tas",)}))
    assert declared.requirement_hash() != escaped.requirement_hash()


def test_project_specific_facets_are_allowed_when_building():
    # Whether a facet can be answered is the catalogue's business, so it is not
    # checked here -- only when the requirement is solved.
    requirement = a_requirement(
        group_by=("model", "product"),
        rank=(FacetRank("product", ("output1", "output2")),),
    )

    assert requirement.group_by == ("model", "product")


def test_a_requirement_is_a_root_and_not_a_node():
    # `Requirement` holds a tree rather than being part of one, which is why it has
    # no `kind` and cannot be nested.
    assert not isinstance(a_requirement(), (Leaf, AllOf))


# ------------------------------------------------------------------------- lineage


def test_a_leaf_has_no_lineage_unless_it_is_given_one():
    assert a_leaf().lineage is None
    assert role_paths(a_leaf()) == {"field"}


def test_a_lineage_adds_a_role_under_its_own_name():
    # The lineage's role prefixes the leaf's, rather than replacing it: the leaf still
    # fills its own role, and the control fills a second one beneath it.
    node = a_leaf().with_lineage(TO_CONTROL)

    assert role_paths(node) == {"field", "control.field"}


def test_lineage_role_names_the_path_it_adds():
    # Whatever the lineage is called is what the path is called. Nothing hardcodes
    # "control": where a chain stops is the user's to say and to name.
    node = a_leaf().with_lineage(TO_HISTORICAL)

    assert role_paths(node) == {"field", "historical.field"}


def test_with_lineage_reaches_every_leaf_below_a_node():
    # One `.with_lineage()` above an `all_of` means "each of these, traced back to its
    # own control", which is what makes it worth having on a container at all.
    tree = all_of(a_leaf(role="tasmax"), a_leaf(role="pr")).with_lineage(TO_CONTROL)

    assert role_paths(tree) == {"tasmax", "pr", "control.tasmax", "control.pr"}
    assert all(each.lineage == TO_CONTROL for _, each in walk_leaves(tree))


def test_a_second_different_lineage_is_refused():
    with pytest.raises(ConflictingLineageError) as excinfo:
        all_of(
            a_leaf(role="tasmax"),
            a_leaf(role="pr").with_lineage(TO_HISTORICAL),
        ).with_lineage(TO_CONTROL)

    # Both roles are named, because which one is wrong is the user's call.
    assert excinfo.value.role == "pr"
    assert excinfo.value.had == "historical"
    assert excinfo.value.given == "control"


def test_the_same_lineage_twice_is_fine():
    # The rule `ConflictingFacetsError` states, applied here: a repeat which agrees is
    # not a mistake, only a disagreement is.
    once = a_leaf().with_lineage(TO_CONTROL)

    assert once.with_lineage(TO_CONTROL) == once


# --------------------------------------------------------------------- constraints


class LongEnough(BaseModel):
    """A judgement, for when what it judges is not the point."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    years: float = 150.0

    def evaluate(self, view, catalogue):
        raise NotImplementedError


def test_a_leaf_starts_with_no_constraints():
    assert a_leaf().constraints == ()


def test_with_lineage_and_with_constraints_reach_every_leaf():
    # Both of the things a container can share, shared at once: the leaves below get
    # the same chain to walk and the same judgement to pass, each applied to itself.
    tree = (
        all_of(a_leaf(role="tasmax"), a_leaf(role="pr"))
        .with_lineage(TO_CONTROL)
        .with_constraints(LongEnough())
    )

    assert role_paths(tree) == {"tasmax", "pr", "control.tasmax", "control.pr"}
    for _, each in walk_leaves(tree):
        assert each.lineage == TO_CONTROL
        assert each.constraints == (LongEnough(),)


def test_constraints_add_rather_than_replace():
    # The difference from `with_lineage`, which conflicts. A dataset has one chain
    # behind it, so a second lineage contradicts the first; two judgements are simply
    # both true, so they accumulate -- including from separate calls, which is what
    # lets a leaf pick up checks from several nodes above it.
    once = a_leaf().with_constraints(LongEnough(years=150))
    twice = once.with_constraints(LongEnough(years=500))

    assert twice.constraints == (LongEnough(years=150), LongEnough(years=500))
    # And the original is untouched, as everywhere else on the tree.
    assert once.constraints == (LongEnough(years=150),)


def test_the_same_constraint_twice_is_kept_twice():
    # Unlike a repeated lineage, which is dropped as agreeing. Two identical judgements
    # are harmless and de-duplicating them would be a surprise, since nothing else here
    # does.
    twice = a_leaf().with_constraints(LongEnough()).with_constraints(LongEnough())

    assert twice.constraints == (LongEnough(), LongEnough())


def test_several_constraints_at_once():
    node = a_leaf().with_constraints(LongEnough(years=1), LongEnough(years=2))

    assert node.constraints == (LongEnough(years=1), LongEnough(years=2))


def test_constraints_are_not_role_paths():
    # A judgement names no dataset of its own, so it adds nothing to the tree's shape.
    # This is why a new constraint needs no branch in any of the dispatch functions.
    plain, checked = a_leaf(), a_leaf().with_constraints(LongEnough())

    assert role_paths(checked) == role_paths(plain)


def test_a_requirement_starts_with_no_constraints():
    assert a_requirement().constraints == ()


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(
            lambda: leaf(Query(variable="tas"), "control").with_lineage(TO_CONTROL),
            id="with_lineage",
        ),
        pytest.param(
            lambda: Leaf(
                query=Query(variable="tas"), role="control", lineage=TO_CONTROL
            ),
            id="constructor",
        ),
    ],
)
def test_a_leaf_role_cannot_be_its_own_lineage_role(build):
    # Both ways in, because `with_lineage` goes through `model_copy`, which runs no
    # validators -- so the model validator alone would not catch it.
    with pytest.raises(ValueError, match="Rename one of them"):
        build()


def test_a_lineage_role_is_free_on_any_other_leaf():
    # "control" is a name someone chose, so it is reserved only for the leaf which
    # declared it. A sibling leaf may still be called that.
    tree = all_of(a_leaf(role="field").with_lineage(TO_CONTROL), a_leaf(role="control"))

    assert role_paths(tree) == {"field", "control.field", "control"}


@pytest.mark.parametrize("role", sorted(RESERVED_ROLES))
def test_machinery_role_names_are_always_reserved(role):
    # These two are how a lineage addresses its own members, so a leaf which took one
    # could not be told apart from them.
    with pytest.raises(ValidationError, match="is reserved"):
        leaf(Query(variable="tas"), role)


def test_two_leaves_cannot_collide_through_a_lineage():
    # `chain.0.field` is not here to collide with, but the end role is: a leaf called
    # `control.field` is impossible (no dots allowed), yet a lineage can build that
    # path, so the check has to be on the paths rather than on the roles.
    with pytest.raises(DuplicateRoleError):
        all_of(
            a_leaf(role="field").with_lineage(TO_CONTROL),
            a_leaf(role="field").with_lineage(TO_HISTORICAL),
        )


def test_a_lineage_with_nothing_to_stop_at_is_refused():
    # An `until` which sets no facets matches the first parent, so the walk would stop
    # after one hop and call whatever it found the control.
    with pytest.raises(ValidationError) as excinfo:
        Ancestors(until=Query(), role="control")

    assert isinstance(excinfo.value.errors()[0]["ctx"]["error"], EmptyUntilError)


def test_a_lineage_until_is_stored_canonical():
    # Written in any style, like a leaf's query, and stored one way -- which is what
    # lets one question hash the same however it was written.
    written = Ancestors(until=QueryCMIP6(experiment_id="piControl"), role="control")

    assert written.until == QueryCanonical(
        experiment=("piControl",), project=("CMIP6",)
    )
    assert written.until.source_query is None


def traced(tree: Leaf | AllOf) -> Requirement:
    """Get a requirement around one tree, when only the tree is the point."""
    return requirement(name="an-analysis", tree=tree, group_by=("model",))


def test_a_lineage_survives_being_stored():
    with_lineage = traced(a_leaf().with_lineage(TO_CONTROL))

    loaded = Requirement.model_validate_json(with_lineage.model_dump_json())

    assert loaded == with_lineage
    assert isinstance(loaded.tree.lineage, Ancestors)
    assert loaded.requirement_hash() == with_lineage.requirement_hash()


def test_a_lineage_is_part_of_the_question():
    # Two requirements which ask for the same dataset, one of which also needs its
    # control, are not the same question.
    plain = traced(a_leaf())
    with_lineage = traced(a_leaf().with_lineage(TO_CONTROL))

    assert plain.requirement_hash() != with_lineage.requirement_hash()


# -------------------------------------------------------------------------- scopes


def test_scopes_prefix_roles_and_can_nest():
    control = Ancestors(until=Query(experiment="piControl"), role="control")
    tree = all_of(
        scope("abrupt4x", all_of(a_leaf("tas"), a_leaf("rlut")).with_lineage(control)),
        scope("abrupt2x", scope("inner", a_leaf("tas"))),
    )

    assert role_paths(tree) == {
        "abrupt4x.tas",
        "abrupt4x.control.tas",
        "abrupt4x.rlut",
        "abrupt4x.control.rlut",
        "abrupt2x.inner.tas",
    }
    assert [f"{prefix}{each_leaf.role}" for prefix, each_leaf in walk_leaves(tree)] == [
        "abrupt4x.tas",
        "abrupt4x.rlut",
        "abrupt2x.inner.tas",
    ]


def test_one_role_twice_needs_a_scope():
    with pytest.raises(DuplicateRoleError, match="put each in a `scope`"):
        all_of(a_leaf("tas"), all_of(a_leaf("tas")))

    # The same two leaves, each in a scope of its own, are two roles.
    all_of(scope("one", a_leaf("tas")), scope("two", a_leaf("tas")))


def test_one_scope_name_twice_is_a_repeated_role():
    with pytest.raises(DuplicateRoleError, match=re.escape("'same.tas'")):
        all_of(scope("same", a_leaf("tas")), scope("same", a_leaf("tas")))


@pytest.mark.parametrize("name", ["", "abrupt.4x", *sorted(RESERVED_ROLES)])
def test_scope_name_follows_the_rules_for_a_role(name):
    with pytest.raises(ValueError, match=re.escape(repr(name))):
        scope(name, a_leaf())


def test_scope_needs_a_node():
    with pytest.raises(NotANodeError):
        scope("abrupt4x", "tas")


def test_an_optional_inside_a_scope_is_still_an_optional_root():
    with pytest.raises(ValueError, match="cannot be optional"):
        requirement(name="r", tree=scope("s", optional(a_leaf())), group_by=("model",))


def test_scope_helpers_reach_every_leaf_and_keep_its_own_checks():
    check = SameTimeRange(roles=("tas", "rlut"))
    built = scope(
        "abrupt4x", all_of(a_leaf("tas"), a_leaf("rlut")), constraints=[check]
    )

    updated = built.where(Query(experiment="abrupt-4xCO2"))

    assert isinstance(updated, Scope)
    assert updated.constraints == (check,)
    assert [
        set_facets(each_leaf.query)["experiment"]
        for _, each_leaf in walk_leaves(updated)
    ] == [("abrupt-4xCO2",), ("abrupt-4xCO2",)]


def test_walk_constraints_finds_scopes_and_leaves():
    on_scope = SameTimeRange(roles=("tas",))
    tree = all_of(
        scope("abrupt4x", a_leaf("tas"), constraints=[on_scope]),
        optional(a_leaf("rlut")),
    )

    assert list(walk_constraints(tree)) == [on_scope]


def test_a_scope_round_trips():
    original = requirement(
        name="r",
        tree=all_of(
            scope(
                "abrupt4x", a_leaf("tas"), constraints=[SameTimeRange(roles=("tas",))]
            ),
            optional(scope("abrupt2x", a_leaf("tas"))),
        ),
        group_by=("model",),
    )

    loaded = Requirement.model_validate_json(original.model_dump_json())

    assert loaded == original
    assert isinstance(loaded.tree, AllOf)
    assert isinstance(loaded.tree.children[0], Scope)
