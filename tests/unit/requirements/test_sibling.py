"""
Tests of `Sibling`: a related dataset found by matching facets rather than by links

The cases are the ones live CMIP6 piClim data turned up (measured 2026-12-16): many
ensemble members run against one control, a control published under two variants, a
physics index which differs, and a control filed under another activity.
"""

from __future__ import annotations

import re
from dataclasses import replace

import pytest
from pydantic import ValidationError

import esmporium.fixes
from esmporium.query import Query, QueryCanonical
from esmporium.requirements import (
    NO_PADDING,
    SIBLING_MATCHERS_BY_PROJECT,
    Ancestors,
    Covers,
    CoversOnASiblingError,
    EmptySiblingFixReasonError,
    EmptySiblingQueryError,
    ExplanationStatusNotOk,
    FacetSiblingMatcher,
    InMemoryCatalogue,
    MissingTimeFact,
    Requirement,
    SameTimeRange,
    SameTimeRangeNotInLineageError,
    Sibling,
    SiblingFix,
    SiblingFixesConflictError,
    SiblingFixKey,
    SiblingOfItsOwnKindError,
    all_of,
    facets_read,
    leaf,
    no_sibling_fixes,
    requirement,
    set_facets,
    sibling_fixes_from_mapping,
    sibling_query,
    solve,
)
from esmporium.requirements.sibling_matching import (
    DEFAULT_SIBLING_MATCHER,
    SIBLING_MATCHER_CMIP5,
    physics_index_cmip5,
    physics_index_cmip6,
)

from .catalogues import YEARLY_AXIS, catalogue_with_time_info, recorded_range

GROUP_BY = ("model", "variant_label", "experiment")
"""One group per run, as the ERF use cases fan out"""

TO_CONTROL = Sibling(query=Query(experiment="piClim-control"), role="control")
"""The relation every test below uses, unless it says otherwise"""

SHARED = {
    "project": "CMIP6",
    "model": "ModelA",
    "institution": "InstituteA",
    "variable": "rlut",
    "reporting_interval": "mon",
    "processing_id": "Amon",
    "grid_label": "gn",
}
"""What a run and its control share, unless a test says otherwise"""


@pytest.fixture
def entry(make_entry):
    """Get a factory for one dataset, a piClim run unless told otherwise"""

    def factory(entry_id, variant_label="r1i1p1f1", activity="RFMIP", **facets):
        values = {
            **SHARED,
            "experiment": "piClim-4xCO2",
            "variant_label": variant_label,
            **facets,
        }

        return make_entry(
            entry_id,
            label=f"dataset-{entry_id}",
            project_facets={"activity": activity},
            **values,
        )

    return factory


@pytest.fixture
def control(entry):
    """Get a factory for a piClim-control dataset"""

    def factory(entry_id, variant_label="r1i1p1f1", **facets):
        return entry(entry_id, variant_label, experiment="piClim-control", **facets)

    return factory


def erf(tree=None, **kwargs) -> Requirement:
    """Get an ERF requirement on `rlut`, with its control as a sibling"""
    return requirement(
        name="erf",
        tree=tree
        or leaf(Query(variable="rlut"), "rlut")
        .where(Query(experiment="piClim-4xCO2"))
        .with_lineage(TO_CONTROL),
        group_by=GROUP_BY,
        **kwargs,
    )


def explained(result) -> str:
    """The solver's account of a result, on one line, for matching against"""
    return " ".join(result.explain().split())


# ------------------------------------------------------------- finding the sibling


def test_erf_control_found_as_sibling(entry, control):
    run, sibling = entry(1), control(2)

    result = solve(erf(), InMemoryCatalogue(entries=(run, sibling)))

    (solution,) = result.satisfied.values()
    assert solution.one("rlut").id == run.id
    assert solution.one("control.rlut").id == sibling.id
    (lineage,) = solution.lineages
    assert lineage.kind == "sibling"
    assert [each.id for each in lineage.members] == [run.id, sibling.id]


def test_the_sibling_is_handed_on_to_enrich_and_download(entry, control):
    # No parent links are involved, so nothing is asked of `find_parents_by_id`, and
    # the sibling is one of the versions a solve chose.
    result = solve(erf(), InMemoryCatalogue(entries=(entry(1), control(2))))

    assert result.download_by_id_inputs == (1, 2)
    assert result.find_parents_by_id_inputs == ()


