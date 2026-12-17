"""
Tests of turning a requirement into the queries to search for
"""

from __future__ import annotations

import pytest

from esmporium.query import Query, QueryCMIP6, to_canonical
from esmporium.requirements import (
    Ancestors,
    ConflictingFacetsError,
    Sibling,
    all_of,
    any_of,
    leaf,
    optional,
    requirement,
    scope,
    set_facets,
    walk_leaves,
)
from esmporium.search import to_search_plan


def a_requirement(tree, **kwargs):
    """
    Build a requirement when the details don't matter
    """
    kwargs.setdefault("group_by", ("model",))
    return requirement(name="an-analysis", tree=tree, **kwargs)


def test_one_leaf_gives_one_search():
    req = a_requirement(leaf(Query(project="CMIP7", variable="tas"), "tas"))

    (only,) = to_search_plan(req).leaves

    assert only.roles == ("tas",)
    assert set_facets(only.query) == {"project": ("CMIP7",), "variable": ("tas",)}


def test_where_is_added_to_every_leaf_query():
    req = a_requirement(
        all_of(
            leaf(Query(variable="tas"), "tas"),
            leaf(Query(variable="rlut"), "rlut"),
        ),
        where=Query(project="CMIP7", experiment="abrupt-4xCO2"),
    )

    plan = to_search_plan(req)

    assert [set_facets(each.query) for each in plan.leaves] == [
        {
            "experiment": ("abrupt-4xCO2",),
            "project": ("CMIP7",),
            "variable": ("tas",),
        },
        {
            "experiment": ("abrupt-4xCO2",),
            "project": ("CMIP7",),
            "variable": ("rlut",),
        },
    ]


def test_identical_leaves_share_one_search():
    """
    Two roles asking for the same dataset are searched for once
    """
    req = a_requirement(
        all_of(
            leaf(Query(project="CMIP7", variable="tas"), "field"),
            leaf(Query(project="CMIP7", variable="tas"), "reference"),
        )
    )

    (only,) = to_search_plan(req).leaves

    assert only.roles == ("field", "reference")


def test_the_roles_sharing_a_search_are_in_tree_order():
    req = a_requirement(
        all_of(
            leaf(Query(project="CMIP7", variable="tas"), "zebra"),
            leaf(Query(project="CMIP7", variable="tas"), "aardvark"),
        )
    )

    (only,) = to_search_plan(req).leaves

    # Tree order, not sorted: the plan's order is the order the tree was written in.
    assert only.roles == ("zebra", "aardvark")


def test_a_search_is_shared_across_query_styles():
    """
    The same question written two ways is one search

    A leaf stores its query canonically whatever style it was written in, so the
    style cannot be what decides whether two leaves are searched for separately.
    """
    req = a_requirement(
        all_of(
            leaf(Query(project="CMIP6", variable="tas"), "canonical"),
            leaf(QueryCMIP6(variable_id="tas"), "cmip6-style"),
        )
    )

    (only,) = to_search_plan(req).leaves

    assert only.roles == ("canonical", "cmip6-style")


def test_leaves_which_differ_only_in_home_are_not_merged():
    """
    A facet named directly and the same facet in `other_terms` are two searches

    They ask a catalogue the same question, and they build *different* requests: an
    `other_terms` key reaches the API spelled exactly as written, where a declared
    facet is translated. Merging them would silently drop one of the two searches.
    """
    req = a_requirement(
        all_of(
            leaf(Query(project="CMIP7", realm="atmos"), "declared"),
            leaf(
                Query(project="CMIP7", other_terms={"realm": ("atmos",)}),
                "escape-hatch",
            ),
        )
    )

    plan = to_search_plan(req)

    assert [each.roles for each in plan.leaves] == [("declared",), ("escape-hatch",)]


