"""
Tests of [find_aux_by_id][esmporium.db.find_aux_by_id]: one narrow search per group,
the linker, and one link per data version and aux variable

The searcher is a stand-in which saves fixture datasets, as a real search would, so
nothing here touches ESGF.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from esmporium.db import (
    AuxFixError,
    AuxLinkSource,
    AuxLinkStatus,
    DatabaseCatalogue,
    DatasetVersion,
    DatasetVersionAuxLink,
    find_aux_by_id,
)
from esmporium.fixes import AuxFix
from esmporium.query import Query
from esmporium.requirements import (
    CLOSEST_FIRST,
    Aux,
    DatasetRef,
    DatasetRefNotFoundError,
    ExplanationStatusNotOk,
    FindAuxInput,
    SameModelGrid,
    SameRun,
    leaf,
    requirement,
    solve,
)

UKESM = {"project": "CMIP7", "model": "UKESM1-3-LL", "grid_label": "g126"}


class FakeSearcher:
    """Saves the aux datasets it is told about when asked, and records the queries"""

    def __init__(self, a_dataset_version, aux):
        self.a_dataset_version = a_dataset_version
        self.aux = aux
        self.queries = []
        self.saved = False

    def __call__(self, session, query):
        self.queries.append(query)
        if not self.saved:
            for facets in self.aux:
                self.a_dataset_version(session, **facets)
            self.saved = True


def sftlf(experiment, **facets):
    """One sftlf dataset's facets"""
    return {
        **UKESM,
        "experiment": experiment,
        "variable": "sftlf",
        "reporting_interval": "fx",
        **facets,
    }


@pytest.fixture
def data(engine, a_dataset_version):
    """1pctCO2 and piControl `nbp`, the data versions"""
    with Session(engine) as session:
        ids = (
            a_dataset_version(session, experiment="1pctCO2", variable="nbp", **UKESM),
            a_dataset_version(session, experiment="piControl", variable="nbp", **UKESM),
        )
        session.commit()

    return ids


def link_of(session, data_id, variable="sftlf"):
    """The link held for a data version and aux variable"""
    return session.exec(
        select(DatasetVersionAuxLink).where(
            DatasetVersionAuxLink.dataset_version_id == data_id,
            DatasetVersionAuxLink.aux_variable == variable,
        )
    ).one_or_none()


def run(session, data_ids, searcher, **kwargs):
    """Link `sftlf` for some data versions"""
    report = find_aux_by_id(
        session,
        [FindAuxInput(each, "sftlf") for each in data_ids],
        searcher=searcher,
        **kwargs,
    )
    session.flush()
    return report


def test_same_model_grid_links_ukesms_piControl_sftlf_to_both(
    engine, data, a_dataset_version
):
    searcher = FakeSearcher(a_dataset_version, [sftlf("piControl")])
    with Session(engine) as session:
        report = run(session, data, searcher)
        links = [link_of(session, each) for each in data]

    assert set(report.found) == {FindAuxInput(each, "sftlf") for each in data}
    assert links[0].aux_dataset_version_id == links[1].aux_dataset_version_id
    assert links[0].source == AuxLinkSource.LINKER
    assert "SameModelGrid" in links[0].linker


def test_none_found_is_recorded(engine, data, a_dataset_version):
    searcher = FakeSearcher(a_dataset_version, [sftlf("piControl")])
    with Session(engine) as session:
        report = run(session, data[:1], searcher, linker=SameRun())
        link = link_of(session, data[0])

    assert report.none_found == (FindAuxInput(data[0], "sftlf"),)
    assert link.status == AuxLinkStatus.NONE_FOUND
    assert link.aux_dataset_version_id is None