def test_the_same_variant_is_preferred(entry, control):
    run = entry(1, "r2i1p1f1")
    catalogue = InMemoryCatalogue(
        entries=(run, control(2, "r1i1p1f1"), control(3, "r2i1p1f1"))
    )

    result = solve(erf(), catalogue)

    (solution,) = result.satisfied.values()
    assert solution.one("control.rlut").id == 3
    assert (
        "a sibling with the same model, physics index p1, variant_label and "
        "institution, reported the same way" in explained(result)
    )


def test_another_variant_is_used_when_none_has_its_own(entry, control):
    # GFDL-CM4 and HadGEM3-GC31-LL ran r1 to r3 of piClim-histall against one r1
    # piClim-control, which is what an ERF compares all three with.
    result = solve(erf(), InMemoryCatalogue(entries=(entry(1, "r3i1p1f1"), control(2))))

    (solution,) = result.satisfied.values()
    assert solution.one("control.rlut").id == 2
    assert (
        "variant_label r1i1p1f1 (no sibling has this run's own, r3i1p1f1)"
        in explained(result)
    )


def test_a_different_physics_index_is_never_a_sibling(entry, control):
    # A different physics index is a different configuration of the model.
    result = solve(erf(), InMemoryCatalogue(entries=(entry(1, "r1i1p2f1"), control(2))))

    (group,) = result.unsatisfied.values()
    assert group.status is ExplanationStatusNotOk.UNSATISFIED
    assert "has the same model and physics index p2" in explained(result)


def test_the_physics_index_chooses_among_several_controls(entry, control):
    # NorESM2-LM's piClim-histall r2i1p1f1 has controls r1i1p1f1, r1i1p2f1 and
    # r1i1p4f1: only one of them is the same configuration.
    catalogue = InMemoryCatalogue(
        entries=(
            entry(1, "r2i1p1f1"),
            control(2, "r1i1p1f1"),
            control(3, "r1i1p2f1"),
            control(4, "r1i1p4f1"),
        )
    )

    (solution,) = solve(erf(), catalogue).satisfied.values()

    assert solution.one("control.rlut").id == 2


def test_a_tie_left_over_is_ambiguous_naming_both(entry, control):
    # MODEL_A published piClim-control as both r1i1p1f1 and r11i1p1f1, and nothing
    # says which its piClim-histall r2i1p1f1 should be compared with.
    catalogue = InMemoryCatalogue(
        entries=(
            entry(1, "r2i1p1f1"),
            control(2, "r1i1p1f1"),
            control(3, "r11i1p1f1"),
        )
    )

    result = solve(erf(), catalogue)

    assert len(result.ambiguous) == 1
    message = explained(result)
    assert "could be any of #2" in message
    assert "#3" in message
    assert "(variant_label: 'r11i1p1f1' and 'r1i1p1f1')" in message


def test_the_institution_breaks_a_tie(entry, control):
    catalogue = InMemoryCatalogue(
        entries=(
            entry(1, "r2i1p1f1"),
            control(2, "r1i1p1f1", institution="InstituteB"),
            control(3, "r3i1p1f1"),
        )
    )

    (solution,) = solve(erf(), catalogue).satisfied.values()

    assert solution.one("control.rlut").id == 3


def test_the_activity_is_not_compared(entry, control):
    # CMIP7 files piClim-control under CMIP and piClim-aer under RFMIP.
    catalogue = InMemoryCatalogue(entries=(entry(1), control(2, activity="CMIP")))

    assert len(solve(erf(), catalogue).satisfied) == 1


@pytest.mark.parametrize(
    "differs",
    [
        pytest.param({"grid_label": "gr"}, id="grid"),
        pytest.param({"reporting_interval": "monC"}, id="reporting-interval"),
        pytest.param({"model": "ModelB"}, id="model"),
    ],
)
def test_a_control_reported_another_way_is_not_a_sibling(entry, control, differs):
    # GFDL-CM4's piClim-control is published as `monC` beside its piClim-histall's
    # `mon`, both on `Amon`: not the same series reported the same way.
    catalogue = InMemoryCatalogue(entries=(entry(1), control(2, **differs)))

    result = solve(erf(), catalogue)

    assert len(result.unsatisfied) == 1
    assert "no sibling of #1" in explained(result)


def test_no_control_at_all_is_unsatisfied(entry):
    result = solve(erf(), InMemoryCatalogue(entries=(entry(1),)))

    assert len(result.unsatisfied) == 1
    assert "none of the 0 dataset(s) the sibling query found" in explained(result)