def test_searches_come_back_in_tree_order():
    req = a_requirement(
        all_of(
            leaf(Query(project="CMIP7", variable="tas"), "tas"),
            all_of(
                leaf(Query(project="CMIP7", variable="rsdt"), "rsdt"),
                leaf(Query(project="CMIP7", variable="rlut"), "rlut"),
            ),
            leaf(Query(project="CMIP7", variable="rsut"), "rsut"),
        )
    )

    plan = to_search_plan(req)

    walked = [f"{prefix}{each.role}" for prefix, each in walk_leaves(req.tree)]
    assert [each.roles[0] for each in plan.leaves] == walked


def test_a_facet_set_twice_differently_is_refused_with_the_role_named():
    """
    A `where` which contradicts a leaf raises, and says which leaf

    `Requirement` runs the same check when it is built, so the factories cannot produce
    this -- but `model_copy(update=...)` can, and that is an ordinary pydantic call
    rather than a contrivance: it skips validation by design, and this repo uses it in
    three places. So the state is reachable without anyone doing anything unusual,
    which is why `to_search_plan` checks rather than trusting its input. Pinned because
    the error naming the role is the whole value of raising it here rather than later.
    """
    req = a_requirement(leaf(Query(project="CMIP7", variable="tas"), "control"))
    contradicting = req.model_copy(update={"where": to_canonical(Query(variable="pr"))})

    with pytest.raises(ConflictingFacetsError, match="control"):
        to_search_plan(contradicting)


def test_the_plan_is_project_agnostic():
    """
    A leaf naming no project is not this function's problem

    Refusing it is the caller's job, because which projects can be searched and how
    is a search-time choice. The plan just reports the query.
    """
    req = a_requirement(leaf(Query(variable="tas"), "tas"))

    (only,) = to_search_plan(req).leaves

    assert only.query.project == ()


def test_gcmagicc_includes_every_alternative_and_optional():
    # Which alternative a group will use, and whether an optional part is there,
    # depends on what exists, which is not known until it has been searched for. So
    # everything is searched for: GCMAGICC's shape, cut down to one of each node.
    variables = all_of(
        leaf(Query(variable="tas"), "tas"),
        any_of(
            leaf(Query(variable="rtmt"), "rtmt"),
            leaf(Query(variable="rlut"), "rlut"),
        ),
        optional(leaf(Query(variable="clt"), "clt")),
    )
    req = a_requirement(
        any_of(
            variables.where(Query(reporting_interval="day")),
            variables.where(Query(reporting_interval="mon")),
        )
    )

    searched = {
        (leaf_search.query.variable, leaf_search.query.reporting_interval)
        for leaf_search in to_search_plan(req).leaves
    }

    assert searched == {
        ((variable,), (interval,))
        for variable in ("tas", "rtmt", "rlut", "clt")
        for interval in ("day", "mon")
    }


def test_a_role_repeated_across_alternatives_asking_the_same_is_named_once():
    shared = leaf(Query(variable="tas"), "tas")
    req = a_requirement(
        any_of(
            all_of(shared, leaf(Query(variable="rtmt"), "rtmt")),
            all_of(shared, leaf(Query(variable="rlut"), "rlut")),
        )
    )

    plan = to_search_plan(req)

    assert [leaf_search.roles for leaf_search in plan.leaves] == [
        ("tas",),
        ("rtmt",),
        ("rlut",),
    ]


def test_a_lineage_inside_an_optional_part_is_planned():
    to_control = Ancestors(until=Query(experiment="piControl"), role="control")
    req = a_requirement(
        all_of(
            leaf(Query(variable="tas", experiment="historical"), "tas"),
            optional(
                leaf(
                    Query(variable="nbp", experiment="historical"), "nbp"
                ).with_lineage(to_control)
            ),
        )
    )

    plan = to_search_plan(req)

    assert [query.experiment for query in plan.ancestry_until] == [("piControl",)]


