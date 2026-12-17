"""
Tests of version pinning: `DatasetRef`, `VersionPin`, `allow_retracted` and
`one_version_only`, against the in-memory catalogue

The datasets are ACCESS-ESM1-5's, which the plan measured live: piControl `tas` has
v20191112, v20191214 and v20210316 (the latest).
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from esmporium.query import Query
from esmporium.requirements import (
    Ancestors,
    DatasetRef,
    DatasetRefMismatchError,
    DatasetRefNotFoundError,
    InMemoryCatalogue,
    Requirement,
    Sibling,
    TwoPinsForOneDatasetError,
    VersionPin,
    choose_version_per_dataset,
    leaf,
    requirement,
    solve,
)

PI_CONTROL = 10
"""Dataset ID of piControl `tas`"""

HISTORICAL = 20
"""Dataset ID of historical `tas`"""

FACETS = {
    "project": "CMIP6",
    "model": "ACCESS-ESM1-5",
    "variant_label": "r1i1p1f1",
    "variable": "tas",
    "reporting_interval": "mon",
    "grid_label": "gn",
}


@pytest.fixture
def control(make_entry):
    """Get piControl `tas`'s three versions, the last flagged latest"""
    return (
        make_entry(
            1,
            version="20191112",
            is_latest=False,
            dataset_id=PI_CONTROL,
            experiment="piControl",
            label="pic",
            **FACETS,
        ),
        make_entry(
            2,
            version="20191214",
            is_latest=False,
            dataset_id=PI_CONTROL,
            experiment="piControl",
            label="pic",
            **FACETS,
        ),
        make_entry(
            3,
            version="20210316",
            dataset_id=PI_CONTROL,
            experiment="piControl",
            label="pic",
            **FACETS,
        ),
    )


def control_leaf(**kwargs) -> Requirement:
    """Get a requirement for piControl `tas`, one group per model"""
    return requirement(
        name="control",
        tree=leaf(Query(variable="tas", experiment="piControl"), "tas"),
        group_by=("model",),
        **kwargs,
    )


def pin(version: str, dataset_id: int = PI_CONTROL) -> VersionPin:
    """Pin a dataset, by ID and model"""
    return VersionPin(DatasetRef(id=dataset_id, model="ACCESS-ESM1-5"), version)


def chosen(result) -> str:
    """The version filling `tas` in the one satisfied group"""
    (solution,) = result.satisfied.values()
    return solution.one("tas").version


# ------------------------------------------------------------------------- pins


def test_without_a_pin_the_newest_is_used(control):
    result = solve(control_leaf(), InMemoryCatalogue(entries=control))

    assert chosen(result) == "20210316"


def test_pinned_version_found_when_not_latest(control):
    req = control_leaf(version_pins=(pin("20191112"),))

    result = solve(req, InMemoryCatalogue(entries=control))

    assert chosen(result) == "20191112"


def test_pin_accepts_leading_v():
    assert pin("v20191112").version == "20191112"
    assert pin("v20191112") == pin("20191112")


def test_pinned_version_absent_is_unsatisfied_naming_the_pin(control):
    req = control_leaf(version_pins=(pin("20180101"),))

    result = solve(req, InMemoryCatalogue(entries=control))

    assert not result.satisfied
    assert any(
        "pinned to 20180101, which is not a version we hold" in note
        for note in result.notes
    )
    assert "ESGF1 Solr" in result.explain()


def test_pinned_retracted_version_fails_with_reason(control):
    retracted = (control[0].__class__(**{**control[0].__dict__, "retracted": True}),)
    catalogue = InMemoryCatalogue(entries=retracted + control[1:])
    req = control_leaf(version_pins=(pin("20191112"),))

    result = solve(req, catalogue)

    assert not result.satisfied
    assert any("is retracted" in note for note in result.notes)


def test_pinned_retracted_version_used_with_allow_retracted(control):
    retracted = (control[0].__class__(**{**control[0].__dict__, "retracted": True}),)
    catalogue = InMemoryCatalogue(entries=retracted + control[1:])
    req = control_leaf(version_pins=(pin("20191112"),), allow_retracted=True)

    assert chosen(solve(req, catalogue)) == "20191112"