def test_a_dataset_is_never_its_own_sibling(entry, control):
    # A leaf which can select both the run and the control: for the control, the only
    # sibling the rule could find is itself.
    req = erf(
        leaf(Query(variable="rlut"), "rlut")
        .where(Query(experiment=("piClim-4xCO2", "piClim-control")))
        .with_lineage(TO_CONTROL)
    )

    result = solve(req, InMemoryCatalogue(entries=(entry(1), control(2))))

    assert len(result.satisfied) == 1
    assert len(result.unsatisfied) == 1
    assert "the only sibling it could have is itself" in explained(result)


def test_a_project_with_no_rule_uses_the_default(entry, control):
    # The default reads no physics index, which it would have to guess how to.
    run = entry(1, "member-a", project="ProjectZ")
    sibling = control(2, "member-b", project="ProjectZ")

    (solution,) = solve(
        erf(), InMemoryCatalogue(entries=(run, sibling))
    ).satisfied.values()

    assert solution.one("control.rlut").id == sibling.id


def test_a_rule_can_be_replaced_per_project(entry, control):
    # Insisting on the same variant, which the pre-built rule only prefers.
    strict = FacetSiblingMatcher(
        simulation=("model", "variant_label"),
        dataset=("variable", "reporting_interval"),
    )
    catalogue = InMemoryCatalogue(entries=(entry(1, "r3i1p1f1"), control(2)))

    result = solve(
        erf(),
        catalogue,
        sibling_matchers={**SIBLING_MATCHERS_BY_PROJECT, "CMIP6": strict},
    )

    assert len(result.unsatisfied) == 1
    assert "has the same model and variant_label" in explained(result)


def test_the_facets_every_rule_reads_are_loaded():
    custom = FacetSiblingMatcher(simulation=("model",), dataset=("realm",))

    read = facets_read(erf(), {"CMIP6": custom})

    assert {"realm", "experiment", *DEFAULT_SIBLING_MATCHER.facets_read} <= read


# ---------------------------------------------------------------- the rules alone


def test_cmip5_compares_no_grid_and_reads_its_own_members(make_entry):
    def cmip5(entry_id, experiment, ensemble_member):
        return make_entry(
            entry_id,
            **{**SHARED, "project": "CMIP5", "grid_label": None},
            experiment=experiment,
            variant_label=ensemble_member,
        )

    outcome = SIBLING_MATCHER_CMIP5(
        cmip5(1, "sstClim4xCO2", "r2i1p1"),
        [cmip5(2, "sstClim", "r1i1p1"), cmip5(3, "sstClim", "r1i1p2")],
    )

    assert outcome.sibling.id == 2
    assert "physics index p1" in outcome.basis


def test_an_unreadable_variant_label_has_no_sibling(entry, control):
    outcome = SIBLING_MATCHERS_BY_PROJECT["CMIP6"](entry(1, "member-a"), [control(2)])

    assert outcome.sibling is None
    assert not outcome.is_ambiguous
    assert "'member-a' has no physics index" in outcome.reason


@pytest.mark.parametrize(
    ("reader", "label", "expected"),
    [
        pytest.param(physics_index_cmip6, "r1i1p2f1", "p2", id="cmip6"),
        pytest.param(physics_index_cmip6, "r10i2p13f4", "p13", id="cmip6-wide"),
        pytest.param(physics_index_cmip6, "r1i1p1", None, id="cmip6-given-cmip5"),
        pytest.param(physics_index_cmip5, "r1i1p3", "p3", id="cmip5"),
        pytest.param(physics_index_cmip5, "r1i1p1f1", None, id="cmip5-given-cmip6"),
    ],
)
def test_physics_index_readers(reader, label, expected):
    assert reader(label) == expected


# ---------------------------------------------------------- the relation and query


def test_a_sibling_query_must_set_a_facet():
    with pytest.raises(ValidationError, match="sets no facets"):
        Sibling(query=Query(), role="control")

    assert issubclass(EmptySiblingQueryError, ValueError)


def test_the_sibling_query_replaces_a_facet_in_whichever_home_it_was():
    leaf_query = QueryCanonical(
        variable=("rlut",), other_terms={"experiment": ("piClim-4xCO2",)}
    )

    replaced = sibling_query(leaf_query, TO_CONTROL)

    assert set_facets(replaced) == {
        "experiment": ("piClim-control",),
        "variable": ("rlut",),
    }
    assert replaced.other_terms == {}