def test_ambiguous_is_recorded_with_its_ties(engine, data, a_dataset_version):
    searcher = FakeSearcher(
        a_dataset_version, [sftlf("piControl"), sftlf("historical")]
    )
    with Session(engine) as session:
        run(session, data[:1], searcher, linker=SameModelGrid(rank=()))
        link = link_of(session, data[0])

    assert link.status == AuxLinkStatus.AMBIGUOUS
    assert len(json.loads(link.tied_dataset_version_ids)) == 2


def test_relink_replaces_ambiguous(engine, data, a_dataset_version):
    searcher = FakeSearcher(a_dataset_version, [sftlf("piControl"), sftlf("1pctCO2")])
    with Session(engine) as session:
        run(session, data[:1], searcher, linker=SameModelGrid(rank=()))
        assert link_of(session, data[0]).status == AuxLinkStatus.AMBIGUOUS

        run(session, data[:1], searcher, linker=SameModelGrid(rank=CLOSEST_FIRST))
        link = link_of(session, data[0])

    assert link.status == AuxLinkStatus.FOUND


def test_already_linked_inputs_are_skipped(engine, data, a_dataset_version):
    searcher = FakeSearcher(a_dataset_version, [sftlf("piControl")])
    with Session(engine) as session:
        run(session, data[:1], searcher)
        again = run(session, data[:1], searcher, linker=SameRun())

    assert again.skipped == (FindAuxInput(data[0], "sftlf"),)
    assert len(searcher.queries) == 1


def test_relink_replaces(engine, data, a_dataset_version):
    searcher = FakeSearcher(a_dataset_version, [sftlf("piControl")])
    with Session(engine) as session:
        run(session, data[:1], searcher)
        run(session, data[:1], searcher, linker=SameRun(), relink=True)
        link = link_of(session, data[0])

    assert link.status == AuxLinkStatus.NONE_FOUND
    assert "SameRun" in link.linker


def test_one_link_per_version_and_variable(engine, data):
    with Session(engine) as session:
        for _ in range(2):
            session.add(
                DatasetVersionAuxLink(
                    dataset_version_id=data[0],
                    aux_variable="sftlf",
                    status=AuxLinkStatus.NONE_FOUND,
                    linker="{}",
                    basis="",
                    candidates=0,
                    source=AuxLinkSource.LINKER,
                )
            )
        with pytest.raises(IntegrityError):
            session.flush()


def test_one_search_per_model_grid_variable(engine, data, a_dataset_version):
    searcher = FakeSearcher(a_dataset_version, [sftlf("piControl")])
    with Session(engine) as session:
        report = run(session, data, searcher)

    assert len(searcher.queries) == 1
    assert len(report.searches) == 1


def test_search_sends_no_frequency(engine, data, a_dataset_version):
    searcher = FakeSearcher(a_dataset_version, [sftlf("piControl")])
    with Session(engine) as session:
        run(session, data[:1], searcher)

    (query,) = searcher.queries
    asked = query.model_dump(exclude_defaults=True)
    assert "reporting_interval" not in str(asked)
    assert "experiment" not in str(asked)
    assert "sftlf" in str(asked)


def test_retracted_aux_is_not_a_candidate(engine, data, a_dataset_version):
    def retracted_searcher(session, query):
        from esmporium.db import DatasetVersion  # noqa: PLC0415

        version = session.get(
            DatasetVersion, a_dataset_version(session, **sftlf("piControl"))
        )
        version.retracted = True
        session.add(version)

    with Session(engine) as session:
        run(session, data[:1], retracted_searcher)
        link = link_of(session, data[0])

    assert link.status == AuxLinkStatus.NONE_FOUND


