"""
Pieces shared by the requirements tests
"""

from __future__ import annotations

import pytest

from esmporium.datasets import DATASET_FACET_COLUMNS
from esmporium.requirements import (
    AuxStatus,
    CatalogueEntry,
    RecordedAuxLink,
    Sibling,
    asked_facets,
)
from esmporium.requirements.tree import effective_query, walk_leaves

from .catalogues import (
    branched_at,
    catalogue_with_time_info,
    recorded_range,
    starts_at_its_branch,
)


@pytest.fixture
def make_entry(get_dataset_kwargs):
    """
    Get a factory for a [CatalogueEntry][esmporium.requirements.CatalogueEntry]

    Builds on `get_dataset_kwargs` (see the root `conftest.py`), so the facet values
    come from the column names and types rather than being written out here.
    Adding a facet to the model therefore does not mean editing these tests.

    The factory takes the entry's `id` and, optionally, `version`, `is_latest`,
    `retracted`, `project_facets`, `other_terms`, `facets_loaded` and any facet to
    override. The version fields default to a current, live release, which is what
    most tests mean by "a dataset". `id` also seeds
    `id_project_specific`, so distinct IDs give distinct datasets unless a test
    deliberately says otherwise.

    `facets_loaded` stands for an entry a lookup built for only some facets, and is
    given exactly as the field holds it: `None`, the default, is an entry which loaded
    everything.
    """

    def factory(  # noqa: PLR0913 - one argument per field a test may set
        entry_id,
        *,
        version="20200101",
        is_latest=True,
        retracted=False,
        project_facets=None,
        other_terms=None,
        facets_loaded=None,
        label=None,
        **facets,
    ):
        return CatalogueEntry(
            id=entry_id,
            version=version,
            is_latest=is_latest,
            retracted=retracted,
            project_facets={} if project_facets is None else project_facets,
            other_terms={} if other_terms is None else other_terms,
            facets_loaded=(None if facets_loaded is None else frozenset(facets_loaded)),
            **get_dataset_kwargs(
                f"entry-{entry_id}" if label is None else label, **facets
            ),
        )

    return factory