def test_lineage_kinds_round_trip():
    original = requirement(
        name="both-kinds",
        tree=all_of(
            leaf(
                Query(variable="rlut", experiment="piClim-4xCO2"), "rlut"
            ).with_lineage(TO_CONTROL),
            leaf(Query(variable="tas", experiment="abrupt-4xCO2"), "tas").with_lineage(
                Ancestors(until=Query(experiment="piControl"), role="pi")
            ),
        ),
        group_by=("model",),
    )

    loaded = Requirement.model_validate_json(original.model_dump_json())

    assert loaded == original
    assert loaded.requirement_hash() == original.requirement_hash()
    kinds = [type(each.lineage).__name__ for each in loaded.tree.children]
    assert kinds == ["Sibling", "Ancestors"]


# ------------------------------------------------------------ refused when built


def test_a_leaf_of_the_siblings_own_kind_is_refused():
    with pytest.raises(SiblingOfItsOwnKindError, match="its sibling filed under"):
        leaf(Query(variable="rlut", experiment="piClim-control"), "rlut").with_lineage(
            TO_CONTROL
        )


def test_a_where_of_the_siblings_own_kind_is_refused():
    with pytest.raises(SiblingOfItsOwnKindError):
        requirement(
            name="erf",
            tree=leaf(Query(variable="rlut"), "rlut").with_lineage(TO_CONTROL),
            where=Query(experiment="piClim-control"),
            group_by=GROUP_BY,
        )


def covers() -> Covers:
    """A `Covers`, which cannot judge a sibling"""
    return Covers(role="control", mode="containment", pad=None, ideal_pad=NO_PADDING)


def test_covers_on_a_sibling_is_refused():
    with pytest.raises(CoversOnASiblingError, match="no branch point"):
        leaf(Query(variable="rlut"), "rlut").with_lineage(TO_CONTROL).with_constraints(
            covers()
        )


def test_covers_on_a_sibling_is_refused_whichever_comes_first():
    with pytest.raises(CoversOnASiblingError):
        leaf(Query(variable="rlut"), "rlut").with_constraints(covers()).with_lineage(
            TO_CONTROL
        )


def test_same_time_range_on_a_sibling_names_only_its_members():
    # A sibling has no parents in between, so there is no `chain.0` to compare.
    with pytest.raises(
        SameTimeRangeNotInLineageError, match=re.escape("names 'chain.0'")
    ):
        leaf(Query(variable="rlut"), "rlut").with_lineage(TO_CONTROL).with_constraints(
            SameTimeRange(roles=("self", "chain.0"))
        )


# ------------------------------------------------ the same period as its control


def timeslice() -> Requirement:
    """Get the ERF requirement, each variable over the same years as its control"""
    return erf(
        all_of(
            leaf(Query(variable="rlut"), "rlut"), leaf(Query(variable="rsut"), "rsut")
        )
        .where(Query(experiment="piClim-4xCO2"))
        .with_lineage(TO_CONTROL)
        .with_constraints(SameTimeRange(roles=("self", "control")))
    )


@pytest.fixture
def four(entry, control):
    """rlut (#1) and rsut (#2) from the run, and each one's control (#3, #4)"""
    return (
        entry(1),
        entry(2, variable="rsut"),
        control(3),
        control(4, variable="rsut"),
    )


def test_the_same_period_as_its_control_passes(four):
    catalogue = catalogue_with_time_info(
        four,
        time_ranges={each.id: recorded_range(121, 151, YEARLY_AXIS) for each in four},
    )

    (solution,) = solve(timeslice(), catalogue).satisfied.values()

    assert solution.notes == ()


def test_a_longer_control_degrades_naming_what_they_share(four):
    # NorESM2-LM r1i1p2f1: a 90-year control against a 30-year piClim-4xCO2.
    catalogue = catalogue_with_time_info(
        four,
        time_ranges={
            1: recorded_range(1, 31, YEARLY_AXIS),
            2: recorded_range(1, 31, YEARLY_AXIS),
            3: recorded_range(1, 91, YEARLY_AXIS),
            4: recorded_range(1, 31, YEARLY_AXIS),
        },
    )

    (solution,) = solve(timeslice(), catalogue).satisfied.values()

    (note,) = solution.notes
    assert note == (
        "rlut: SameTimeRange: they share only 1 to 30: rlut (#1) 1 to 30; "
        "control.rlut (#3) 1 to 90"
    )


