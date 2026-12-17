"""
Tests of the solver: filling a requirement's roles from a catalogue, group by group
"""

from __future__ import annotations

import pytest

from esmporium.datasets import TimeDelta, TimeStep
from esmporium.query import Query, QueryCanonical, QueryCMIP5
from esmporium.requirements import (
    Ancestors,
    Cardinality,
    Covers,
    ExplanationStatusNotOk,
    ExplanationStatusOk,
    FacetRank,
    InMemoryCatalogue,
    LineageStartsAtTargetError,
    MixedProjectFacetError,
    NotANodeError,
    ParentLookup,
    Pass,
    Requirement,
    UngroupableFacetError,
    UnmodelledFacetError,
    UnrankableFacetError,
    all_of,
    any_of,
    asked_facets,
    leaf,
    optional,
    requirement,
    scope,
    solve,
)
from esmporium.requirements.solve import (
    _STATUS_PHRASES,
    _Context,
    _eval_tree,
    _label,
    _lineage,
    facets_read,
    time_info_read,
)

from .catalogues import branched_at, catalogue_with_time_info, recorded_range

GROUP_BY = ("model", "variant_label")
"""What these tests use to group by, unless grouping is the point"""

MONTHLY = Query(reporting_interval="mon")
"""Facets a requirement adds to every leaf, set once rather than per leaf"""

READABLE_FACETS = {
    "project": "CMIP6",
    "model": "ModelA",
    "experiment": "historical",
    "variant_label": "r1i1p1f1",
    "variable": "tas",
    "reporting_interval": "mon",
    "grid_label": "gn",
    "processing_id": "Amon",
}
"""
Values for the facets these tests talk about, facet names in canonical language."""

ONLY_GROUP = tuple((facet, READABLE_FACETS[facet]) for facet in GROUP_BY)
"""The group every dataset below falls in, unless a test deliberately says otherwise"""

VARIABLES_TOGETHER = ("tas", "rsdt", "rlut")
"""
Variables an analysis needs at once, i.e. one leaf each under one `all_of`
"""


def tas_requirement(**overrides) -> Requirement:
    """Get a requirement for one dataset, for when the tree is not the point."""
    settings = {
        "name": "tas",
        "tree": leaf(Query(variable="tas"), "tas"),
        "group_by": GROUP_BY,
        **overrides,
    }

    return requirement(**settings)


def variables_together(variables=VARIABLES_TOGETHER, **overrides) -> Requirement:
    """
    Get a requirement whose leaves are all needed together, one per variable

    The role is the variable's own name, because when each leaf really is a
    different variable that is the clearest thing to call it.
    """
    settings = {
        "name": "variables-together",
        "tree": all_of(
            *(leaf(Query(variable=variable), variable) for variable in variables)
        ),
        "group_by": GROUP_BY,
        "where": MONTHLY,
        **overrides,
    }

    return requirement(**settings)


A_CONTEXT = _Context(
    requirement=tas_requirement(),
    catalogue=InMemoryCatalogue(entries=()),
    found={},
    needs_facets=frozenset(),
    needs_time_info=False,
    group={},
)
"""A context for calling the dispatch functions directly, when it does not matter"""


@pytest.fixture
def dataset(make_entry):
    """
    Get a factory for one stored dataset, with facet values a person can read

    Takes what `make_entry` takes: the entry's `id`, optionally `project_facets`,
    `other_terms` and `label`, and any facet to override.
    """

    def factory(entry_id, **facets):
        return make_entry(entry_id, **{**READABLE_FACETS, **facets})

    return factory


@pytest.fixture
def variables_catalogue(dataset):
    """
    Get a factory for a catalogue holding one dataset per variable, for one model
    """

    def factory(variables=VARIABLES_TOGETHER, **facets):
        return InMemoryCatalogue(
            entries=tuple(
                dataset(index, variable=variable, **facets)
                for index, variable in enumerate(variables, start=1)
            )
        )

    return factory


# ------------------------------------------------------------------------- satisfied


def test_all_satisfied(variables_catalogue):
    result = solve(variables_together(), variables_catalogue())

    assert list(result.satisfied) == [ONLY_GROUP]
    assert not (result.unsatisfied or result.ambiguous)

    group = result.satisfied[ONLY_GROUP]
    assert {role: group.one(role).variable for role in group.roles} == {
        "tas": "tas",
        "rsdt": "rsdt",
        "rlut": "rlut",
    }
    assert group.explanation.status is ExplanationStatusOk.SATISFIED


def test_required_variable_missing(variables_catalogue):
    result = solve(variables_together(), variables_catalogue(("tas", "rsdt")))

    assert not result.satisfied

    (tree_explanation,) = result.unsatisfied[ONLY_GROUP].explanation.parts
    parts = {part.subject: part for part in tree_explanation.parts}
    assert parts["rlut"].status is ExplanationStatusNotOk.UNSATISFIED

    # Where this message is pinned in full. The group is named on the leaf's own
    # line as well as on the block above it, because the group is filtered on the
    # entry rather than in the query: without it this line reads as "there is no
    # `rlut` at all", which is a different and here untrue statement.
    assert parts["rlut"].message == (
        "no dataset matches reporting_interval=mon, variable=rlut "
        "for model=ModelA, variant_label=r1i1p1f1"
    )


def test_a_role_always_holds_a_tuple(variables_catalogue):
    # The promise `Solution.roles` makes: one shape to handle, whatever the
    # cardinality, so that a reader never has to ask which it got.
    group = solve(variables_together(), variables_catalogue()).satisfied[ONLY_GROUP]

    assert all(isinstance(entries, tuple) for entries in group.roles.values())


def test_the_result_carries_the_requirement_it_solved(variables_catalogue):
    # What makes "has this become satisfiable?" a comparison of two results: the
    # hashes agreeing is how a reader knows both solves asked the same question.
    asked = variables_together()

    result = solve(asked, variables_catalogue())

    assert result.requirement.requirement_hash() == asked.requirement_hash()


# ------------------------------------------------------- groups: discovery and order


def test_group_by_variable_fans_out(dataset):
    # One leaf offering four variables, with `variable` grouped on: one group per
    # variable rather than one variable chosen. Only three were published, and the
    # fourth produces no group at all -- groups are discovered, never listed.
    per_field = requirement(
        name="per-field-analysis",
        tree=leaf(Query(variable=("tas", "pr", "rsdt", "rlut")), "field"),
        group_by=("model", "variable"),
        where=MONTHLY,
    )
    catalogue = InMemoryCatalogue(
        entries=tuple(
            dataset(index, variable=variable)
            for index, variable in enumerate(("tas", "pr", "rsdt"), start=1)
        )
    )

    result = solve(per_field, catalogue)

    assert [dict(key)["variable"] for key in result.satisfied] == ["pr", "rsdt", "tas"]
    assert not (result.unsatisfied or result.ambiguous)


def test_group_by_experiment_fans_out(dataset):
    scenarios = requirement(
        name="per-experiment-analysis",
        tree=leaf(Query(variable="tas", experiment=("historical", "ssp126")), "field"),
        group_by=("model", "experiment"),
        where=MONTHLY,
    )
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(1, experiment="historical"),
            dataset(2, experiment="ssp126"),
        )
    )

    result = solve(scenarios, catalogue)

    assert [dict(key)["experiment"] for key in result.satisfied] == [
        "historical",
        "ssp126",
    ]


def test_a_group_is_discovered_from_any_leaf(dataset):
    # The scenario has `tas` but no `rlut`, so no leaf finds the whole group. It is
    # still discovered, and reported unsatisfied, rather than quietly dropped: a
    # group nobody mentions is indistinguishable from an analysis nobody asked for.
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(1, experiment="historical", variable="tas"),
            dataset(2, experiment="historical", variable="rlut"),
            dataset(3, experiment="ssp126", variable="tas"),
        )
    )

    result = solve(
        variables_together(("tas", "rlut"), group_by=("model", "experiment")),
        catalogue,
    )

    assert [dict(key)["experiment"] for key in result.satisfied] == ["historical"]
    assert [dict(key)["experiment"] for key in result.unsatisfied] == ["ssp126"]


def test_groups_come_out_in_a_stable_order(dataset):
    # Sorted, so that solving twice produces the same explanation and a
    # difference between them means the data changed. `None` is a real value here --
    # CMIP5 has no concept of a grid -- and sorts as though it were empty.
    grouped_on_grid = requirement(
        name="per-grid",
        tree=leaf(Query(variable="tas"), "tas"),
        group_by=("model", "grid_label"),
    )
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(1, grid_label="gr"),
            dataset(2, grid_label=None),
            dataset(3, grid_label="gn"),
        )
    )

    result = solve(grouped_on_grid, catalogue)

    assert [dict(key)["grid_label"] for key in result.satisfied] == [None, "gn", "gr"]
    assert "[satisfied] model=ModelA, grid_label=None" in result.explain()


def test_every_group_lands_in_exactly_one_bucket(dataset):
    # The invariant `SolveResult` states: every group which was discovered appears
    # in exactly one of the three mappings. One catalogue, one group of each kind.
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(1, experiment="historical", variable="tas"),
            dataset(2, experiment="historical", variable="rlut"),
            dataset(3, experiment="ssp126", variable="tas"),
            dataset(4, experiment="ssp585", variable="tas", grid_label="gn"),
            dataset(5, experiment="ssp585", variable="tas", grid_label="gr"),
            dataset(6, experiment="ssp585", variable="rlut"),
        )
    )

    result = solve(
        variables_together(("tas", "rlut"), group_by=("model", "experiment")),
        catalogue,
    )

    # Every bucket there is, so that this stays a statement about the groups being
    # partitioned rather than about three of the four mappings.
    buckets = (
        result.satisfied,
        result.unsatisfied,
        result.ambiguous,
        result.couldnt_answer,
    )
    keys = [key for bucket in buckets for key in bucket]
    assert len(keys) == len(set(keys)) == 3
    assert [[dict(key)["experiment"] for key in bucket] for bucket in buckets] == [
        ["historical"],
        ["ssp126"],
        ["ssp585"],
        [],
    ]