@pytest.fixture
def satisfying_catalogue(make_entry):
    """
    Get a factory for a catalogue in which every leaf of a requirement is satisfied

    One entry per leaf, built from the first value of every facet the leaf's
    effective query sets. Facets which are columns are set on the entry itself; the
    rest go into the mapping which answers for them, and *which* mapping is decided by
    the home the leaf's query kept the facet in -- a facet we model (CMIP5's
    `product`) into `project_facets`, anything from `other_terms` into `other_terms`.
    Putting one in the wrong mapping would make these tests disagree with
    [esmporium.db.DatabaseCatalogue][], which is the thing they stand in for.

    Facets no leaf names keep the values `get_dataset_kwargs` builds, so every
    entry agrees on `model` and `variant_label` and there is exactly one group.

    A leaf with a lineage gets one further entry, which is its own entry with the
    lineage's `until` facets written over the top, recorded as its parent. So the chain
    is always **one hop** here, deliberately: `role_paths` cannot predict the
    `chain.<i>` roles a longer chain would fill (how many there are depends on the
    data), so a longer chain would put role paths in a solved group which the
    requirement never named, and `test_use_cases.py` compares the two. Longer chains
    are tested where they belong, in `test_solve.py`.

    That parent is recorded as a root, so a requirement which traced its lineage one
    hop further would be `unsatisfied` here rather than running off the end.

    A leaf with a [Sibling][esmporium.requirements.Sibling] gets its sibling the same
    way, with the sibling's `query` written over the top, and recorded as nobody's
    parent. It spans the same period as the leaf's own entry, so a `SameTimeRange`
    between them passes.

    A leaf with aux gets one aux entry per aux variable, for itself and for each member
    of its lineage, linked as found.

    Every entry also has a recorded time range, and every child a branch point,
    chosen so that a parent covers its child with plenty to spare,
    so [Covers][esmporium.requirements.Covers] is met without being degraded.
    Every range is contiguous, because a gap is a thing `Covers` refuses and this
    fixture is the one which is meant to satisfy everything.

    The known limit, and the part which grows as the tree does: a requirement
    which groups on a facet no leaf's query names has nothing here to answer for it,
    so solving it raises
    [UngroupableFacetError][esmporium.requirements.UngroupableFacetError].
    """

    def factory(requirement):
        entries = {}

        def entry_for(modelled, literal):
            """Get, or build, the one entry which answers these facet values"""
            columns = {
                facet: value
                for facet, value in modelled.items()
                if facet in DATASET_FACET_COLUMNS
            }
            project_facets = {
                facet: value
                for facet, value in modelled.items()
                if facet not in DATASET_FACET_COLUMNS
            }

            # Keyed by what was asked for, so two leaves which ask the same thing
            # share one entry rather than colliding on `id`.
            key = tuple(sorted({**modelled, **literal}.items()))
            if key not in entries:
                entries[key] = make_entry(
                    len(entries) + 1,
                    project_facets=project_facets,
                    other_terms=literal,
                    **columns,
                )

            return entries[key]

        parents = {}
        aux_links = {}

        def link_aux(each_leaf, data, modelled, literal):
            """Give a data entry one linked aux entry per aux its leaf needs"""
            for aux in each_leaf.aux:
                found = entry_for(
                    {**modelled, "variable": aux.variable, "reporting_interval": "fx"},
                    literal,
                )
                aux_links[(data.id, aux.variable)] = RecordedAuxLink(
                    AuxStatus.FOUND, aux_id=found.id, basis="linked by the fixture"
                )

        for _, each_leaf in walk_leaves(requirement.tree):
            asked = asked_facets(effective_query(each_leaf, requirement.where))
            modelled = {facet: values[0] for facet, values in asked.modelled.items()}
            literal = {facet: values[0] for facet, values in asked.literal.items()}
            entry = entry_for(modelled, literal)
            link_aux(each_leaf, entry, modelled, literal)

            if each_leaf.lineage is None:
                continue

            if isinstance(each_leaf.lineage, Sibling):
                differs = asked_facets(each_leaf.lineage.query)
                sibling_modelled = {
                    **modelled,
                    **{facet: values[0] for facet, values in differs.modelled.items()},
                }
                sibling_literal = {
                    **literal,
                    **{facet: values[0] for facet, values in differs.literal.items()},
                }
                sibling = entry_for(sibling_modelled, sibling_literal)
                link_aux(each_leaf, sibling, sibling_modelled, sibling_literal)
                continue

            until = asked_facets(each_leaf.lineage.until)
            parent_modelled = {
                **modelled,
                **{facet: values[0] for facet, values in until.modelled.items()},
            }
            parent_literal = {
                **literal,
                **{facet: values[0] for facet, values in until.literal.items()},
            }
            parent = entry_for(parent_modelled, parent_literal)
            link_aux(each_leaf, parent, parent_modelled, parent_literal)
            parents[entry.id] = parent.id
            parents.setdefault(parent.id, None)

        # Measured in months, because the analyses ask for `reporting_interval="mon"`
        # and that is the axis their data would really be recorded on. So a child
        # spans 150 years (1800 months), branching 100 years (1200 months) into its
        # parent: the parent has to cover [1200, 3000) and covers [0, 12000). That
        # leaves 100 years of slack before the branch point and 750 after the child's
        # end, which is what keeps `CONTROL_COVERS`'s 20-year ideal padding met --
        # the whole promise of this fixture.
        return catalogue_with_time_info(
            entries=tuple(entries.values()),
            parents=parents,
            time_ranges={
                entry.id: recorded_range(0, 12000)
                if parents.get(entry.id, 0) is None
                else recorded_range(0, 1800)
                for entry in entries.values()
            },
            branch_points={
                child: branched_at(1200)
                for child, parent in parents.items()
                if parent is not None
            },
            own_branches={
                entry.id: starts_at_its_branch()
                for entry in entries.values()
                if parents.get(entry.id, 0) is not None
            },
            aux_links=aux_links,
        )

    return factory
