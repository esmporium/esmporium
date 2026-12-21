"""
Tests of the aux linkers: `SameRun`, `SameModelGrid`, and the rankings handed to them

The cases are the ones live CMIP6 turned up (2026-12-17): UKESM1-0-LL publishes
`sftlf` for piControl only, EC-Earth3 per run, NorCPM1 one dataset with two versions
both flagged latest, and ocean data on `gr` with aux on `gn` only.
"""

from __future__ import annotations

import json

import pytest

from esmporium.requirements import (
    CLOSEST_FIRST,
    FIXED_FIRST,
    NEWEST_VERSION,
    SameModelGrid,
    SameRun,
)
from esmporium.requirements.aux_linking import stored_form

CMIP6 = {"project": "CMIP6", "model": "UKESM1-0-LL", "grid_label": "gn"}


@pytest.fixture
def entry(make_entry):
    """Get a factory for one CMIP6 dataset version"""

    def factory(entry_id, experiment, variant_label="r1i1p1f1", **facets):
        return make_entry(
            entry_id,
            dataset_id=facets.pop("dataset_id", entry_id),
            label=f"e{entry_id}",
            **{
                **CMIP6,
                "experiment": experiment,
                "variant_label": variant_label,
                "reporting_interval": facets.pop("reporting_interval", "fx"),
                "variable": facets.pop("variable", "sftlf"),
                **facets,
            },
        )

    return factory


@pytest.fixture
def nbp(entry):
    """UKESM1-0-LL 1pctCO2 nbp, the data version"""
    return entry(1, "1pctCO2", reporting_interval="mon", variable="nbp")


def test_same_run_links_its_own_run(entry, nbp):
    own = entry(10, "1pctCO2")

    decision = SameRun().link(nbp, [own, entry(11, "piControl")])

    assert decision.chosen is own
    assert decision.accepted == 1


def test_same_run_none_found_for_another_run(entry, nbp):
    decision = SameRun().link(nbp, [entry(11, "piControl")])

    assert decision.chosen is None
    assert not decision.tied
    assert "SameRun accepted none of the 1 candidate(s)" in decision.basis


def test_same_model_grid_falls_back_to_another_experiment(entry, nbp):
    control = entry(11, "piControl")

    decision = SameModelGrid().link(nbp, [control])

    assert decision.chosen is control
    assert "piControl r1i1p1f1" in decision.basis


def test_same_model_grid_never_crosses_grid(entry, nbp):
    decision = SameModelGrid().link(nbp, [entry(11, "1pctCO2", grid_label="gr")])

    assert decision.chosen is None


def test_same_model_grid_crosses_physics_when_it_must(entry, nbp):
    other_physics = entry(11, "piControl", variant_label="r1i1p2f1")

    assert SameModelGrid().link(nbp, [other_physics]).chosen is other_physics


def test_linkers_ignore_institution(entry, nbp):
    elsewhere = entry(10, "1pctCO2", institution="MOHC")

    assert SameRun().link(nbp, [elsewhere]).chosen is elsewhere


def test_cmip5_fx_r0i0p_links(make_entry):
    data = make_entry(
        1,
        project="CMIP5",
        model="CCSM4",
        experiment="rcp45",
        variant_label="r1i1p1",
        grid_label=None,
    )
    fx = make_entry(
        2,
        project="CMIP5",
        model="CCSM4",
        experiment="rcp45",
        variant_label="r0i0p1",
        grid_label=None,
    )
    other_physics = make_entry(
        3,
        project="CMIP5",
        model="CCSM4",
        experiment="rcp45",
        variant_label="r0i0p2",
        grid_label=None,
    )

    assert SameRun().link(data, [fx, other_physics]).chosen is fx


def test_no_rank_two_candidates_recorded_ambiguous(entry, nbp):
    decision = SameModelGrid(rank=()).link(
        nbp, [entry(10, "1pctCO2"), entry(11, "piControl")]
    )

    assert decision.chosen is None
    assert [each.id for each in decision.tied] == [10, 11]
    assert "ranking by nothing" in decision.basis


def test_same_model_grid_prefers_the_datas_own_run_by_default(entry, nbp):
    own_run = entry(10, nbp.experiment)
    decision = SameModelGrid().link(nbp, [own_run, entry(11, "piControl")])

    assert decision.chosen is own_run


def test_closest_first_prefers_its_own_run(entry, nbp):
    linker = SameModelGrid(rank=CLOSEST_FIRST)

    decision = linker.link(
        nbp, [entry(11, "piControl"), entry(10, "1pctCO2"), entry(12, "historical")]
    )

    assert decision.chosen.id == 10


def test_rank_tie_recorded_ambiguous(entry, nbp):
    # Two other experiments, both one level away: still a tie after ranking.
    linker = SameModelGrid(rank=CLOSEST_FIRST)

    decision = linker.link(nbp, [entry(11, "piControl"), entry(12, "historical")])

    assert decision.chosen is None
    assert len(decision.tied) == 2


def test_newest_version_breaks_norcpm1s_tie(entry, nbp):
    older = entry(10, "1pctCO2", dataset_id=99, version="20190101")
    newer = entry(11, "1pctCO2", dataset_id=99, version="20200101")

    assert SameRun().link(nbp, [older, newer]).chosen is None
    assert SameRun(rank=NEWEST_VERSION).link(nbp, [older, newer]).chosen is newer


def test_fixed_first_prefers_fx(entry, nbp):
    monthly = entry(10, "1pctCO2", reporting_interval="mon")
    fixed = entry(11, "1pctCO2")

    assert SameRun(rank=FIXED_FIRST).link(nbp, [monthly, fixed]).chosen is fixed


def test_injected_linker_round_trips():
    linker = SameModelGrid(rank=(*CLOSEST_FIRST, *NEWEST_VERSION))

    stored = json.loads(stored_form(linker))
    reloaded = SameModelGrid.model_validate(
        {k: v for k, v in stored.items() if k != "type"}
    )

    assert stored["type"] == "esmporium.requirements.aux_linking:SameModelGrid"
    assert [each["type"] for each in stored["rank"]] == [
        "esmporium.requirements.aux_linking:Closeness",
        "esmporium.requirements.aux_linking:AuxNewestVersion",
    ]
    assert reloaded == linker