# --------------------------------------------------------------- ambiguity and rank


def test_ambiguous_grids_and_rank(dataset):
    # The same data published on two grids. Nothing in the requirement says which
    # to take, so the solver refuses to guess and says what would settle it.
    catalogue = InMemoryCatalogue(
        entries=(dataset(1, grid_label="gn"), dataset(2, grid_label="gr"))
    )

    ambiguous = solve(tas_requirement(), catalogue)
    preferred = solve(
        tas_requirement(rank=(FacetRank("grid_label", ("gn", "gr")),)), catalogue
    )

    assert list(ambiguous.ambiguous) == [ONLY_GROUP]

    (explanation,) = ambiguous.ambiguous[ONLY_GROUP].explanation.parts
    assert (explanation.subject, explanation.status) == (
        "tas",
        ExplanationStatusNotOk.AMBIGUOUS,
    )

    # Where this message is pinned in full. All three ways out are offered,
    # because which one is right is the user's judgement and not something the
    # solver can work out. The entries are interpolated rather than written out,
    # so the pin is on the wording and not on `make_entry`'s labels.
    first, second = catalogue.entries
    assert explanation.message == (
        "2 candidates, differing in 'grid_label': "
        f"#{first.id} "
        f"({first.id_project_specific!r}, v{first.version}) with grid_label='gn', "
        f"#{second.id} "
        f"({second.id_project_specific!r}, v{second.version}) with grid_label='gr'. "
        "Nothing was given to choose between them: set `rank` on the "
        "requirement (e.g. `rank=(FacetRank('grid_label', (...)),)`), narrow the "
        "query, or use `cardinality=Cardinality.ALL` to keep them all."
    )

    assert preferred.satisfied[ONLY_GROUP].one("tas").grid_label == "gn"


def test_ambiguity_names_the_unevaluated_constraints(dataset):
    # A check judges the dataset which was chosen, and in a tie nothing is, so the
    # checks never run. Saying so is the whole of what makes the ambiguity actionable:
    # one of these two candidates may well be the one that would have passed, and
    # without this the user has no way to know a check was even involved.
    class Enough:
        def evaluate(self, view, catalogue):
            raise NotImplementedError

    checked = tas_requirement(
        tree=leaf(Query(variable="tas"), "tas").with_constraints(Enough())
    )
    catalogue = InMemoryCatalogue(
        entries=(dataset(1, grid_label="gn"), dataset(2, grid_label="gr"))
    )

    result = solve(checked, catalogue)

    assert list(result.ambiguous) == [ONLY_GROUP]
    (explanation,) = result.ambiguous[ONLY_GROUP].explanation.parts
    assert "'Enough' was not evaluated" in explanation.message
    assert "may well be the one that passes" in explanation.message


def test_an_ambiguity_with_no_constraints_says_nothing_about_them(dataset):
    # The counterpart, because a sentence about checks in a requirement which has none
    # would be noise in the message every user sees most often.
    catalogue = InMemoryCatalogue(
        entries=(dataset(1, grid_label="gn"), dataset(2, grid_label="gr"))
    )

    result = solve(tas_requirement(), catalogue)

    (explanation,) = result.ambiguous[ONLY_GROUP].explanation.parts
    assert "not evaluated" not in explanation.message


def test_ambiguous_despite_rank_says_what_was_ranked(dataset):
    # Both candidates are on the preferred grid, so `prefer` ranked them equally
    # and the tie survives. The message has to say that, rather than repeat the
    # advice to set a `rank` which is already set.
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(1, institution="InstA"),
            dataset(2, institution="InstB"),
        )
    )

    result = solve(
        tas_requirement(rank=(FacetRank("grid_label", ("gn", "gr")),)), catalogue
    )

    assert list(result.ambiguous) == [ONLY_GROUP]

    # Where this message is pinned in full.
    (explanation,) = result.ambiguous[ONLY_GROUP].explanation.parts
    first, second = catalogue.entries
    assert explanation.message == (
        "2 candidates, differing in 'institution': "
        f"#{first.id} "
        f"({first.id_project_specific!r}, v{first.version}) "
        "with institution='InstA', "
        f"#{second.id} "
        f"({second.id_project_specific!r}, v{second.version}) "
        "with institution='InstB'. "
        "Ranking by grid_label: 'gn', then 'gr' did not narrow this to one, since "
        "the candidates left over rank equally: add a ranker for what they differ "
        "on, or narrow the query."
    )


def test_candidates_which_agree_on_every_facet(dataset, reads_everything):
    # Two rows our dataset model cannot tell apart on any facet. No `rank` and no
    # query could choose between them, so the message says so instead of advising
    # something which cannot be done. Built by hand here: ingestion refuses this
    # pair, so a database-backed catalogue cannot produce it.
    #
    # Solved against a catalogue which reads everything, because that is the premise
    # this message rests on: nothing was left unread, so the facet which tells these
    # apart really is missing rather than merely unlooked-at. The other case is
    # `test_an_ambiguity_among_lean_candidates_says_what_was_read`.
    catalogue = InMemoryCatalogue(
        entries=(dataset(1, label="one"), dataset(2, label="two"))
    )

    result = solve(tas_requirement(), reads_everything(catalogue))

    # Where this message is pinned in full. It points at the issue tracker rather
    # than at the user, because the facet which tells these apart exists and did not
    # reach the solver, and it does not advise picking one by ID, which is advice
    # `CatalogueEntry.facet` could not answer and so could not be followed.
    (explanation,) = result.ambiguous[ONLY_GROUP].explanation.parts
    first, second = catalogue.entries
    assert explanation.message == (
        "2 candidates which agree on every facet, so no facet can choose between "
        f"them: #{first.id} ({first.id_project_specific!r}, v{first.version}), "
        f"#{second.id} "
        f"({second.id_project_specific!r}, v{second.version}). They differ only in "
        "their project-specific ID, which cannot be used to break a tie."
        "This should not happen: datasets agreeing on every column are stored "
        "separately only when their project-specific IDs differ, so the facet which "
        "tells these apart exists but has not reached the solver. Please raise an "
        "issue at https://github.com/esmporium/esmporium/issues quoting the message "
        "above. `cardinality=Cardinality.ALL` keeps them all in the meantime."
    )


def test_a_value_not_in_a_facet_rank_ranks_behind_one_that_is(dataset):
    # A ranker says which is better, not which is allowed, so an unlisted value is
    # ranked last rather than dropped -- and it still wins when nothing beats it.
    catalogue = InMemoryCatalogue(
        entries=(dataset(1, grid_label="gn"), dataset(2, grid_label="gr"))
    )

    listed_second = solve(
        tas_requirement(rank=(FacetRank("grid_label", ("gr",)),)), catalogue
    )
    nothing_listed = solve(
        tas_requirement(rank=(FacetRank("grid_label", ("gm",)),)), catalogue
    )

    assert listed_second.satisfied[ONLY_GROUP].one("tas").grid_label == "gr"
    # Neither value is listed, so neither is preferred and the tie is untouched.
    assert list(nothing_listed.ambiguous) == [ONLY_GROUP]


def test_rank_applies_every_ranker_it_holds(dataset):
    # Two facets, each doing part of the work: the grid rules one candidate out and
    # the table rules out another, which is only true if both are applied.
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(1, grid_label="gn", processing_id="AERmon"),
            dataset(2, grid_label="gn", processing_id="Amon"),
            dataset(3, grid_label="gr", processing_id="Amon"),
        )
    )

    result = solve(
        tas_requirement(
            rank=(
                FacetRank("grid_label", ("gn", "gr")),
                FacetRank("processing_id", ("Amon", "AERmon")),
            )
        ),
        catalogue,
    )

    assert result.satisfied[ONLY_GROUP].one("tas").id == 2


def test_differing_facets_only_names_what_every_candidate_knows(
    dataset, reads_everything
):
    # `realm` is in one candidate's `project_facets` and not the other's, so the two
    # would read as differing on it when really one of them just does not record it.
    # Only the facets every candidate knows are compared, so that the message names
    # something `rank` could actually act on.
    #
    # Against a catalogue which reads everything, because this is about which of the
    # facets in hand get named, and `tas_requirement` names neither of these two -- a
    # solve which was told what to read would have neither in hand to choose between.
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(1, project_facets={"product": "output1", "realm": "atmos"}),
            dataset(2, project_facets={"product": "output2"}),
        )
    )

    rendered = solve(tas_requirement(), reads_everything(catalogue)).explain()

    assert "differing in 'product'" in rendered
    assert "realm" not in rendered


# ------------------------------------------------------- cardinality=Cardinality.ALL


def test_cardinality_all_keeps_every_candidate(dataset):
    # The same tie as `test_ambiguous_grids_and_rank`, with the requirement
    # saying it is not a tie: the analysis wants the spread across candidates.
    catalogue = InMemoryCatalogue(
        entries=(dataset(1, grid_label="gn"), dataset(2, grid_label="gr"))
    )

    result = solve(tas_requirement(cardinality=Cardinality.ALL), catalogue)

    assert not result.ambiguous
    # In the order the catalogue gave them, so the result is reproducible.
    assert [entry.id for entry in result.satisfied[ONLY_GROUP].roles["tas"]] == [1, 2]