def test_carbon_closure():
    # Carbon closure's shape, cut down: the same needs in one scope per experiment.
    # A scope only renames, so the searches are those the leaves ask for, and the
    # roles which asked are the prefixed ones.
    needs = all_of(
        any_of(
            leaf(Query(variable="cLand"), "cLand"),
            all_of(
                leaf(Query(variable="cVeg"), "cVeg"),
                leaf(Query(variable="cSoil"), "cSoil"),
            ),
        ),
        leaf(Query(variable="rh"), "rh"),
    )
    req = a_requirement(
        all_of(
            scope("onepct", needs.where(Query(experiment="1pctCO2"))),
            optional(scope("historical", needs.where(Query(experiment="historical")))),
        )
    )

    planned = [
        (leaf_search.roles, leaf_search.query.experiment, leaf_search.query.variable)
        for leaf_search in to_search_plan(req).leaves
    ]

    assert planned == [
        (("onepct.cLand",), ("1pctCO2",), ("cLand",)),
        (("onepct.cVeg",), ("1pctCO2",), ("cVeg",)),
        (("onepct.cSoil",), ("1pctCO2",), ("cSoil",)),
        (("onepct.rh",), ("1pctCO2",), ("rh",)),
        (("historical.cLand",), ("historical",), ("cLand",)),
        (("historical.cVeg",), ("historical",), ("cVeg",)),
        (("historical.cSoil",), ("historical",), ("cSoil",)),
        (("historical.rh",), ("historical",), ("rh",)),
    ]


def test_two_scopes_asking_the_same_share_one_search():
    tas = leaf(Query(variable="tas", experiment="abrupt-4xCO2"), "tas")
    req = a_requirement(all_of(scope("one", tas), scope("two", tas)))

    (only,) = to_search_plan(req).leaves

    assert only.roles == ("one.tas", "two.tas")


TO_PICLIM_CONTROL = Sibling(query=Query(experiment="piClim-control"), role="control")


def test_erf_includes_sibling_query():
    # A sibling is found by matching facets, not by following links, so it has to be
    # searched for: the leaf's query, with the experiment swapped, under the role path
    # it fills.
    req = a_requirement(
        all_of(
            leaf(Query(variable="rsdt"), "rsdt"),
            leaf(Query(variable="rlut"), "rlut"),
        ).with_lineage(TO_PICLIM_CONTROL),
        where=QueryCMIP6(experiment_id="piClim-4xCO2", frequency="mon"),
    )

    plan = to_search_plan(req)

    assert [(each.roles, each.query.experiment) for each in plan.leaves] == [
        (("rsdt",), ("piClim-4xCO2",)),
        (("control.rsdt",), ("piClim-control",)),
        (("rlut",), ("piClim-4xCO2",)),
        (("control.rlut",), ("piClim-control",)),
    ]
    assert set_facets(plan.leaves[1].query) == {
        "experiment": ("piClim-control",),
        "project": ("CMIP6",),
        "reporting_interval": ("mon",),
        "variable": ("rsdt",),
    }
    assert plan.ancestry_until == ()


def test_siblings_of_several_experiments_share_one_search():
    # Every timeslice experiment has the same control, so asking for several of them
    # asks for piClim-control once per variable.
    req = a_requirement(
        leaf(Query(variable="rlut"), "rlut")
        .where(Query(experiment=("piClim-4xCO2", "piClim-aer")))
        .with_lineage(TO_PICLIM_CONTROL),
    )

    plan = to_search_plan(req)

    assert [each.roles for each in plan.leaves] == [("rlut",), ("control.rlut",)]
    assert plan.leaves[1].query.experiment == ("piClim-control",)


def test_a_sibling_asking_what_a_leaf_asks_joins_its_search():
    req = a_requirement(
        all_of(
            leaf(
                Query(variable="rlut", experiment="piClim-4xCO2"), "rlut"
            ).with_lineage(TO_PICLIM_CONTROL),
            leaf(Query(variable="rlut", experiment="piClim-control"), "baseline"),
        )
    )

    plan = to_search_plan(req)

    assert [each.roles for each in plan.leaves] == [
        ("rlut",),
        ("control.rlut", "baseline"),
    ]