def test_unused_pin_is_noted(control, make_entry):
    other = make_entry(9, dataset_id=99, label="other", **FACETS, experiment="x")
    req = control_leaf(version_pins=(pin("20200101", dataset_id=99),))

    result = solve(req, InMemoryCatalogue(entries=(*control, other)))

    assert chosen(result) == "20210316"
    assert any("matched no dataset" in note for note in result.notes)


def test_pin_applies_to_a_sibling(make_entry):
    run = make_entry(1, dataset_id=1, experiment="piClim-4xCO2", label="run", **FACETS)
    controls = tuple(
        make_entry(
            index,
            version=version,
            dataset_id=2,
            experiment="piClim-control",
            label="ctl",
            **FACETS,
        )
        for index, version in ((2, "20190101"), (3, "20200101"))
    )
    req = requirement(
        name="erf",
        tree=leaf(Query(variable="tas", experiment="piClim-4xCO2"), "tas").with_lineage(
            Sibling(query=Query(experiment="piClim-control"), role="control")
        ),
        group_by=("model",),
        version_pins=(VersionPin(DatasetRef(id=2), "20190101"),),
    )

    result = solve(req, InMemoryCatalogue(entries=(run, *controls)))

    (solution,) = result.satisfied.values()
    assert solution.one("control.tas").version == "20190101"


def ancestors_catalogue(make_entry, control):
    """historical (dataset 20) whose parent link records piControl v20200630"""
    child = make_entry(
        7, dataset_id=HISTORICAL, experiment="historical", label="hist", **FACETS
    )
    linked = make_entry(
        8,
        version="20200630",
        dataset_id=PI_CONTROL,
        experiment="piControl",
        label="pic",
        **FACETS,
    )
    return InMemoryCatalogue(entries=(child, *control, linked), parents={7: 8, 8: None})


def test_pin_never_applies_to_a_parent(make_entry, control):
    req = requirement(
        name="anomaly",
        tree=leaf(Query(variable="tas", experiment="historical"), "tas").with_lineage(
            Ancestors(until=Query(experiment="piControl"), role="control")
        ),
        group_by=("model",),
        version_pins=(pin("20191112"),),
    )

    result = solve(req, ancestors_catalogue(make_entry, control))

    (solution,) = result.satisfied.values()
    assert solution.one("control.tas").version == "20200630"


def test_pinned_leaf_also_a_parent_is_noted(make_entry, control):
    from esmporium.requirements import all_of  # noqa: PLC0415

    req = requirement(
        name="both",
        tree=all_of(
            leaf(Query(variable="tas", experiment="historical"), "hist").with_lineage(
                Ancestors(until=Query(experiment="piControl"), role="control")
            ),
            leaf(Query(variable="tas", experiment="piControl"), "pic"),
        ),
        group_by=("model",),
        version_pins=(pin("20191112"),),
    )

    result = solve(req, ancestors_catalogue(make_entry, control))

    (solution,) = result.satisfied.values()
    assert solution.one("pic").version == "20191112"
    assert solution.one("control.hist").version == "20200630"
    assert any("pins never reach parents" in note for note in result.notes)


def test_two_pins_for_one_dataset_raise(control):
    req = control_leaf(
        version_pins=(
            VersionPin(DatasetRef(id=PI_CONTROL), "20191112"),
            VersionPin(DatasetRef(model="ACCESS-ESM1-5", experiment="piControl"), "1"),
        )
    )

    with pytest.raises(TwoPinsForOneDatasetError, match="#10 is pinned more than once"):
        solve(req, InMemoryCatalogue(entries=control))


def test_the_same_ref_pinned_twice_is_refused_when_built():
    with pytest.raises(ValidationError, match="pinned more than once"):
        control_leaf(version_pins=(pin("20191112"), pin("20191214")))