def test_one_refuses_a_role_holding_several(dataset):
    catalogue = InMemoryCatalogue(
        entries=(dataset(1, grid_label="gn"), dataset(2, grid_label="gr"))
    )
    solved = solve(tas_requirement(cardinality=Cardinality.ALL), catalogue)
    group = solved.satisfied[ONLY_GROUP]

    # The whole message, pinned once, here: `solve.py` raises it and nothing else
    # tests it, so this is the one place it is written out. `match=` is
    # `re.search`, so it could not notice text added to either end; this can.
    with pytest.raises(ValueError) as excinfo:
        group.one("tas")

    assert str(excinfo.value) == (
        "'tas' holds 2 datasets, so there is no single one to return. "
        "Read `roles` directly (solving with `cardinality=Cardinality.ONE` may also "
        "fix this)."
    )


def test_one_raises_for_an_unknown_role(dataset):
    # A role the requirement never had. `KeyError` rather than `None`, because a
    # missing role is a mistake in whatever asked, not an answer.
    result = solve(tas_requirement(), InMemoryCatalogue(entries=(dataset(1),)))
    solution = result.satisfied[ONLY_GROUP]

    with pytest.raises(KeyError, match="junk_key"):
        solution.one("junk_key")


# -------------------------------------------------------------------------- all_of


def test_every_child_is_evaluated(variables_catalogue):
    # Nothing short-circuits: the explanation says everything which is wrong with
    # the group, rather than the first thing, because a user reading it wants to
    # know what to go and look for in one trip.
    result = solve(variables_together(), variables_catalogue(("tas",)))

    rendered = result.unsatisfied[ONLY_GROUP].explanation.render()
    assert "[satisfied] tas" in rendered
    assert "[unsatisfied] rsdt" in rendered
    assert "[unsatisfied] rlut" in rendered


def test_unsatisfied_wins_over_ambiguous(dataset):
    # A group missing a dataset cannot be satisfied however the ambiguity is settled,
    # so the missing dataset is the honest headline -- and the ambiguity is still
    # reported, because nothing was skipped to decide that.
    catalogue = InMemoryCatalogue(
        entries=(dataset(1, grid_label="gn"), dataset(2, grid_label="gr"))
    )

    result = solve(variables_together(("tas", "rlut")), catalogue)

    assert list(result.unsatisfied) == [ONLY_GROUP]
    assert not result.ambiguous
    rendered = result.unsatisfied[ONLY_GROUP].explanation.render()
    assert "[ambiguous] tas" in rendered
    assert "[unsatisfied] rlut" in rendered


def test_the_label_names_the_roles_below_it(dataset):
    # Which node this is, said in terms of the roles under it. Nesting does not
    # show in the name, because what a reader needs is what the node is for.
    nested = requirement(
        name="nested",
        tree=all_of(
            leaf(Query(variable="tas"), "tas"),
            all_of(leaf(Query(variable="rlut"), "rlut")),
        ),
        group_by=GROUP_BY,
    )

    entry = dataset(1)

    rendered = solve(nested, InMemoryCatalogue(entries=(entry,))).explain()

    # The whole message, so the label can be read where a reader meets it. The
    # inner `all_of(rlut)` is indented beneath the outer `all_of(tas & rlut)`, so
    # the nesting shows in the shape of the block while neither label spells it
    # out. The entry is interpolated, so the pin is on the wording rather than on
    # `make_entry`'s labels.
    assert rendered == (
        "Requirement 'nested', grouped by 'model' and 'variant_label':\n"
        "\n"
        "[unsatisfied] model=ModelA, variant_label=r1i1p1f1\n"
        "  [unsatisfied] all_of(tas & rlut)\n"
        f"    [satisfied] tas: #{entry.id} "
        f"({entry.id_project_specific!r}, v{entry.version})\n"
        "    [unsatisfied] all_of(rlut)\n"
        "      [unsatisfied] rlut: no dataset matches variable=rlut "
        "for model=ModelA, variant_label=r1i1p1f1"
    )


@pytest.mark.parametrize(
    "dispatch",
    [
        pytest.param(_label, id="_label"),
        pytest.param(lambda node: _eval_tree(node, A_CONTEXT, ""), id="_eval"),
    ],
)
def test_the_dispatchers_refuse_a_non_node(dispatch):
    # The dispatch functions in this module end in a raise rather than falling
    # through, so a node type added later without a branch here fails loudly
    # instead of being skipped. Called directly, because a `Requirement` would
    # never hold such a tree.
    # A fragment, not the whole message: the error belongs to `tree.py` and
    # `test_tree.py` spells it out. What is tested here is that this module's
    # dispatchers raise it too.
    with pytest.raises(NotANodeError, match="Expected a node"):
        dispatch("some string")


# ------------------------------------------------------------------------ explain()


def test_explanation_is_readable(variables_catalogue):
    result = solve(variables_together(), variables_catalogue(("tas", "rsdt")))

    lines = result.explain().splitlines()

    # The title names the requirement, because the blocks name only their group:
    # two requirements solved against the same catalogue are otherwise
    # indistinguishable once the output is pasted somewhere else.
    assert lines[0] == (
        "Requirement 'variables-together', grouped by 'model' and 'variant_label':"
    )
    assert lines[2] == "[unsatisfied] model=ModelA, variant_label=r1i1p1f1"
    assert lines[3] == "  [unsatisfied] all_of(tas & rsdt & rlut)"
    assert lines[4].startswith("    [satisfied] tas: #1 ")


def test_explain_says_why_when_no_group_was_discovered():
    # An empty string would read as a bug, so the answer says why there is nothing
    # to show, and what was asked for, which is where the mistake usually is.
    rendered = solve(variables_together(), InMemoryCatalogue(entries=())).explain()

    # Where this message is pinned in full: it is the whole of `explain()` in this
    # case, so there is no group block for the wording to sit beside.
    assert rendered == (
        "No groups were discovered, so nothing was solved: no dataset in the "
        "catalogue matched any leaf of requirement 'variables-together'. A group "
        "is discovered from the candidates the leaves find, grouped by 'model' "
        "and 'variant_label', so no candidates means no groups. The leaves asked "
        "for: tas (reporting_interval=mon, variable=tas); "
        "rsdt (reporting_interval=mon, variable=rsdt); "
        "rlut (reporting_interval=mon, variable=rlut)."
    )


def test_explain_covers_every_group(dataset):
    # One block per group, whichever bucket it went into, in the same sorted order
    # the buckets themselves use.
    grouped_on_grid = requirement(
        name="per-grid",
        tree=leaf(Query(variable="tas"), "tas"),
        group_by=("model", "grid_label"),
    )
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(1, grid_label="gr"),
            dataset(2, grid_label="gn", label="first-gn"),
            dataset(3, grid_label="gn", label="second-gn"),
        )
    )

    rendered = solve(grouped_on_grid, catalogue).explain()

    assert [line for line in rendered.splitlines() if line.startswith("[")] == [
        "[ambiguous] model=ModelA, grid_label=gn",
        "[satisfied] model=ModelA, grid_label=gr",
    ]


# -------------------------------------------------------------------------- errors


@pytest.mark.parametrize("field_name", ["group_by", "rank"])
def test_a_facet_we_do_not_model_is_refused_when_the_requirement_is_built(field_name):
    # A typo needs no catalogue to spot, so it is refused where it was written rather
    # than carried into somebody else's solve. A fragment plus the attributes, not the
    # whole message: `test_tree.py` owns the wording.
    named = {
        "group_by": ("model", "prodcut"),
        "rank": (FacetRank("prodcut", ("output1",)),),
    }

    with pytest.raises(UnmodelledFacetError, match="prodcut") as excinfo:
        tas_requirement(**{field_name: named[field_name]})

    assert excinfo.value.facets == ("prodcut",)
    assert excinfo.value.field_name == field_name


def test_a_modelled_facet_nothing_records_cannot_be_grouped_on(dataset):
    # `activity` is a facet we model and store only in the raw search documents, so a
    # catalogue whose documents never carried it cannot be grouped on it. No group can
    # be formed, so this raises rather than reporting a group of `None`.
    with pytest.raises(UngroupableFacetError, match="activity") as excinfo:
        solve(
            tas_requirement(group_by=("model", "activity")),
            InMemoryCatalogue(entries=(dataset(1),)),
        )

    assert excinfo.value.facets == ("activity",)
    assert excinfo.value.candidates == 1


def test_a_modelled_facet_nothing_records_cannot_break_a_tie(dataset):
    # `rank` is only read when there is a tie, so this is raised lazily: two
    # candidates and nothing able to answer for the facet meant to separate them.
    with pytest.raises(UnrankableFacetError, match="activity") as excinfo:
        solve(
            tas_requirement(rank=(FacetRank("activity", ("CMIP",)),)),
            InMemoryCatalogue(
                entries=(dataset(1, grid_label="gn"), dataset(2, grid_label="gr"))
            ),
        )

    assert excinfo.value.facets == ("activity",)
    assert excinfo.value.candidates == 2


def test_a_facet_nothing_records_in_a_leaf_query_finds_nothing(dataset):
    # Not an error, unlike the two above, and the asymmetry is the point. A query
    # naming a facet nothing records is a question whose answer is "nothing", which is
    # a fact about the data; a grouping on one cannot produce groups at all.
    asked = tas_requirement(tree=leaf(Query(variable="tas", activity="CMIP"), "tas"))

    result = solve(asked, InMemoryCatalogue(entries=(dataset(1),)))

    assert not result.satisfied
    assert not result.unsatisfied
    assert not result.ambiguous


# ------------------------------------- project-specific facets across projects


