"""
Tests of ranking: `rank` (which dataset fills a role) and `version_rank` (which
version of a dataset), and of rankers stored with their import path
"""

from __future__ import annotations

import json

import pytest
from pydantic import BaseModel, ConfigDict

from esmporium.query import Query
from esmporium.requirements import (
    Cardinality,
    FacetRank,
    InMemoryCatalogue,
    LatestFirst,
    NewestVersion,
    NotARankerError,
    NotSerialisableRankerError,
    Requirement,
    UnrankableFacetError,
    UnresolvableRankerError,
    leaf,
    requirement,
    solve,
)

SHARED = {"model": "ModelA", "variant_label": "r1i1p1f1", "experiment": "historical"}


class PreferInstitution(BaseModel):
    """A user's own ranker, as a user would write one in their own package"""

    model_config = ConfigDict(frozen=True)
    institution: str

    def rank(self, candidates):
        return [0 if each.institution == self.institution else 1 for each in candidates]

    def describe(self):
        return f"institution {self.institution} first"


class RanksWithoutDescribing:
    """A ranker missing `describe`"""

    def rank(self, candidates):
        return [0 for _ in candidates]


class NotAModel:
    """A ranker which is not a pydantic model, so cannot be stored"""

    def rank(self, candidates):
        return [0 for _ in candidates]

    def describe(self):
        return "nothing"


@pytest.fixture
def three(make_entry):
    """tas on gn, tas on gr, uas on gn, all in one group"""
    return InMemoryCatalogue(
        entries=(
            make_entry(1, variable="tas", grid_label="gn", **SHARED),
            make_entry(2, variable="tas", grid_label="gr", **SHARED),
            make_entry(3, variable="uas", grid_label="gn", **SHARED),
        )
    )


def wind(*rank, **kwargs) -> Requirement:
    """One leaf which either variable fills"""
    return requirement(
        name="wind",
        tree=leaf(Query(variable=("tas", "uas")), "wind"),
        group_by=("model",),
        rank=rank,
        **kwargs,
    )


def filled(result) -> list[int]:
    """The ids filling `wind` in the one satisfied group"""
    (solution,) = result.satisfied.values()
    return sorted(entry.id for entry in solution.roles["wind"])


GRID = FacetRank("grid_label", ("gn", "gr"))
VARIABLE = FacetRank("variable", ("uas", "tas"))


def test_rank_applies_in_the_order_written(three):
    # Grid first leaves #1 and #3, then variable keeps uas.
    assert filled(solve(wind(GRID, VARIABLE), three)) == [3]
    # Variable first leaves #3 alone.
    assert filled(solve(wind(VARIABLE, GRID), three)) == [3]

    tas_first = FacetRank("variable", ("tas", "uas"))
    # Variable first leaves #1 and #2, then grid keeps gn.
    assert filled(solve(wind(tas_first, GRID), three)) == [1]


def test_rank_order_is_part_of_the_hash():
    assert wind(GRID, VARIABLE).requirement_hash() != (
        wind(VARIABLE, GRID).requirement_hash()
    )


def test_rank_refuses_a_dict():
    with pytest.raises(NotARankerError, match=r"the `prefer=.*` dictionary is gone"):
        wind({"grid_label": ("gn",)})


def test_unlisted_value_ranks_last_not_dropped(make_entry):
    only_gr = InMemoryCatalogue(
        entries=(make_entry(2, variable="tas", grid_label="gr", **SHARED),)
    )

    assert filled(solve(wind(FacetRank("grid_label", ("gn",))), only_gr)) == [2]


def test_user_defined_ranker_round_trips():
    req = wind(PreferInstitution(institution="MOHC"), GRID)

    stored = json.loads(req.model_dump_json())
    reloaded = Requirement.model_validate_json(req.model_dump_json())

    assert stored["rank"][0] == {
        "type": "test_ranking:PreferInstitution"
        if PreferInstitution.__module__ == "test_ranking"
        else f"{PreferInstitution.__module__}:PreferInstitution",
        "institution": "MOHC",
    }
    assert reloaded == req
    assert reloaded.requirement_hash() == req.requirement_hash()