def test_version_pins_round_trip_from_a_solve(control):
    first = solve(control_leaf(), InMemoryCatalogue(entries=control[1:]))
    locked = control_leaf().with_version_pins(first.version_pins())

    # A newer version is published; the locked requirement keeps the old one.
    result = solve(locked, InMemoryCatalogue(entries=control))

    assert chosen(first) == "20210316"
    assert chosen(result) == "20210316"
    (only,) = locked.version_pins
    assert only.dataset.id == PI_CONTROL
    assert only.dataset.model == "ACCESS-ESM1-5"

    older = solve(
        control_leaf().with_version_pins(
            solve(control_leaf(), InMemoryCatalogue(entries=control[:2])).version_pins()
        ),
        InMemoryCatalogue(entries=control),
    )
    assert chosen(older) == "20191214"


def test_pins_are_part_of_the_hash():
    plain = control_leaf()
    pinned = control_leaf(version_pins=(pin("20191112"),))

    assert plain.requirement_hash() != pinned.requirement_hash()
    assert (
        Requirement.model_validate_json(pinned.model_dump_json()).requirement_hash()
        == pinned.requirement_hash()
    )


# ------------------------------------------------------------------- DatasetRef


def test_dataset_ref_needs_something():
    with pytest.raises(ValidationError, match="needs an `id`"):
        DatasetRef()


def test_dataset_ref_by_id(control):
    assert InMemoryCatalogue(entries=control).resolve(DatasetRef(id=10)) == 10


def test_dataset_ref_by_filters(control):
    catalogue = InMemoryCatalogue(entries=control)

    assert catalogue.resolve(DatasetRef(experiment="piControl")) == PI_CONTROL


def test_dataset_ref_filters_matching_none_or_several_raise(control, make_entry):
    other = make_entry(9, dataset_id=99, label="other", **FACETS, experiment="x")
    catalogue = InMemoryCatalogue(entries=(*control, other))

    with pytest.raises(DatasetRefNotFoundError, match="no dataset"):
        catalogue.resolve(DatasetRef(model="CanESM5"))
    with pytest.raises(DatasetRefNotFoundError, match=r"2 datasets \(#10 and #99\)"):
        catalogue.resolve(DatasetRef(model="ACCESS-ESM1-5"))


def test_dataset_ref_id_failing_its_filters_raises(control):
    with pytest.raises(DatasetRefMismatchError, match="model is 'ACCESS-ESM1-5'"):
        InMemoryCatalogue(entries=control).resolve(DatasetRef(id=10, model="CanESM5"))


# ------------------------------------------------------------- one_version_only


def test_one_version_only_reports_ambiguous(control, make_entry):
    single = make_entry(
        9,
        dataset_id=99,
        label="can",
        **{**FACETS, "model": "CanESM5"},
        experiment="piControl",
    )
    req = control_leaf(one_version_only=True)

    result = solve(req, InMemoryCatalogue(entries=(*control, single)))

    assert len(result.satisfied) == 1
    assert len(result.ambiguous) == 1
    explained = result.explain()
    assert "'20210316', '20191214' and '20191112' left" in explained


def test_one_version_only_with_a_pin_is_settled(control):
    req = control_leaf(one_version_only=True, version_pins=(pin("20191214"),))

    assert chosen(solve(req, InMemoryCatalogue(entries=control))) == "20191214"


def test_one_version_only_lists_ambiguous_from_find(control):
    found = InMemoryCatalogue(entries=control).find(
        Query(variable="tas"), one_version_only=True
    )

    assert found == ()
    (each,) = found.ambiguous
    assert each.dataset_id == PI_CONTROL
    assert [entry.version for entry in each.versions] == [
        "20210316",
        "20191214",
        "20191112",
    ]


# ------------------------------------------------------------------- ordering


def test_cmip5_date_version_beats_short_version():
    rows = [("4",), ("20120727",), ("1",), ("20120115",)]

    choice = choose_version_per_dataset(
        [(1, rows)], version_of=lambda row: row[0], retracted_of=lambda _: False
    )

    assert choice.chosen == (("20120727",),)