def test_a_project_specific_group_facet_across_projects_stops(dataset):
    # `product` is CMIP5's, so over a catalogue holding CMIP5 and CMIP6 every CMIP6
    # dataset would land in one group keyed `product=None`. That is either exactly
    # what was meant or a silent accident, so we stop rather than guess.
    mixed = InMemoryCatalogue(
        entries=(
            dataset(1, project="CMIP5", project_facets={"product": "output1"}),
            dataset(2, project="CMIP6", model="ModelB"),
        )
    )

    with pytest.raises(MixedProjectFacetError, match="product") as excinfo:
        solve(tas_requirement(group_by=("product",)), mixed)

    # A `NotImplementedError`, because the requirement is a fair thing to want and the
    # answer is "not yet" rather than "no".
    assert isinstance(excinfo.value, NotImplementedError)
    assert excinfo.value.facets == ("product",)
    assert (excinfo.value.knowing, excinfo.value.total) == (1, 2)
    assert excinfo.value.field_name == "group_by"


def test_grouping_by_project_too_allows_a_project_specific_facet(dataset):
    # The way through, and the reason it works: each group then holds one project, so
    # the facet is answerable throughout it and the `None` group is the group for the
    # projects which do not have the facet rather than an accident.
    mixed = InMemoryCatalogue(
        entries=(
            dataset(1, project="CMIP5", project_facets={"product": "output1"}),
            dataset(2, project="CMIP6", model="ModelB"),
        )
    )

    result = solve(tas_requirement(group_by=("project", "product")), mixed)

    assert sorted(result.satisfied) == [
        (("project", "CMIP5"), ("product", "output1")),
        (("project", "CMIP6"), ("product", None)),
    ]


def test_a_project_specific_facet_every_candidate_knows_is_allowed(dataset):
    """
    Two projects which both declare the facet group fine

    The case a "do the datasets span more than one project?" test would wrongly refuse:
    CMIP6 and CMIP6Plus both declare `sub_experiment_id`, so every candidate can
    answer for it and there is nothing undecided. What matters is what the candidates
    know, not where they came from.
    """
    both = InMemoryCatalogue(
        entries=(
            dataset(1, project="CMIP6", project_facets={"sub_experiment_id": "none"}),
            dataset(
                2,
                project="CMIP6Plus",
                model="ModelB",
                project_facets={"sub_experiment_id": "none"},
            ),
        )
    )

    result = solve(tas_requirement(group_by=("sub_experiment_id",)), both)

    # One group, which is then ambiguous because two datasets fill the one role --
    # an ordinary outcome, and the point is that it was reached rather than refused.
    assert list(result.ambiguous) == [(("sub_experiment_id", "none"),)]


def test_a_project_specific_rank_facet_across_projects_stops(dataset):
    # Worse here than for grouping, which is why `FacetRank` gets the same check. An
    # unlisted value ranks behind every listed one, so a `product` ranking would rank
    # every CMIP6 dataset last purely for not having `product` -- quietly turning it
    # into "prefer CMIP5", with nothing in the result to show it. Lazy like the rest
    # of ranking: only reached because there is a tie.
    tie = InMemoryCatalogue(
        entries=(
            dataset(1, project="CMIP6"),
            dataset(2, project="CMIP5", project_facets={"product": "output2"}),
        )
    )

    with pytest.raises(MixedProjectFacetError, match="product") as excinfo:
        solve(tas_requirement(rank=(FacetRank("product", ("output2",)),)), tie)

    assert excinfo.value.field_name == "rank"


def test_partial_coverage_of_a_canonical_facet_is_still_allowed(dataset):
    # The restriction to *project-specific* facets, guarded. `realm` is canonical and
    # has no column, so partial coverage is ordinary -- two mirrors of one project
    # return different fields, and a multi-valued facet is recorded as nothing at all.
    # One `None` group is the honest answer there, so this must not be refused.
    partial = InMemoryCatalogue(
        entries=(
            dataset(1, project_facets={"realm": "atmos"}),
            dataset(2, model="ModelB"),
        )
    )

    result = solve(tas_requirement(group_by=("realm",)), partial)

    assert sorted(result.satisfied, key=lambda key: [v or "" for _, v in key]) == [
        (("realm", None),),
        (("realm", "atmos"),),
    ]


def test_an_unmodelled_group_facet_nothing_records_is_one_group(dataset):
    # The escape hatch is never checked, which is what being an escape hatch means. So
    # unlike `group_by`, a name here which nothing records does not raise: every
    # dataset answers `None` and they all land in the one group.
    asked = tas_requirement(
        group_by=("model",), group_by_other_terms=("cordex-cmip6:driving_source_id",)
    )

    result = solve(asked, InMemoryCatalogue(entries=(dataset(1),)))

    assert list(result.satisfied) == [
        (("model", "ModelA"), ("cordex-cmip6:driving_source_id", None))
    ]


# ------------------------------------------------------- project-specific facets


def test_project_specific_facets_come_from_the_catalogue(dataset):
    # CMIP5's `product` has no column, so the catalogue answers for it out of each
    # entry's `project_facets`. That is what lets a requirement match, group and
    # rank on it, which is the whole contract between the solver and a catalogue.
    cmip5 = requirement(
        name="cmip5",
        tree=leaf(QueryCMIP5(variable="tas", product="output1"), "tas"),
        group_by=("model", "product"),
    )
    wanted = dataset(1, project="CMIP5", project_facets={"product": "output1"})
    other = dataset(2, project="CMIP5", project_facets={"product": "output2"})

    result = solve(cmip5, InMemoryCatalogue(entries=(wanted, other)))

    assert list(result.satisfied) == [(("model", "ModelA"), ("product", "output1"))]
    chosen = result.satisfied[(("model", "ModelA"), ("product", "output1"))].one("tas")
    assert chosen.id == wanted.id
    # And the facet itself came through, which is the half that matters here: the
    # requirement names `product`, so a solve loads it.
    assert chosen.facet("product") == "output1"


# ---------------------------------------------- asking the catalogue, and what it reads


class SpyCatalogue:
    """
    A catalogue which records every lookup and then answers like any other

    The only call-recording double in these tests, and it exists because what is
    worth asserting here is not the answer but how often it was asked for.
    """

    def __init__(self, catalogue):
        self.catalogue = catalogue
        self.calls = []

    def find(
        self,
        query,
        *,
        allow_retracted=False,
        needs_facets=None,
        needs_time_info=False,
        **versions,
    ):
        """Find every dataset which matches a query, recording what was asked"""
        asked = asked_facets(query)
        self.calls.append(
            (
                tuple(sorted(asked.modelled.items())),
                tuple(sorted(asked.literal.items())),
                allow_retracted,
                None if needs_facets is None else frozenset(needs_facets),
            )
        )

        return self.catalogue.find(
            query,
            allow_retracted=allow_retracted,
            needs_facets=needs_facets,
            needs_time_info=needs_time_info,
            **versions,
        )

    def resolve(self, ref):
        """Resolve a ref, as the catalogue wrapped does"""
        return self.catalogue.resolve(ref)


def test_each_leaf_is_looked_up_once_however_many_groups_there_are(dataset):
    """
    A solve asks one lookup per leaf, not one per leaf per group

    A leaf's candidates do not depend on the group, so the lookups which used to be
    repeated once per group were the same question every time. Four models here, so
    the old shape would have been two leaves times five.
    """
    spy = SpyCatalogue(
        InMemoryCatalogue(
            entries=tuple(
                dataset(
                    index + 1,
                    model=model,
                    variable=variable,
                    label=f"{model}-{variable}",
                )
                for index, (model, variable) in enumerate(
                    (model, variable)
                    for model in ("A", "B", "C", "D")
                    for variable in ("tas", "rlut")
                )
            )
        )
    )
    req = requirement(
        name="pair",
        tree=all_of(
            leaf(Query(variable="tas"), "tas"), leaf(Query(variable="rlut"), "rlut")
        ),
        group_by=("model",),
    )

    result = solve(req, spy)

    assert len(result.satisfied) == 4
    assert len(spy.calls) == 2


def test_two_leaves_asking_the_same_question_share_one_lookup(dataset):
    """One question, one lookup, however many roles it fills"""
    spy = SpyCatalogue(InMemoryCatalogue(entries=(dataset(1),)))
    req = requirement(
        name="twice",
        tree=all_of(
            leaf(Query(variable="tas"), "first"), leaf(Query(variable="tas"), "second")
        ),
        group_by=GROUP_BY,
    )

    solve(req, spy)

    assert len(spy.calls) == 1


def test_the_same_facet_in_other_terms_is_a_different_question(dataset):
    """
    A facet we model and the same name in `other_terms` do not share a lookup

    They are different questions -- one is matched against the facets we model, the
    other against a document's own spelling -- so sharing an answer would be wrong
    rather than merely surprising.
    """
    spy = SpyCatalogue(InMemoryCatalogue(entries=(dataset(1),)))
    req = requirement(
        name="both-spellings",
        tree=all_of(
            leaf(Query(variable="tas"), "modelled"),
            leaf(Query(other_terms={"variable": ("tas",)}), "literal"),
        ),
        group_by=GROUP_BY,
    )

    solve(req, spy)

    assert len(spy.calls) == 2


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        pytest.param({}, set(), id="nothing-extra"),
        # Added to the usual grouping rather than replacing it, so that one baseline
        # holds for every case here.
        pytest.param(
            {"group_by": (*GROUP_BY, "experiment")}, {"experiment"}, id="group_by"
        ),
        pytest.param(
            {"group_by_other_terms": ("cordex-cmip6:driving_source_id",)},
            {"cordex-cmip6:driving_source_id"},
            id="group_by_other_terms",
        ),
        pytest.param(
            {"rank": (FacetRank("grid_label", ("gn",)),)}, {"grid_label"}, id="rank"
        ),
        pytest.param(
            {"rank": (FacetRank("mip_era", ("CMIP6",), other_terms=True),)},
            {"mip_era"},
            id="rank_other_terms",
        ),
        pytest.param(
            {"allow_retracted": True}, set(), id="allow-retracted-names-no-facet"
        ),
    ],
)
def test_a_solve_asks_for_every_facet_the_requirement_names(
    dataset, overrides, expected
):
    """
    Each place a requirement can name a facet reaches the lookup

    The baseline is what `tas_requirement` already names -- its leaf's `variable` and
    its `group_by` -- and each case adds one facet in one place. `versions` adds
    nothing, which is the one entry here that is an assertion about something *not*
    happening.
    """
    spy = SpyCatalogue(InMemoryCatalogue(entries=(dataset(1),)))
    baseline = {"variable", *GROUP_BY}

    solve(tas_requirement(**overrides), spy)

    (call,) = spy.calls
    assert call[-1] == frozenset(baseline | expected)