def test_ranker_must_be_a_pydantic_model():
    req = wind(NotAModel())

    with pytest.raises(Exception, match="is not a pydantic model"):
        req.model_dump_json()


def test_not_serialisable_ranker_error_names_the_class():
    assert "NotAModel" in str(NotSerialisableRankerError(NotAModel()))


def test_unresolvable_ranker_import_path():
    stored = json.loads(wind(GRID).model_dump_json())
    stored["rank"][0]["type"] = "nowhere.at_all:Ranker"

    with pytest.raises(UnresolvableRankerError, match="Cannot load the ranker"):
        Requirement.model_validate(stored)


def test_ranker_without_describe_refused():
    with pytest.raises(NotARankerError, match="`describe\\(\\)` method"):
        wind(RanksWithoutDescribing())


def test_facet_rank_other_terms_unchecked(make_entry):
    # Built with a name no query class knows, and no candidate records it: it ranks
    # every candidate equally, so the tie is reported.
    req = wind(FacetRank("cordex:driving_source_id", ("X",), other_terms=True))
    catalogue = InMemoryCatalogue(
        entries=(
            make_entry(1, variable="tas", **SHARED),
            make_entry(2, variable="uas", **SHARED),
        )
    )

    assert len(solve(req, catalogue).ambiguous) == 1


def test_unrankable_facet_raised_by_facet_rank(three):
    with pytest.raises(UnrankableFacetError, match="for wind on 'activity'"):
        solve(wind(FacetRank("activity", ("CMIP",))), three)


def test_cardinality_all_still_one_per_dataset(make_entry):
    entries = (
        make_entry(1, version="20190101", dataset_id=1, variable="tas", **SHARED),
        make_entry(2, version="20200101", dataset_id=1, variable="tas", **SHARED),
        make_entry(3, version="20200101", dataset_id=2, variable="uas", **SHARED),
    )

    result = solve(
        wind(cardinality=Cardinality.ALL), InMemoryCatalogue(entries=entries)
    )

    assert filled(result) == [2, 3]


def test_ambiguous_message_describes_each_ranker(three):
    result = solve(wind(FacetRank("variable", ("tas",))), three)

    assert "Ranking by variable: 'tas' did not narrow this to one" in result.explain()


# --------------------------------------------------------------------- versions


@pytest.fixture
def versions(make_entry):
    """Two versions of one dataset: the older flagged latest (it happens)"""
    return InMemoryCatalogue(
        entries=(
            make_entry(1, version="20200101", dataset_id=7, **SHARED, variable="tas"),
            make_entry(
                2,
                version="20210101",
                is_latest=False,
                dataset_id=7,
                **SHARED,
                variable="tas",
            ),
        )
    )


def tas(**kwargs) -> Requirement:
    """One leaf on tas"""
    return requirement(
        name="tas",
        tree=leaf(Query(variable="tas"), "tas"),
        group_by=("model",),
        **kwargs,
    )


def version_of(result) -> str:
    (solution,) = result.satisfied.values()
    return solution.one("tas").version


def test_newest_version_is_the_default(versions):
    assert version_of(solve(tas(), versions)) == "20210101"


def test_latest_first(versions):
    req = tas(version_rank=(LatestFirst(), NewestVersion()))

    assert version_of(solve(req, versions)) == "20200101"


def test_empty_version_rank_is_one_version_only(versions):
    result = solve(tas(version_rank=()), versions)

    assert not result.satisfied
    assert "'20210101' and '20200101' left" in result.explain()


def test_version_tie_after_rankers_is_ambiguous(make_entry):
    both_latest = InMemoryCatalogue(
        entries=(
            make_entry(1, version="20200101", dataset_id=7, **SHARED, variable="tas"),
            make_entry(2, version="20210101", dataset_id=7, **SHARED, variable="tas"),
        )
    )

    result = solve(tas(version_rank=(LatestFirst(),)), both_latest)

    assert not result.satisfied
    explained = result.explain()
    assert "versions ESGF flags latest first" in explained