def test_a_control_in_other_years_fails_only_its_variable(four):
    catalogue = catalogue_with_time_info(
        four,
        time_ranges={
            1: recorded_range(1, 31, YEARLY_AXIS),
            2: recorded_range(1, 31, YEARLY_AXIS),
            3: recorded_range(1, 31, YEARLY_AXIS),
            4: recorded_range(101, 131, YEARLY_AXIS),
        },
    )

    result = solve(timeslice(), catalogue)

    assert len(result.unsatisfied) == 1
    message = explained(result)
    assert "rsut: SameTimeRange: no period is in all of them" in message
    assert "rlut: SameTimeRange" not in message


def test_an_unrecorded_control_asks_for_enrichment(four):
    catalogue = catalogue_with_time_info(
        four,
        time_ranges={
            each.id: recorded_range(1, 31, YEARLY_AXIS) for each in four if each.id != 4
        },
    )

    result = solve(timeslice(), catalogue)

    assert len(result.couldnt_answer) == 1
    assert [
        (each.dataset_version_id, each.missing) for each in result.enrich_by_id_inputs
    ] == [(4, MissingTimeFact.TIME_RANGE)]


# ------------------------------------- the same period as an ancestor, on a leaf too

TO_PICONTROL = Ancestors(until=Query(experiment="piControl"), role="control")
"""A projection's parents, back to piControl"""


def projection(*roles: str) -> Requirement:
    """Get a requirement on an ssp585 run, checking it against its ancestors"""
    return erf(
        leaf(Query(variable="rlut"), "rlut")
        .where(Query(experiment="ssp585"))
        .with_lineage(TO_PICONTROL)
        .with_constraints(SameTimeRange(roles=roles))
    )


@pytest.fixture
def chain(entry):
    """ssp585 (#1), branched from historical (#2), branched from piControl (#3)"""
    entries = (
        entry(1, experiment="ssp585"),
        entry(2, experiment="historical"),
        entry(3, experiment="piControl"),
    )

    def factory(ranges):
        return catalogue_with_time_info(
            entries,
            parents={1: 2, 2: 3, 3: None},
            time_ranges={
                entry_id: recorded_range(start, end, YEARLY_AXIS)
                for entry_id, (start, end) in ranges.items()
            },
        )

    return factory


def test_a_parent_in_between_is_named_by_its_place_in_the_chain(chain):
    catalogue = chain({1: (2015, 2101), 2: (2000, 2051), 3: (1, 501)})

    (solution,) = solve(projection("self", "chain.0"), catalogue).satisfied.values()

    (note,) = solution.notes
    assert note == (
        "rlut: SameTimeRange: they share only 2015 to 2050: rlut (#1) 2015 to 2100; "
        "chain.0.rlut (#2) 2000 to 2050"
    )


def test_the_end_named_twice_is_compared_once(chain):
    # The lineage's role and `end` are one member, piControl.
    catalogue = chain({1: (1, 31), 2: (1, 31), 3: (1, 91)})

    (solution,) = solve(
        projection("self", "control", "end"), catalogue
    ).satisfied.values()

    (note,) = solution.notes
    assert note == (
        "rlut: SameTimeRange: they share only 1 to 30: rlut (#1) 1 to 30; "
        "control.rlut (#3) 1 to 90"
    )


# ------------------------------------------------------------- fixes: the user chooses

MODEL_A = SiblingFixKey(
    project="CMIP6", model="ModelA", sibling_experiment="piClim-control"
)
"""A fix for every run's piClim-control, in the one model the tests use"""


def two_controls(entry, control):
    """A run, and a control published under two variants, as MODEL_A's was"""
    return InMemoryCatalogue(
        entries=(
            entry(1, "r2i1p1f1"),
            control(2, "r1i1p1f1"),
            control(3, "r11i1p1f1"),
        )
    )


def test_a_fix_settles_an_ambiguous_choice(entry, control):
    fixes = sibling_fixes_from_mapping(
        {MODEL_A: SiblingFix("r11i1p1f1", reason="the modelling group say so")}
    )

    result = solve(erf(), two_controls(entry, control), sibling_fixes=fixes)

    (solution,) = result.satisfied.values()
    assert solution.one("control.rlut").id == 3
    assert (
        "the sibling a fix chooses, variant_label r11i1p1f1, with the same model and "
        "institution, reported the same way: the modelling group say so"
        in explained(result)
    )