def test_a_solve_gives_the_same_answer_with_the_documents_read(
    dataset, reads_everything
):
    """
    Naming what will be read does not change what a solve decides

    The in-memory twin of
    `test_skipping_the_documents_does_not_change_a_solve` in
    `tests/unit/db/test_database_catalogue.py`, and the cheaper of the two: the
    in-memory catalogue honours `needs_facets`, so the two shapes can be compared with
    no database at all.
    """
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(1, grid_label="gn", project_facets={"realm": "atmos"}),
            dataset(2, grid_label="gr", project_facets={"realm": "ocean"}),
        )
    )
    req = tas_requirement(rank=(FacetRank("grid_label", ("gn", "gr")),))

    narrowed = solve(req, catalogue)
    everything = solve(req, reads_everything(catalogue))

    assert set(narrowed.satisfied) == set(everything.satisfied)
    assert narrowed.satisfied[ONLY_GROUP].one("tas").id == (
        everything.satisfied[ONLY_GROUP].one("tas").id
    )
    assert narrowed.explain() == everything.explain()
    # Not vacuous: the two solves really did read different amounts.
    assert narrowed.satisfied[ONLY_GROUP].one("tas").facets_loaded is not None
    assert everything.satisfied[ONLY_GROUP].one("tas").facets_loaded is None


def test_an_ambiguity_among_lean_candidates_says_what_was_read(dataset):
    """
    A tie nothing in hand can break says what was read rather than blaming us

    The candidates differ only in a facet no column holds and the requirement names
    none, so it was never loaded. The honest report is that nothing was looked at
    which could tell them apart, not the "this should not happen" of
    `test_candidates_which_agree_on_every_facet`, which rests on everything having
    been read.
    """
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(1, label="one", project_facets={"realm": "atmos"}),
            dataset(2, label="two", project_facets={"realm": "ocean"}),
        )
    )

    result = solve(tas_requirement(), catalogue)

    (explanation,) = result.ambiguous[ONLY_GROUP].explanation.parts
    assert "agree on every facet this solve read" in explanation.message
    assert "may exist and simply not have been looked at" in explanation.message
    assert "`cardinality=Cardinality.ALL`" in explanation.message
    # The facets it did read are named, so the reader can see what to add to.
    assert "'variant_label'" in explanation.message
    # And it does not send them to the issue tracker for an optimisation working.
    assert "should not happen" not in explanation.message
    assert "raise an issue" not in explanation.message


# --------------------------------------------------------------------------- lineage

CONTROL = ("piControl", "esm-piControl")
"""Both spellings of the unforced run, since which one a model published varies"""

TO_CONTROL = Ancestors(until=Query(experiment=CONTROL), role="control")
"""Trace a dataset back to the control its simulation branched from"""

HISTORICAL_TAS = Query(variable="tas", experiment="historical")
"""The child dataset these tests trace back, unless the child is the point"""


def traced(child=HISTORICAL_TAS, lineage=TO_CONTROL, **overrides) -> Requirement:
    """
    Get a requirement for one dataset, traced back along a lineage

    `child` has to pin the dataset the lineage hangs off well enough to exclude its
    own ancestors, which is why it names an experiment: a parent is the same variable
    as its child, so a query which asked only for `tas` would find the control too and
    the leaf would be ambiguous before any lineage was followed.
    """
    settings = {"group_by": GROUP_BY, **overrides}

    return requirement(
        name="traced", tree=leaf(child, "field").with_lineage(lineage), **settings
    )


def test_a_lineage_fills_a_role_under_its_own_name(dataset):
    child, control = dataset(1), dataset(2, experiment="piControl")
    catalogue = InMemoryCatalogue(entries=(child, control), parents={1: 2, 2: None})

    (group,) = solve(traced(), catalogue).satisfied.values()

    assert sorted(group.roles) == ["control.field", "field"]
    # By ID, because a solve hands back entries narrowed to the facets it was
    # told it would read, so they are not the objects the catalogue was given.
    assert group.one("control.field").id == control.id


def test_a_chain_walks_through_what_it_passes(dataset):
    # The branch simulation branched from 1pctCO2, which branched from the control.
    # Only the last of those matches `until`, so the one in between is addressed by
    # position rather than by name -- nobody writing the requirement knew it was there.
    branch = dataset(1, experiment="esm-1pct-brch-1000PgC")
    onepct = dataset(2, experiment="1pctCO2")
    control = dataset(3, experiment="esm-piControl")
    catalogue = InMemoryCatalogue(
        entries=(branch, onepct, control), parents={1: 2, 2: 3, 3: None}
    )

    (group,) = solve(
        traced(child=Query(variable="tas", experiment="esm-1pct-brch-1000PgC")),
        catalogue,
    ).satisfied.values()

    assert sorted(group.roles) == ["chain.0.field", "control.field", "field"]
    assert group.one("chain.0.field").id == onepct.id
    assert group.one("control.field").id == control.id


def test_the_lineage_is_also_reported_as_a_chain(dataset):
    branch = dataset(1, experiment="esm-1pct-brch-1000PgC")
    onepct = dataset(2, experiment="1pctCO2")
    control = dataset(3, experiment="esm-piControl")
    catalogue = InMemoryCatalogue(
        entries=(branch, onepct, control), parents={1: 2, 2: 3, 3: None}
    )

    (group,) = solve(
        traced(child=Query(variable="tas", experiment="esm-1pct-brch-1000PgC")),
        catalogue,
    ).satisfied.values()

    # The same datasets as in `roles`, in the shape a check reads them: the order of
    # the chain, and which end is which.
    (lineage,) = group.lineages
    assert [member.id for member in lineage.members] == [
        branch.id,
        onepct.id,
        control.id,
    ]
    assert lineage.end_role == "control"
    assert lineage.index_of("chain.0") == 1


def test_a_lineage_stops_at_the_first_match(dataset):
    # Two controls in one chain would be odd data, but the rule is worth pinning: the
    # walk stops the first time `until` matches rather than going as far as it can.
    child = dataset(1)
    near = dataset(2, experiment="piControl")
    far = dataset(3, experiment="piControl", variant_label="r2i1p1f1")
    catalogue = InMemoryCatalogue(
        entries=(child, near, far), parents={1: 2, 2: 3, 3: None}
    )

    (group,) = solve(traced(), catalogue).satisfied.values()

    assert group.one("control.field").id == near.id
    assert "chain.0.field" not in group.roles


def test_a_lineage_cannot_start_where_it_says_to_stop():
    # A chain ends at a dataset matching `until`, so it cannot start at one:
    # `find_parents_by_id` stops there and records no parent, so nothing would ever
    # resolve it. Refused where it is written, because every dataset this leaf can
    # select is already at the target.
    with pytest.raises(LineageStartsAtTargetError, match="selects only datasets"):
        traced(child=Query(variable="tas", experiment="piControl"))


def test_a_dataset_which_is_already_at_the_target_is_unsatisfied(dataset):
    # The same rule where only the data settles it: this leaf names no experiment, so
    # the requirement is legitimate and it is this dataset which turns out to be a
    # control. Reported per dataset rather than raised, because what a query found is
    # not the requirement's mistake.
    control = dataset(1, experiment="piControl")
    older = dataset(2, experiment="piControl", variant_label="r2i1p1f1")
    catalogue = InMemoryCatalogue(entries=(control, older), parents={1: 2, 2: None})

    result = solve(
        traced(
            child=Query(variable="tas", variant_label="r1i1p1f1"), group_by=("model",)
        ),
        catalogue,
    )

    assert not result.satisfied
    assert "already matches experiment=piControl" in result.explain()


def test_the_lineage_role_names_where_it_stopped(dataset):
    # Nothing hardcodes "control": where the chain stops is the user's to name.
    child, historical = dataset(1, experiment="ssp126"), dataset(2)
    catalogue = InMemoryCatalogue(entries=(child, historical), parents={1: 2, 2: None})
    to_historical = Ancestors(until=Query(experiment="historical"), role="historical")

    (group,) = solve(
        traced(child=Query(variable="tas", experiment="ssp126"), lineage=to_historical),
        catalogue,
    ).satisfied.values()

    assert group.one("historical.field").id == historical.id
    assert "control.field" not in group.roles


def test_a_lineage_which_was_never_read_says_so(dataset):
    # The message which matters most: this is work waiting to be done, not missing
    # data, and a user told "no parent" would go looking in the wrong place.
    catalogue = InMemoryCatalogue(entries=(dataset(1),))

    result = solve(traced(), catalogue)

    assert not result.unsatisfied
    group = result.couldnt_answer[ONLY_GROUP]
    assert group.status is ExplanationStatusNotOk.NEEDS_FIND_PARENTS
    assert result.find_parents_by_id_inputs == (1,)
    rendered = result.explain()
    assert "nothing has read a parent for" in rendered
    assert "esmporium.db.find_parents_by_id" in rendered


def test_find_parents_starts_from_where_the_chain_stopped(dataset):
    # The child's parent is recorded and the parent's is not, so the walk is to be
    # picked up from the parent rather than from the start.
    child = dataset(1, experiment="ssp585")
    historical = dataset(2)
    catalogue = InMemoryCatalogue(entries=(child, historical), parents={1: 2})

    result = solve(traced(child=Query(variable="tas", experiment="ssp585")), catalogue)

    assert result.couldnt_answer[ONLY_GROUP].status is (
        ExplanationStatusNotOk.NEEDS_FIND_PARENTS
    )
    assert result.find_parents_by_id_inputs == (2,)


