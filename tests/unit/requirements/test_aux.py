"""
Tests of `Aux` in requirements: a solve reads each data version's recorded aux link

Worked on UKESM1-0-LL r1i1p1f1, `nbp` needing `sftlf`, with its piControl `nbp` as
control: UKESM1-0-LL published `sftlf` for piControl only.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from esmporium.query import Query
from esmporium.requirements import (
    Ancestors,
    Aux,
    AuxStatus,
    DatasetRef,
    DuplicateAuxRoleError,
    ExplanationStatusNotOk,
    FindAuxInput,
    InMemoryCatalogue,
    RecordedAuxLink,
    VersionPin,
    leaf,
    requirement,
    solve,
)

SHARED = {"model": "UKESM1-0-LL", "variant_label": "r1i1p1f1", "grid_label": "gn"}

TO_CONTROL = Ancestors(until=Query(experiment="piControl"), role="control")

SFTLF = Aux(variable="sftlf", required=True)


@pytest.fixture
def entries(make_entry):
    """nbp in 1pctCO2 (#1) and piControl (#2), and piControl's sftlf (#10)"""
    return (
        make_entry(1, experiment="1pctCO2", variable="nbp", **SHARED),
        make_entry(2, experiment="piControl", variable="nbp", **SHARED),
        make_entry(
            10,
            experiment="piControl",
            variable="sftlf",
            reporting_interval="fx",
            dataset_id=10,
            **SHARED,
        ),
    )


def found(aux_id=10, basis="SameModelGrid: piControl r1i1p1f1"):
    """A link to `aux_id`"""
    return RecordedAuxLink(AuxStatus.FOUND, aux_id=aux_id, basis=basis)


def land(*aux, lineage=None, **kwargs):
    """A requirement on 1pctCO2 nbp, with `aux`"""
    tree = leaf(Query(variable="nbp", experiment="1pctCO2"), "nbp").with_aux(*aux)
    if lineage is not None:
        tree = tree.with_lineage(lineage)

    return requirement(name="land", tree=tree, group_by=("model",), **kwargs)


def catalogue(entries, links, parents=None):
    """An in-memory catalogue holding `links`"""
    return InMemoryCatalogue(
        entries=entries, parents=parents or {}, aux_links=dict(links)
    )


def test_aux_via_link(entries):
    result = solve(land(SFTLF), catalogue(entries, {(1, "sftlf"): found()}))

    (solution,) = result.satisfied.values()
    assert solution.one("nbp.sftlf").id == 10
    assert "SameModelGrid: piControl r1i1p1f1" in result.explain()


def test_aux_role_defaults_to_variable():
    assert Aux(variable="sftlf", required=True).role_name == "sftlf"
    assert Aux(variable="sftlf", required=True, role="land").role_name == "land"


def test_required_has_no_default():
    with pytest.raises(ValidationError, match="required"):
        Aux(variable="sftlf")


def test_duplicate_aux_roles():
    with pytest.raises(DuplicateAuxRoleError, match="'sftlf'"):
        leaf(Query(variable="nbp"), "nbp").with_aux(SFTLF, SFTLF)


def test_land_and_ocean_fractions(entries, make_entry):
    sftof = make_entry(11, experiment="piControl", variable="sftof", **SHARED)
    links = {(1, "sftlf"): found(), (1, "sftof"): found(11)}
    req = land(SFTLF, Aux(variable="sftof", required=True))

    result = solve(req, catalogue((*entries, sftof), links))

    (solution,) = result.satisfied.values()
    assert solution.one("nbp.sftlf").id == 10
    assert solution.one("nbp.sftof").id == 11


def test_aux_not_looked_for_is_couldnt_answer_even_when_optional(entries):
    for required in (True, False):
        req = land(Aux(variable="sftlf", required=required))

        result = solve(req, catalogue(entries, {}))

        (group,) = result.couldnt_answer.values()
        assert group.status is ExplanationStatusNotOk.NEEDS_FIND_AUX
        assert result.find_aux_by_id_inputs == (FindAuxInput(1, "sftlf"),)


def test_missing_required_aux(entries):
    none = RecordedAuxLink(
        AuxStatus.NONE_FOUND, basis="SameRun accepted none of the 1 candidate(s)"
    )

    result = solve(land(SFTLF), catalogue(entries, {(1, "sftlf"): none}))

    assert len(result.unsatisfied) == 1


def test_none_found_names_the_linker(entries):
    none = RecordedAuxLink(
        AuxStatus.NONE_FOUND, basis="SameRun accepted none of the 1 candidate(s)"
    )

    result = solve(land(SFTLF), catalogue(entries, {(1, "sftlf"): none}))

    assert "no sftlf linked (SameRun accepted none" in result.explain()


def test_optional_aux_missing_listed_in_missing_aux(entries):
    none = RecordedAuxLink(AuxStatus.NONE_FOUND, basis="SameModelGrid found none")
    req = land(Aux(variable="areacella", required=False))

    result = solve(req, catalogue(entries, {(1, "areacella"): none}))

    ((key, missing),) = result.missing_aux.items()
    (each,) = missing
    assert (each.role, each.aux_role, each.variable) == (
        "nbp",
        "nbp.areacella",
        "areacella",
    )
    assert each.dataset_version_id == 1
    assert key in result.satisfied


def test_retracted_linked_aux(entries, make_entry):
    retracted = make_entry(
        12, experiment="piControl", variable="sftlf", retracted=True, **SHARED
    )
    links = {(1, "sftlf"): found(12)}

    required = solve(land(SFTLF), catalogue((*entries, retracted), links))
    optional = solve(
        land(Aux(variable="sftlf", required=False)),
        catalogue((*entries, retracted), links),
    )

    assert len(required.unsatisfied) == 1
    assert "is retracted; re-link" in required.explain()
    assert len(optional.missing_aux) == 1


def test_ambiguous_link_is_ambiguous(entries):
    tied = RecordedAuxLink(
        AuxStatus.AMBIGUOUS, basis="SameModelGrid accepted 2", tied=(10, 11)
    )

    result = solve(land(SFTLF), catalogue(entries, {(1, "sftlf"): tied}))

    assert len(result.ambiguous) == 1
    assert "SameModelGrid accepted 2" in result.explain()


def test_aux_for_lineage_members(entries):
    links = {(1, "sftlf"): found(), (2, "sftlf"): found()}

    result = solve(
        land(SFTLF, lineage=TO_CONTROL),
        catalogue(entries, links, parents={1: 2, 2: None}),
    )

    (solution,) = result.satisfied.values()
    assert solution.one("nbp.sftlf").id == 10
    assert solution.one("control.nbp.sftlf").id == 10


def test_one_aux_serves_many_roles(entries):
    # The same assertion as above, from the other side: one aux version, two roles.
    links = {(1, "sftlf"): found(), (2, "sftlf"): found()}

    result = solve(
        land(SFTLF, lineage=TO_CONTROL),
        catalogue(entries, links, parents={1: 2, 2: None}),
    )

    assert result.download_by_id_inputs.count(10) == 1


def test_aux_only_for_the_anchor_when_for_lineage_false(entries):
    only_anchor = Aux(variable="sftlf", required=True, for_lineage=False)
    links = {(1, "sftlf"): found()}

    result = solve(
        land(only_anchor, lineage=TO_CONTROL),
        catalogue(entries, links, parents={1: 2, 2: None}),
    )

    (solution,) = result.satisfied.values()
    assert "control.nbp.sftlf" not in solution.roles


def test_pins_do_not_reach_aux(entries):
    req = land(SFTLF, version_pins=(VersionPin(DatasetRef(id=10), "19990101"),))

    result = solve(req, catalogue(entries, {(1, "sftlf"): found()}))

    (solution,) = result.satisfied.values()
    assert solution.one("nbp.sftlf").id == 10
    assert all(pin.dataset.id != 10 for pin in result.version_pins())


def test_aux_in_download_inputs_not_enrich_inputs(entries):
    result = solve(land(SFTLF), catalogue(entries, {(1, "sftlf"): found()}))

    assert 10 in result.download_by_id_inputs
    assert result.enrich_by_id_inputs == ()