def test_a_fix_overrides_the_rules_own_choice(entry, control):
    # The rule would prefer the run's own variant, r2.
    catalogue = InMemoryCatalogue(
        entries=(entry(1, "r2i1p1f1"), control(2, "r1i1p1f1"), control(3, "r2i1p1f1"))
    )
    fixes = sibling_fixes_from_mapping({MODEL_A: SiblingFix("r1i1p1f1", reason="ours")})

    (solution,) = solve(erf(), catalogue, sibling_fixes=fixes).satisfied.values()

    assert solution.one("control.rlut").id == 2


def test_the_most_specific_fix_wins(entry, control):
    catalogue = InMemoryCatalogue(
        entries=(
            entry(1, "r2i1p1f1"),
            entry(4, "r3i1p1f1"),
            control(2, "r1i1p1f1"),
            control(3, "r11i1p1f1"),
        )
    )
    fixes = sibling_fixes_from_mapping(
        {
            MODEL_A: SiblingFix("r1i1p1f1", reason="every run"),
            replace(MODEL_A, experiment="piClim-4xCO2", variant_label="r2i1p1f1"): (
                SiblingFix("r11i1p1f1", reason="this run")
            ),
        }
    )

    result = solve(erf(), catalogue, sibling_fixes=fixes)

    chosen = {
        solution.one("rlut").id: solution.one("control.rlut").id
        for solution in result.satisfied.values()
    }
    assert chosen == {1: 3, 4: 2}


def test_the_institution_breaks_a_tie_among_the_fixed_variant(entry, control):
    catalogue = InMemoryCatalogue(
        entries=(
            entry(1, "r2i1p1f1"),
            control(2, "r1i1p1f1", institution="InstituteB"),
            control(3, "r1i1p1f1"),
        )
    )
    fixes = sibling_fixes_from_mapping({MODEL_A: SiblingFix("r1i1p1f1", reason="ours")})

    (solution,) = solve(erf(), catalogue, sibling_fixes=fixes).satisfied.values()

    assert solution.one("control.rlut").id == 3


def test_a_fix_which_leaves_a_tie_is_ambiguous(entry, control):
    # The fixed variant published twice, by two other institutions: the fix chose the
    # simulation, and nothing chooses between its two datasets.
    catalogue = InMemoryCatalogue(
        entries=(
            entry(1, "r2i1p1f1"),
            control(2, "r1i1p1f1", institution="InstituteB"),
            control(3, "r1i1p1f1", institution="InstituteC"),
        )
    )
    fixes = sibling_fixes_from_mapping({MODEL_A: SiblingFix("r1i1p1f1", reason="ours")})

    result = solve(erf(), catalogue, sibling_fixes=fixes)

    assert len(result.ambiguous) == 1
    message = explained(result)
    assert "could be any of #2" in message
    assert "#3" in message


def test_a_fix_may_choose_another_physics_index_and_says_so(entry, control):
    catalogue = InMemoryCatalogue(entries=(entry(1, "r1i1p2f1"), control(2)))
    fixes = sibling_fixes_from_mapping({MODEL_A: SiblingFix("r1i1p1f1", reason="ours")})

    result = solve(erf(), catalogue, sibling_fixes=fixes)

    assert len(result.satisfied) == 1
    assert (
        "(its physics index is p1 and this run's p2, which the rule would have "
        "refused)" in explained(result)
    )


def test_a_fix_still_needs_the_variable_reported_the_same_way(entry, control):
    catalogue = InMemoryCatalogue(entries=(entry(1), control(2, grid_label="gr")))
    fixes = sibling_fixes_from_mapping({MODEL_A: SiblingFix("r1i1p1f1", reason="ours")})

    result = solve(erf(), catalogue, sibling_fixes=fixes)

    assert len(result.unsatisfied) == 1
    assert "a fix chooses variant_label r1i1p1f1 (ours)" in explained(result)


def test_a_fix_whose_sibling_is_missing_is_unsatisfied_not_ignored(entry, control):
    # The rule alone would have chosen #2; a fix that no longer applies is shown.
    catalogue = InMemoryCatalogue(entries=(entry(1), control(2)))
    fixes = sibling_fixes_from_mapping({MODEL_A: SiblingFix("r9i1p1f1", reason="ours")})

    result = solve(erf(), catalogue, sibling_fixes=fixes)

    assert len(result.unsatisfied) == 1
    assert (
        "a fix chooses variant_label r9i1p1f1 (ours), and none of the 1 dataset(s)"
        in explained(result)
    )