def test_download_inputs_are_every_satisfied_dataset_and_its_parents(dataset):
    # Two scenarios share one historical and one control, and a third has no parent
    # recorded yet, so its group is not an answer and is left out.
    ssp126 = dataset(1, experiment="ssp126")
    ssp585 = dataset(2, experiment="ssp585")
    historical = dataset(3)
    control = dataset(4, experiment="piControl")
    ssp245 = dataset(5, experiment="ssp245")
    catalogue = InMemoryCatalogue(
        entries=(ssp126, ssp585, historical, control, ssp245),
        parents={1: 3, 2: 3, 3: 4, 4: None},
    )

    result = solve(
        traced(
            child=Query(variable="tas", experiment=("ssp126", "ssp585", "ssp245")),
            group_by=(*GROUP_BY, "experiment"),
        ),
        catalogue,
    )

    assert len(result.satisfied) == 2
    assert len(result.couldnt_answer) == 1
    # In group order, the shared parents once each.
    assert result.download_by_id_inputs == (1, 3, 4, 2)


def test_download_inputs_are_empty_when_nothing_is_satisfied(dataset):
    # A lineage nobody has followed: the group is not an answer, so nothing in it is
    # worth downloading yet, not even the child the leaf did find.
    result = solve(traced(), InMemoryCatalogue(entries=(dataset(1),)))

    assert not result.satisfied
    assert result.download_by_id_inputs == ()


def test_download_inputs_include_every_dataset_in_a_role(dataset):
    catalogue = InMemoryCatalogue(
        entries=(dataset(1, grid_label="gn"), dataset(2, grid_label="gr"))
    )

    result = solve(tas_requirement(cardinality=Cardinality.ALL), catalogue)

    assert result.download_by_id_inputs == (1, 2)


def test_a_parent_release_the_filter_refuses_says_so(dataset):
    child = dataset(1)
    control = dataset(2, experiment="piControl", retracted=True)
    catalogue = InMemoryCatalogue(entries=(child, control), parents={1: 2, 2: None})

    result = solve(traced(), catalogue)

    assert result.unsatisfied[ONLY_GROUP].status is ExplanationStatusNotOk.UNSATISFIED
    assert "`version_chooser`" in result.explain()


def test_a_root_before_the_target_says_the_chain_ended(dataset):
    catalogue = InMemoryCatalogue(entries=(dataset(1),), parents={1: None})

    result = solve(traced(), catalogue)

    assert list(result.unsatisfied) == [ONLY_GROUP]
    assert "declares no parent" in result.explain()


def test_max_hops_is_a_guard_rather_than_the_stopping_rule(dataset):
    branch = dataset(1, experiment="esm-1pct-brch-1000PgC")
    onepct = dataset(2, experiment="1pctCO2")
    control = dataset(3, experiment="esm-piControl")
    catalogue = InMemoryCatalogue(
        entries=(branch, onepct, control), parents={1: 2, 2: 3, 3: None}
    )
    shallow = Ancestors(until=Query(experiment=CONTROL), role="control", max_hops=1)

    result = solve(
        traced(
            child=Query(variable="tas", experiment="esm-1pct-brch-1000PgC"),
            lineage=shallow,
        ),
        catalogue,
    )

    assert list(result.unsatisfied) == [ONLY_GROUP]
    assert "within 1 parents" in result.explain()


def test_a_lineage_which_cannot_be_followed_is_unsatisfied_not_ambiguous(dataset):
    # A dataset has one parent, so there is nothing for `ambiguous` to be about.
    result = solve(
        traced(), InMemoryCatalogue(entries=(dataset(1),), parents={1: None})
    )

    assert not result.ambiguous
    assert result.unsatisfied[ONLY_GROUP].status is ExplanationStatusNotOk.UNSATISFIED


def test_every_dataset_in_a_role_is_traced(dataset):
    # With `Cardinality.ALL` a role holds several datasets, and each gets its own
    # chain: the controls line up with the variants they belong to.
    entries = (
        dataset(1, variant_label="r1i1p1f1"),
        dataset(2, variant_label="r2i1p1f1"),
        dataset(3, variant_label="r1i1p1f1", experiment="piControl"),
        dataset(4, variant_label="r2i1p1f1", experiment="piControl"),
    )
    catalogue = InMemoryCatalogue(
        entries=entries, parents={1: 3, 2: 4, 3: None, 4: None}
    )

    (group,) = solve(
        traced(group_by=("model",), cardinality=Cardinality.ALL), catalogue
    ).satisfied.values()

    assert len(group.roles["field"]) == 2
    assert len(group.roles["control.field"]) == 2
    assert len(group.lineages) == 2


def test_one_dataset_without_a_chain_fails_the_whole_role(dataset):
    # All or nothing, deliberately: an analysis whose subject is the spread across
    # every variant would be answering a different question if we quietly dropped the
    # variants whose parent nobody has read.
    entries = (
        dataset(1, variant_label="r1i1p1f1"),
        dataset(2, variant_label="r2i1p1f1"),
        dataset(3, variant_label="r1i1p1f1", experiment="piControl"),
    )
    catalogue = InMemoryCatalogue(entries=entries, parents={1: 3, 3: None})

    result = solve(traced(group_by=("model",), cardinality=Cardinality.ALL), catalogue)

    assert not result.satisfied
    # The dataset which broke it is named, so it can be gone and looked at.
    assert "#2" in result.explain()


def test_a_lineage_is_followed_for_every_leaf_of_an_all_of(dataset):
    entries = (
        dataset(1, variable="tas"),
        dataset(2, variable="pr"),
        dataset(3, variable="tas", experiment="piControl"),
        dataset(4, variable="pr", experiment="piControl"),
    )
    catalogue = InMemoryCatalogue(
        entries=entries, parents={1: 3, 2: 4, 3: None, 4: None}
    )
    tree = all_of(
        leaf(Query(variable="tas"), "tas"), leaf(Query(variable="pr"), "pr")
    ).with_lineage(TO_CONTROL)
    both = requirement(
        name="both",
        tree=tree,
        group_by=GROUP_BY,
        where=Query(experiment="historical"),
    )

    (group,) = solve(both, catalogue).satisfied.values()

    assert sorted(group.roles) == ["control.pr", "control.tas", "pr", "tas"]
    # Each leaf has its own chain, rather than the two sharing one.
    assert len(group.lineages) == 2


def test_the_explanation_nests_the_lineage_under_its_leaf(dataset):
    child, control = dataset(1), dataset(2, experiment="piControl")
    catalogue = InMemoryCatalogue(entries=(child, control), parents={1: 2, 2: None})

    rendered = solve(traced(), catalogue).explain()

    assert "  [satisfied] field: #1" in rendered
    assert "    [satisfied] control.field: #2" in rendered


def test_provenance_reaches_the_explanation(dataset):
    # The in-memory catalogue says nothing about where its answers came from, so this
    # uses one which does, to pin that the phrase is rendered where it belongs.
    class WithProvenance(InMemoryCatalogue):
        """An in-memory catalogue which says how it came to its parents"""

        def parent_of(self, entry, **kwargs):
            """Answer as the in-memory catalogue does, with a phrase added"""
            found = super().parent_of(entry, **kwargs)
            if found.parent is None:
                return found

            return ParentLookup(
                found.status,
                parent=found.parent,
                provenance="parent read from a file header",
            )

    child, control = dataset(1), dataset(2, experiment="piControl")
    catalogue = WithProvenance(entries=(child, control), parents={1: 2, 2: None})

    rendered = solve(traced(), catalogue).explain()

    assert "control.field: #2" in rendered
    assert "-- parent read from a file header" in rendered


def test_a_lineage_until_is_read_even_when_nothing_else_names_it(dataset):
    # `facets_read` has to include `until`, or the parent comes back unable to answer
    # for the facet which decides whether the walk has finished.
    child = dataset(1, variant_label="r1i1p1f1")
    control = dataset(2, variant_label="r2i1p1f1", experiment="piControl")
    catalogue = InMemoryCatalogue(entries=(child, control), parents={1: 2, 2: None})
    # `experiment` appears nowhere else: not in the leaf's query, not in `group_by`.
    by_model = traced(
        child=Query(variable="tas", variant_label="r1i1p1f1"), group_by=("model",)
    )

    assert "experiment" in facets_read(by_model)
    assert solve(by_model, catalogue).satisfied


def test_a_relation_which_is_not_one_is_refused(dataset):
    # The dispatch ends in a raise rather than a silent fallthrough, so a relation
    # added to `Relation` without a branch in the solver fails loudly. Called directly
    # because the tree refuses to hold one, which is the point.
    with pytest.raises(TypeError, match="Expected a relation"):
        _lineage(dataset(1), "not a relation", QueryCanonical(), A_CONTEXT, "field")


def test_the_parent_lookup_is_told_which_versions_count(dataset):
    # One solve is answered from one set of versions throughout, lineage included, so
    # a parent cannot come from a release the requirement excluded.
    asked = []

    class Recording(InMemoryCatalogue):
        """An in-memory catalogue which records how it was asked"""

        def parent_of(self, entry, **kwargs):
            """Answer as the in-memory catalogue does, noting the arguments"""
            asked.append(kwargs)

            return super().parent_of(entry, **kwargs)

    child, control = dataset(1), dataset(2, experiment="piControl")
    catalogue = Recording(entries=(child, control), parents={1: 2, 2: None})

    solve(traced(allow_retracted=True), catalogue)

    assert [each["allow_retracted"] for each in asked] == [True]
    assert "experiment" in asked[0]["needs_facets"]