def test_the_solve_loop_through_find_aux_by_id(engine, data, a_dataset_version):
    """solve → NEEDS_FIND_AUX → find_aux_by_id(result.find_aux_by_id_inputs) → solve"""
    req = requirement(
        name="land",
        tree=leaf(Query(variable="nbp", experiment="1pctCO2"), "nbp").with_aux(
            Aux(variable="sftlf", required=True)
        ),
        group_by=("model",),
    )
    catalogue = DatabaseCatalogue(engine)

    first = solve(req, catalogue)
    with Session(engine) as session:
        find_aux_by_id(
            session,
            first.find_aux_by_id_inputs,
            searcher=FakeSearcher(a_dataset_version, [sftlf("piControl")]),
        )
        session.commit()
    second = solve(req, catalogue)

    (group,) = first.couldnt_answer.values()
    assert group.status is ExplanationStatusNotOk.NEEDS_FIND_AUX
    assert first.find_aux_by_id_inputs == (FindAuxInput(data[0], "sftlf"),)
    (solution,) = second.satisfied.values()
    assert solution.one("nbp.sftlf").experiment == "piControl"


# ------------------------------------------------------------------------ AuxFix


def a_fix(session, a_dataset_version, *, aux_ref=None, version="20261008", **data):
    """Store piControl's sftlf and get a fix naming it for every UKESM1-3-LL nbp"""
    aux_id = a_dataset_version(session, **sftlf("piControl"))
    aux = session.get(DatasetVersion, aux_id)
    return AuxFix(
        data=DatasetRef(model="UKESM1-3-LL", variable="nbp", **data),
        variable="sftlf",
        aux=aux_ref or DatasetRef(id=aux.dataset_id),
        aux_version=version,
        why="the modelling centre's land mask for every run",
    ), aux_id


def test_aux_fix_applied_before_linker(engine, data, a_dataset_version):
    def no_search(session, query):
        msg = "a fixed input is never searched for"
        raise AssertionError(msg)

    with Session(engine) as session:
        fix, aux_id = a_fix(session, a_dataset_version)
        report = run(session, data, no_search, linker=SameRun(), fixes=[fix])
        links = [link_of(session, each) for each in data]

    assert set(report.found) == {FindAuxInput(each, "sftlf") for each in data}
    assert {link.aux_dataset_version_id for link in links} == {aux_id}


def test_aux_fix_recorded_with_why(engine, data, a_dataset_version):
    with Session(engine) as session:
        fix, _ = a_fix(session, a_dataset_version)
        run(session, data[:1], None, fixes=[fix])
        link = link_of(session, data[0])

    assert link.source == AuxLinkSource.FIX
    assert link.basis == "fix: the modelling centre's land mask for every run"


def test_aux_fix_overrides_a_linker_link(engine, data, a_dataset_version):
    searcher = FakeSearcher(a_dataset_version, [sftlf("1pctCO2")])
    with Session(engine) as session:
        run(session, data[:1], searcher, linker=SameRun())
        assert link_of(session, data[0]).source == AuxLinkSource.LINKER

        fix, aux_id = a_fix(session, a_dataset_version)
        run(session, data[:1], searcher, fixes=[fix])
        link = link_of(session, data[0])

    assert (link.source, link.aux_dataset_version_id) == (AuxLinkSource.FIX, aux_id)


def test_aux_fix_aux_ref_must_match_one(engine, data, a_dataset_version):
    with Session(engine) as session:
        a_dataset_version(session, **sftlf("historical"))
        fix, _ = a_fix(session, a_dataset_version, aux_ref=DatasetRef(variable="sftlf"))

        with pytest.raises(DatasetRefNotFoundError, match="2 datasets"):
            run(session, data[:1], None, fixes=[fix])


def test_aux_fix_version_not_held_raises(engine, data, a_dataset_version):
    with Session(engine) as session:
        fix, _ = a_fix(session, a_dataset_version, version="v19990101")

        with pytest.raises(AuxFixError, match="19990101, which we do not hold"):
            run(session, data[:1], None, fixes=[fix])


def test_aux_fix_has_to_say_why():
    with pytest.raises(ValueError, match="has to say why"):
        AuxFix(
            data=DatasetRef(id=1),
            variable="sftlf",
            aux=DatasetRef(id=2),
            aux_version="1",
            why="",
        )