@pytest.mark.parametrize(
    "elsewhere",
    [
        pytest.param({"model": "ModelB"}, id="model"),
        pytest.param({"project": "CMIP7"}, id="project"),
        pytest.param({"sibling_experiment": "piClim-other"}, id="sibling-experiment"),
        pytest.param({"experiment": "piClim-aer"}, id="experiment"),
        pytest.param({"variant_label": "r3i1p1f1"}, id="variant"),
    ],
)
def test_a_fix_for_other_runs_does_not_apply(entry, control, elsewhere):
    fixes = sibling_fixes_from_mapping(
        {replace(MODEL_A, **elsewhere): SiblingFix("r11i1p1f1", reason="ours")}
    )

    result = solve(erf(), two_controls(entry, control), sibling_fixes=fixes)

    assert len(result.ambiguous) == 1


def test_fixes_in_two_sibling_experiments_are_ambiguous(entry, control):
    two = Sibling(
        query=Query(experiment=("piClim-control", "piClim-other")), role="control"
    )
    req = erf(
        leaf(Query(variable="rlut"), "rlut")
        .where(Query(experiment="piClim-4xCO2"))
        .with_lineage(two)
    )
    fixes = sibling_fixes_from_mapping(
        {
            MODEL_A: SiblingFix("r1i1p1f1", reason="ours"),
            replace(MODEL_A, sibling_experiment="piClim-other"): SiblingFix(
                "r1i1p1f1", reason="ours"
            ),
        }
    )

    result = solve(
        req, InMemoryCatalogue(entries=(entry(1), control(2))), sibling_fixes=fixes
    )

    assert len(result.ambiguous) == 1
    assert "Narrow the sibling's query to one experiment" in explained(result)


def test_a_custom_rule_is_handed_the_fix(entry, control):
    seen = []

    class Recording:
        facets_read = DEFAULT_SIBLING_MATCHER.facets_read

        def __call__(self, anchor, candidates, fix=None):
            seen.append(fix)
            return DEFAULT_SIBLING_MATCHER(anchor, candidates, fix)

    choice = SiblingFix("r1i1p1f1", reason="ours")
    solve(
        erf(),
        InMemoryCatalogue(entries=(entry(1), control(2))),
        sibling_matchers={"CMIP6": Recording()},
        sibling_fixes=sibling_fixes_from_mapping({MODEL_A: choice}),
    )

    assert seen == [choice]


def test_the_facets_a_fix_is_looked_up_by_are_loaded():
    custom = FacetSiblingMatcher(simulation=(), dataset=("realm",))

    assert {"model", "experiment", "variant_label"} <= facets_read(
        erf(), {"CMIP6": custom}
    )


def test_a_fix_needs_a_reason():
    with pytest.raises(EmptySiblingFixReasonError, match="gives no reason"):
        SiblingFix("r1i1p1f1", reason="  ")


def test_equally_specific_fixes_which_disagree_are_refused():
    by_experiment = replace(MODEL_A, experiment="piClim-4xCO2")
    by_variant = replace(MODEL_A, variant_label="r2i1p1f1")

    with pytest.raises(SiblingFixesConflictError, match="Neither is more specific"):
        sibling_fixes_from_mapping(
            {
                by_experiment: SiblingFix("r1i1p1f1", reason="ours"),
                by_variant: SiblingFix("r11i1p1f1", reason="ours"),
            }
        )


def test_equally_specific_fixes_which_agree_are_kept():
    lookup = sibling_fixes_from_mapping(
        {
            replace(MODEL_A, experiment="piClim-4xCO2"): SiblingFix("r1", reason="a"),
            replace(MODEL_A, variant_label="r2i1p1f1"): SiblingFix("r1", reason="b"),
        }
    )

    run = replace(MODEL_A, experiment="piClim-4xCO2", variant_label="r2i1p1f1")
    assert lookup(run).variant_label == "r1"


def test_no_fix_applies_by_default():
    assert no_sibling_fixes(MODEL_A) is None


def test_sibling_fixes_are_found_with_the_parent_ones():
    assert esmporium.fixes.SiblingFix is SiblingFix
    assert esmporium.fixes.sibling_fixes_from_mapping is sibling_fixes_from_mapping