class ReadsTime:
    """A constraint which says it reads time, and passes whatever it sees"""

    reads_time_info = True

    def evaluate(self, view, catalogue):
        """Pass"""
        return Pass()


def test_a_solve_loads_time_only_when_a_constraint_reads_it():
    assert not time_info_read(tas_requirement())
    assert time_info_read(tas_requirement(constraints=(ReadsTime(),)))
    assert time_info_read(
        tas_requirement(
            tree=leaf(Query(variable="tas"), "tas").with_constraints(ReadsTime())
        )
    )
    # On a scope and nowhere else, which is where a check comparing leaves sits.
    assert time_info_read(
        tas_requirement(
            tree=scope(
                "abrupt4x",
                leaf(Query(variable="tas"), "tas"),
                constraints=[ReadsTime()],
            )
        )
    )


# ------------------------------------------------------------- any_of and optional

WIND = any_of(
    leaf(Query(variable="sfcWind"), "sfcWind"),
    all_of(leaf(Query(variable="uas"), "uas"), leaf(Query(variable="vas"), "vas")),
)
"""Wind speed, or failing that both of its components"""

NO_PADDING_EITHER_SIDE = (TimeDelta(0, TimeStep.YEARS), TimeDelta(0, TimeStep.YEARS))
"""The control has to cover the run, and not a step more"""


def wind_requirement() -> Requirement:
    """Get a requirement whose whole tree is one `any_of`"""
    return requirement(name="wind", tree=WIND, group_by=GROUP_BY)


def test_alternative_chosen_in_order(dataset):
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(1, variable="sfcWind"),
            dataset(2, variable="uas"),
            dataset(3, variable="vas"),
        )
    )

    (group,) = solve(wind_requirement(), catalogue).satisfied.values()

    # Both alternatives are there, and the first wins without the second being used.
    assert set(group.roles) == {"sfcWind"}
    assert not group.notes
    assert "alternative 1" in group.explanation.render()


def test_a_later_alternative_is_used_and_says_so(dataset):
    catalogue = InMemoryCatalogue(
        entries=(dataset(2, variable="uas"), dataset(3, variable="vas"))
    )

    (group,) = solve(wind_requirement(), catalogue).satisfied.values()

    assert set(group.roles) == {"uas", "vas"}
    assert group.notes == (
        "any_of(sfcWind | (uas & vas)): used uas & vas (alternative 2 of 2); "
        "sfcWind unsatisfied",
    )
    # The one which was tried and passed over is still in the explanation, so a
    # reader can see why the preferred data was not used.
    rendered = group.explanation.render()
    assert "[unsatisfied] sfcWind: no dataset matches variable=sfcWind" in rendered


def test_no_alternative_satisfied_is_unsatisfied(dataset):
    catalogue = InMemoryCatalogue(entries=(dataset(2, variable="uas"),))

    result = solve(wind_requirement(), catalogue)

    group = result.unsatisfied[ONLY_GROUP]
    (tree_explanation,) = group.explanation.parts
    assert tree_explanation.message == "none of sfcWind, uas & vas is satisfied"
    # Every alternative tried is explained, not only the last.
    assert len(tree_explanation.parts) == len(WIND.children)


def test_the_label_brackets_an_any_of_and_names_an_optional():
    tree = all_of(
        leaf(Query(variable="tas"), "tas"),
        WIND,
        optional(leaf(Query(variable="clt"), "clt")),
    )

    assert _label(tree) == "tas & (sfcWind | (uas & vas)) & optional(clt)"


def test_alternatives_with_one_role_are_named_by_what_tells_them_apart():
    # The roles are the same, so a label built from them would say `amoc | amoc`.
    amoc = any_of(
        leaf(Query(variable="msftmz"), "amoc"),
        leaf(Query(variable="msftyz"), "amoc"),
    )

    assert _label(amoc) == "(variable=msftmz | variable=msftyz)"


def test_only_the_alternatives_sharing_a_label_are_renamed():
    tree = any_of(
        leaf(Query(variable="tas", reporting_interval="day"), "tas"),
        leaf(Query(variable="tas", reporting_interval="mon"), "tas"),
        leaf(Query(variable="ts"), "ts"),
    )

    assert _label(tree) == "(reporting_interval=day | reporting_interval=mon | ts)"


def test_alternatives_differing_only_in_their_checks_keep_their_labels():
    # A strict check first and a looser one second is a fair thing to write, and has
    # no facet to be named by, so the roles name it and the rank tells them apart.
    strict = Covers(role="control", mode="containment", pad=NO_PADDING_EITHER_SIDE)
    tree = any_of(
        leaf(Query(variable="tas"), "tas")
        .with_lineage(TO_CONTROL)
        .with_constraints(strict),
        leaf(Query(variable="tas"), "tas").with_lineage(TO_CONTROL),
    )

    assert _label(tree) == "(tas | tas)"


def test_the_last_alternative_stopping_names_nothing_after_it(dataset):
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(2, variable="uas", grid_label="gn"),
            dataset(3, variable="uas", grid_label="gr"),
            dataset(4, variable="vas"),
        )
    )

    result = solve(wind_requirement(), catalogue)

    (tree_explanation,) = result.ambiguous[ONLY_GROUP].explanation.parts
    assert tree_explanation.message == "uas & vas (alternative 2 of 2) is ambiguous"


def test_alternatives_with_one_role_are_judged_on_their_own_candidates(dataset):
    # The same role under two different questions: daily if there is any, monthly
    # otherwise. Each alternative has to be judged on what its own query found, so
    # two questions filing their answers under one role must not share them.
    daily_or_monthly = requirement(
        name="daily-or-monthly",
        tree=any_of(
            leaf(Query(variable="tas", reporting_interval="day"), "tas"),
            leaf(Query(variable="tas", reporting_interval="mon"), "tas"),
        ),
        group_by=GROUP_BY,
    )

    only_monthly = InMemoryCatalogue(entries=(dataset(1, reporting_interval="mon"),))
    (group,) = solve(daily_or_monthly, only_monthly).satisfied.values()
    assert group.one("tas").reporting_interval == "mon"
    # Both alternatives fill `tas`, so they are named by what tells them apart.
    assert group.notes == (
        "any_of(reporting_interval=day | reporting_interval=mon): "
        "used reporting_interval=mon (alternative 2 of 2); "
        "reporting_interval=day unsatisfied",
    )

    only_daily = InMemoryCatalogue(entries=(dataset(2, reporting_interval="day"),))
    (group,) = solve(daily_or_monthly, only_daily).satisfied.values()
    assert group.one("tas").reporting_interval == "day"
    assert not group.notes


def test_alternative_applies_to_whole_lineage(dataset):
    # The first alternative's dataset is there, but its chain ends before reaching a
    # control. A lineage is part of a leaf, so that alternative is unsatisfied and the
    # next one is used.
    either_field = requirement(
        name="either-field",
        tree=any_of(
            leaf(Query(variable="tas", experiment="historical"), "field"),
            leaf(Query(variable="ts", experiment="historical"), "field"),
        ).with_lineage(TO_CONTROL),
        group_by=GROUP_BY,
    )
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(1, variable="tas"),
            dataset(2, variable="ts"),
            dataset(3, variable="ts", experiment="piControl"),
        ),
        parents={1: None, 2: 3, 3: None},
    )

    (group,) = solve(either_field, catalogue).satisfied.values()

    assert group.one("field").variable == "ts"
    assert group.one("control.field").id == 3


def test_ambiguity_is_not_skipped_by_any_of(dataset):
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(1, variable="sfcWind", grid_label="gn"),
            dataset(2, variable="sfcWind", grid_label="gr"),
            dataset(3, variable="uas"),
            dataset(4, variable="vas"),
        )
    )

    result = solve(wind_requirement(), catalogue)

    # The second alternative would have been satisfied, but using it would read "we
    # could not choose" as "there is none".
    assert not result.satisfied
    (tree_explanation,) = result.ambiguous[ONLY_GROUP].explanation.parts
    assert tree_explanation.message == (
        "sfcWind (alternative 1 of 2) is ambiguous, so uas & vas was not tried"
    )


def test_a_question_not_answered_yet_is_not_skipped_by_any_of(dataset):
    # Nothing has read a parent for the first alternative's dataset, so whether it
    # would do is not known yet, and the second is not tried in its place.
    either_field = requirement(
        name="either-field",
        tree=any_of(
            leaf(Query(variable="tas", experiment="historical"), "field"),
            leaf(Query(variable="ts", experiment="historical"), "field"),
        ).with_lineage(TO_CONTROL),
        group_by=GROUP_BY,
    )
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(1, variable="tas"),
            dataset(2, variable="ts"),
            dataset(3, variable="ts", experiment="piControl"),
        ),
        parents={2: 3, 3: None},
    )

    result = solve(either_field, catalogue)

    group = result.couldnt_answer[ONLY_GROUP]
    assert group.status is ExplanationStatusNotOk.NEEDS_FIND_PARENTS
    assert result.find_parents_by_id_inputs == (1,)


def test_optional_part_missing_is_absent(dataset):
    tas_and_maybe_clt = requirement(
        name="tas-and-maybe-clt",
        tree=all_of(
            leaf(Query(variable="tas"), "tas"),
            optional(leaf(Query(variable="clt"), "clt")),
        ),
        group_by=GROUP_BY,
    )
    catalogue = InMemoryCatalogue(entries=(dataset(1),))

    (group,) = solve(tas_and_maybe_clt, catalogue).satisfied.values()

    assert set(group.roles) == {"tas"}
    assert group.notes == (
        "optional(clt) absent: clt: no dataset matches variable=clt "
        "for model=ModelA, variant_label=r1i1p1f1",
    )
    assert "[absent] optional(clt)" in group.explanation.render()


def test_optional_part_present_is_used(dataset):
    tas_and_maybe_clt = requirement(
        name="tas-and-maybe-clt",
        tree=all_of(
            leaf(Query(variable="tas"), "tas"),
            optional(leaf(Query(variable="clt"), "clt")),
        ),
        group_by=GROUP_BY,
    )
    catalogue = InMemoryCatalogue(entries=(dataset(1), dataset(2, variable="clt")))

    (group,) = solve(tas_and_maybe_clt, catalogue).satisfied.values()

    assert set(group.roles) == {"tas", "clt"}
    assert not group.notes


def test_an_optional_part_not_answered_yet_is_passed_on(dataset):
    # Absent would say "there is no clt", which nobody knows yet: its parent has not
    # been read.
    tas_and_maybe_clt = requirement(
        name="tas-and-maybe-clt",
        tree=all_of(
            leaf(Query(variable="tas"), "tas"),
            optional(
                leaf(
                    Query(variable="clt", experiment="historical"), "clt"
                ).with_lineage(TO_CONTROL)
            ),
        ),
        group_by=GROUP_BY,
    )
    catalogue = InMemoryCatalogue(entries=(dataset(1), dataset(2, variable="clt")))

    result = solve(tas_and_maybe_clt, catalogue)

    assert not result.satisfied
    assert result.couldnt_answer[ONLY_GROUP].status is (
        ExplanationStatusNotOk.NEEDS_FIND_PARENTS
    )


ZEC_WITH_OPTIONAL_NBP = requirement(
    name="zec",
    tree=all_of(
        leaf(Query(variable="tas"), "tas"),
        optional(leaf(Query(variable="nbp"), "nbp")),
    )
    .where(Query(experiment="1pctCO2"))
    .with_lineage(TO_CONTROL)
    .with_constraints(
        Covers(role="control", mode="containment", pad=NO_PADDING_EITHER_SIDE)
    ),
    group_by=GROUP_BY,
)
"""tas, and nbp if it is there, each of which its own control has to cover"""


@pytest.fixture
def carbon_catalogue(dataset):
    """
    Get a factory for a catalogue for `ZEC_WITH_OPTIONAL_NBP`, given where nbp's
    control ends

    Each run spans 1800 months, branching 1200 months into its control, so a control
    has to reach month 3000 to cover it. tas's control always does.

    `nbp_enriched=False` leaves the nbp run's own range unrecorded.
    """

    def factory(control_of_nbp_ends, *, nbp_enriched=True):
        entries = (
            dataset(1, experiment="1pctCO2"),
            dataset(2, experiment="1pctCO2", variable="nbp"),
            dataset(3, experiment="piControl"),
            dataset(4, experiment="piControl", variable="nbp"),
        )

        return catalogue_with_time_info(
            entries=entries,
            parents={1: 3, 2: 4, 3: None, 4: None},
            # Leaving nbp's range out is "nobody has enriched it yet", which is
            # different from a range which falls short.
            time_ranges={
                1: recorded_range(0, 1800),
                **({2: recorded_range(0, 1800)} if nbp_enriched else {}),
                3: recorded_range(0, 12000),
                4: recorded_range(0, control_of_nbp_ends),
            },
            branch_points={1: branched_at(1200), 2: branched_at(1200)},
        )

    return factory


def test_optional_run_with_too_short_control_is_absent(carbon_catalogue):
    catalogue = carbon_catalogue(control_of_nbp_ends=1500)

    (group,) = solve(ZEC_WITH_OPTIONAL_NBP, catalogue).satisfied.values()

    # nbp was found, and failing its check is what made it absent, not the group.
    assert set(group.roles) == {"tas", "control.tas"}
    (note,) = group.notes
    assert note.startswith("optional(nbp) absent: nbp: Covers: ")


def test_optional_run_with_long_enough_control_is_used(carbon_catalogue):
    catalogue = carbon_catalogue(control_of_nbp_ends=12000)

    (group,) = solve(ZEC_WITH_OPTIONAL_NBP, catalogue).satisfied.values()

    assert set(group.roles) == {"tas", "control.tas", "nbp", "control.nbp"}
    assert not group.notes


def test_an_optional_part_waiting_on_enrichment_is_passed_on(carbon_catalogue):
    # Whether nbp's control covers it cannot be told until nbp is enriched, so the
    # group waits for that rather than being satisfied without nbp.
    catalogue = carbon_catalogue(control_of_nbp_ends=12000, nbp_enriched=False)

    result = solve(ZEC_WITH_OPTIONAL_NBP, catalogue)

    assert not result.satisfied
    group = result.couldnt_answer[ONLY_GROUP]
    assert group.status is ExplanationStatusNotOk.NEEDS_ENRICHMENT
    assert {each.dataset_version_id for each in result.enrich_by_id_inputs} == {2}


def test_an_alternative_waiting_on_enrichment_stops_the_any_of(carbon_catalogue):
    nbp_or_else_tas = requirement(
        name="nbp-or-else-tas",
        tree=any_of(
            leaf(Query(variable="nbp"), "flux"), leaf(Query(variable="tas"), "flux")
        )
        .where(Query(experiment="1pctCO2"))
        .with_lineage(TO_CONTROL)
        .with_constraints(
            Covers(role="control", mode="containment", pad=NO_PADDING_EITHER_SIDE)
        ),
        group_by=GROUP_BY,
    )
    catalogue = carbon_catalogue(control_of_nbp_ends=12000, nbp_enriched=False)

    result = solve(nbp_or_else_tas, catalogue)

    group = result.couldnt_answer[ONLY_GROUP]
    assert group.status is ExplanationStatusNotOk.NEEDS_ENRICHMENT
    (tree_explanation,) = group.explanation.parts
    assert tree_explanation.message == (
        "variable=nbp (alternative 1 of 2) is waiting to be enriched, "
        "so variable=tas was not tried"
    )


def test_a_stopped_any_of_hands_on_what_every_tried_alternative_needs(dataset):
    # The first alternative is unsatisfied, but only because one of its two datasets
    # is missing: the other still needs its parent read. The second is waiting on a
    # parent too. Both are worth looking up, because the next solve decides which
    # alternative is used.
    both_or_one = requirement(
        name="both-or-one",
        tree=any_of(
            all_of(
                leaf(Query(variable="tas"), "tas"),
                leaf(Query(variable="rlut"), "rlut"),
            ),
            leaf(Query(variable="ts"), "tas"),
        )
        .where(Query(experiment="historical"))
        .with_lineage(TO_CONTROL),
        group_by=GROUP_BY,
    )
    catalogue = InMemoryCatalogue(entries=(dataset(1), dataset(2, variable="ts")))

    result = solve(both_or_one, catalogue)

    assert result.couldnt_answer[ONLY_GROUP].status is (
        ExplanationStatusNotOk.NEEDS_FIND_PARENTS
    )
    assert result.find_parents_by_id_inputs == (1, 2)


def test_a_group_only_optional_data_found_is_unsatisfied(dataset):
    # MIROC6 published clt and nothing else. Groups are discovered from every leaf,
    # optional ones included, so it is reported -- as missing the tas it needs.
    tas_and_maybe_clt = requirement(
        name="tas-and-maybe-clt",
        tree=all_of(
            leaf(Query(variable="tas"), "tas"),
            optional(leaf(Query(variable="clt"), "clt")),
        ),
        group_by=("model",),
    )
    catalogue = InMemoryCatalogue(
        entries=(dataset(1), dataset(2, model="MIROC6", variable="clt"))
    )

    result = solve(tas_and_maybe_clt, catalogue)

    assert list(result.satisfied) == [(("model", "ModelA"),)]
    assert list(result.unsatisfied) == [(("model", "MIROC6"),)]
    assert "no dataset matches variable=tas" in result.explain()


def test_download_inputs_are_only_what_was_used(dataset):
    # sfcWind won, so uas and vas are not downloaded although they were found, and
    # nothing is downloaded for an absent optional part.
    tree = all_of(WIND, optional(leaf(Query(variable="clt"), "clt")))
    catalogue = InMemoryCatalogue(
        entries=(
            dataset(1, variable="sfcWind"),
            dataset(2, variable="uas"),
            dataset(3, variable="vas"),
        )
    )

    result = solve(requirement(name="wind", tree=tree, group_by=GROUP_BY), catalogue)

    assert result.download_by_id_inputs == (1,)


def test_time_is_loaded_for_a_check_inside_an_alternative_or_optional_part():
    # Every leaf counts, whether or not a solve ends up using it: which one is used is
    # decided by the data, after the lookups which load time have been made.
    reads = leaf(Query(variable="tas"), "tas").with_constraints(ReadsTime())
    plain = leaf(Query(variable="ts"), "tas")

    assert time_info_read(tas_requirement(tree=any_of(plain, reads)))
    assert time_info_read(
        tas_requirement(tree=all_of(leaf(Query(variable="pr"), "pr"), optional(reads)))
    )


def test_every_status_reads_as_a_phrase():
    # Every status, discovered from the enum, so one added later cannot fall back to
    # its raw name in a sentence without this failing.
    assert set(_STATUS_PHRASES) == set(ExplanationStatusNotOk)


def test_a_stopped_any_of_names_why_in_words(dataset):
    either_field = requirement(
        name="either-field",
        tree=any_of(
            leaf(Query(variable="tas", experiment="historical"), "field"),
            leaf(Query(variable="ts", experiment="historical"), "field"),
        ).with_lineage(TO_CONTROL),
        group_by=GROUP_BY,
    )
    catalogue = InMemoryCatalogue(entries=(dataset(1, variable="tas"),))

    result = solve(either_field, catalogue)

    (tree_explanation,) = result.couldnt_answer[ONLY_GROUP].explanation.parts
    assert tree_explanation.message == (
        "variable=tas (alternative 1 of 2) is waiting for a parent to be recorded, "
        "so variable=ts was not tried"
    )
