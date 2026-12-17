"""
Finding aux datasets: which cell areas and land fractions go with which data

A link walk, like [find_parents_by_id][esmporium.db.find_parents_by_id] and unlike
enrichment: it searches ESGF for *other* datasets and records a choice between them.

```text
  find_aux_by_id(session, inputs, linker=SameModelGrid())
     inputs: data version + aux variable, e.g. SolveResult.find_aux_by_id_inputs
       │
       ▼  grouped by (project, model, grid label, aux variable)
     one narrow search per group: those four facets and nothing else, so a
     monthly CMIP7 areacello is found as well as fx
       │
       ▼  saved as ordinary datasets
     the linker, per data version: every aux version found → one, none, or a tie
       │
       ▼
     one DatasetVersionAuxLink per data version and aux variable
```

A database holds one linking policy at a time: a data version already linked is
skipped, unless `relink=True`. `AMBIGUOUS` and `NONE_FOUND` links are replaced by any
later run, since they are what a user re-links to fix.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from sqlmodel import Session, col, select

from esmporium.db.database_catalogue import find_datasets, to_catalogue_entry
from esmporium.db.results_to_database import (
    build_result_processor,
    check_engine_is_configured,
)
from esmporium.db.schema import (
    AuxLinkSource,
    AuxLinkStatus,
    Dataset,
    DatasetVersion,
    DatasetVersionAuxLink,
)
from esmporium.query import Query
from esmporium.requirements import (
    DEFAULT_AUX_LINKER,
    AuxLinkDecision,
    CatalogueEntry,
    FindAuxInput,
)
from esmporium.requirements.aux_linking import stored_form
from esmporium.search import search_single_project
from esmporium.search.search_api_facade.selectors import DEFAULT_SEARCH_API_SELECTOR

if TYPE_CHECKING:
    import httpx

    from esmporium.requirements import AuxLinker
    from esmporium.search.health import SearchAPICallObserver
    from esmporium.search.search_api_facade.selectors import SearchAPIFacadeSelector

logger = logging.getLogger(__name__)

AuxSearcher = Callable[[Session, Query], None]
"""
Searches ESGF for one group's aux datasets and saves what it finds

The default searches for real; a test injects one which saves fixtures instead.
"""


@dataclass(frozen=True)
class AuxSearchGroup:
    """
    The data versions which share one narrow aux search
    """

    project: str
    model: str
    grid_label: str | None
    aux_variable: str

    def query(self) -> Query:
        """
        Get the search: these four facets, and no frequency or experiment

        Returns
        -------
        :
            The query
        """
        facets: dict[str, Any] = {
            "project": self.project,
            "model": self.model,
            "variable": self.aux_variable,
        }
        if self.grid_label is not None:
            facets["grid_label"] = self.grid_label

        return Query(**facets)


@dataclass(frozen=True)
class AuxLinkReport:
    """
    What a run of [find_aux_by_id][(m).find_aux_by_id] did
    """

    found: tuple[FindAuxInput, ...] = ()
    """Inputs now linked to one aux version"""

    none_found: tuple[FindAuxInput, ...] = ()
    """Inputs the linker found nothing for"""

    ambiguous: tuple[FindAuxInput, ...] = ()
    """Inputs the linker could not choose for"""

    skipped: tuple[FindAuxInput, ...] = ()
    """Inputs already linked, left alone (pass `relink=True` to replace them)"""

    searches: tuple[AuxSearchGroup, ...] = field(default_factory=tuple)
    """The narrow searches run, one per group"""


def find_aux_by_id(  # noqa: PLR0913 - one argument per thing a walk has to be told
    session: Session,
    inputs: Iterable[FindAuxInput],
    *,
    linker: AuxLinker = DEFAULT_AUX_LINKER,
    relink: bool = False,
    selector: SearchAPIFacadeSelector = DEFAULT_SEARCH_API_SELECTOR,
    client: httpx.Client | None = None,
    api_call_observer: SearchAPICallObserver | None = None,
    searcher: AuxSearcher | None = None,
) -> AuxLinkReport:
    """
    Find and link the aux dataset of some data versions, given by id

    Parameters
    ----------
    session
        The session to write with. Does not commit.

    inputs
        Data version and aux variable, e.g.
        [SolveResult.find_aux_by_id_inputs][esmporium.requirements.SolveResult.find_aux_by_id_inputs]

    linker
        Which aux version goes with which data version. See
        [esmporium.requirements.aux_linking][].

    relink
        Whether to replace links already `FOUND`. `NONE_FOUND` and `AMBIGUOUS` ones
        are always replaced.

    selector
        Which search API to ask

    client
        The client to search with

    api_call_observer
        Told about each search call

    searcher
        Searches and saves, in place of a real search

    Returns
    -------
    :
        What was linked, and what was not

    Raises
    ------
    UnknownDatasetVersionError
        An input names a version the database does not hold
    """
    check_engine_is_configured(session)
    wanted = list(dict.fromkeys(inputs))
    existing = {
        (link.dataset_version_id, link.aux_variable): link
        for link in session.exec(
            select(DatasetVersionAuxLink).where(
                col(DatasetVersionAuxLink.dataset_version_id).in_(
                    [each.dataset_version_id for each in wanted]
                )
            )
        )
    }

    skipped: list[FindAuxInput] = []
    to_do: list[FindAuxInput] = []
    for each in wanted:
        held = existing.get((each.dataset_version_id, each.aux_variable))
        if held is not None and held.status == AuxLinkStatus.FOUND and not relink:
            skipped.append(each)
        else:
            to_do.append(each)

    data = _data_entries(session, [each.dataset_version_id for each in to_do])

    groups: dict[AuxSearchGroup, list[FindAuxInput]] = {}
    for each in to_do:
        entry = data[each.dataset_version_id]
        group = AuxSearchGroup(
            entry.project, entry.model, entry.grid_label, each.aux_variable
        )
        groups.setdefault(group, []).append(each)

    search = searcher or _real_searcher(selector, client, api_call_observer)
    outcomes: dict[FindAuxInput, AuxLinkStatus] = {}
    for group, members in groups.items():
        logger.info(
            "searching for %s of %s %s %s, for %d data version(s)",
            group.aux_variable,
            group.project,
            group.model,
            group.grid_label,
            len(members),
            extra={
                "aux_variable": group.aux_variable,
                "project": group.project,
                "model": group.model,
                "grid_label": group.grid_label,
            },
        )
        search(session, group.query())
        session.flush()
        candidates = _candidates(session, group)
        for each in members:
            decision = linker.link(data[each.dataset_version_id], candidates)
            outcomes[each] = _record(
                session,
                each,
                decision,
                linker=stored_form(linker),
                source=AuxLinkSource.LINKER,
                held=existing.get((each.dataset_version_id, each.aux_variable)),
            )

    def having(status: AuxLinkStatus) -> tuple[FindAuxInput, ...]:
        return tuple(each for each, got in outcomes.items() if got == status)

    return AuxLinkReport(
        found=having(AuxLinkStatus.FOUND),
        none_found=having(AuxLinkStatus.NONE_FOUND),
        ambiguous=having(AuxLinkStatus.AMBIGUOUS),
        skipped=tuple(skipped),
        searches=tuple(groups),
    )


def _real_searcher(
    selector: SearchAPIFacadeSelector,
    client: httpx.Client | None,
    api_call_observer: SearchAPICallObserver | None,
) -> AuxSearcher:
    """Get the searcher which really asks ESGF, saving what comes back"""

    def search(session: Session, query: Query) -> None:
        search_single_project(
            query,
            selector,
            client=client,
            api_call_observer=api_call_observer,
            processor=build_result_processor(session),
            warn_on_pagination=False,
        )

    return search


def _data_entries(
    session: Session, dataset_version_ids: Iterable[int]
) -> dict[int, CatalogueEntry]:
    """Read the data versions as entries, from their columns alone"""
    from esmporium.db.database_catalogue import (  # noqa: PLC0415 - one use
        UnknownDatasetVersionError,
    )

    ids = list(dict.fromkeys(dataset_version_ids))
    rows = session.exec(
        select(Dataset, DatasetVersion)
        .join(DatasetVersion, col(DatasetVersion.dataset_id) == col(Dataset.id))
        .where(col(DatasetVersion.id).in_(ids))
    )
    entries = {
        version.id: to_catalogue_entry(dataset, version, facets_loaded=frozenset())
        for dataset, version in rows
        if version.id is not None
    }
    missing = [each for each in ids if each not in entries]
    if missing:
        raise UnknownDatasetVersionError(missing)

    return entries


def _candidates(session: Session, group: AuxSearchGroup) -> list[CatalogueEntry]:
    """
    Get every aux version held for a group which is not retracted

    Every version, not one per dataset: which version of the aux is the linker's (and
    its ranking's) choice.
    """
    found = find_datasets(
        session, group.query(), version_rank=(), needs_facets=frozenset()
    )
    candidates = [*found]
    for each in found.ambiguous:
        candidates.extend(each.versions)

    return sorted(candidates, key=lambda entry: entry.id)


def _record(  # noqa: PLR0913 - one argument per column the link needs
    session: Session,
    wanted: FindAuxInput,
    decision: AuxLinkDecision,
    *,
    linker: str,
    source: AuxLinkSource,
    held: DatasetVersionAuxLink | None,
) -> AuxLinkStatus:
    """Write one link, replacing any held for the same version and variable"""
    if decision.chosen is not None:
        status = AuxLinkStatus.FOUND
    elif decision.tied:
        status = AuxLinkStatus.AMBIGUOUS
    else:
        status = AuxLinkStatus.NONE_FOUND

    link = held or DatasetVersionAuxLink(
        dataset_version_id=wanted.dataset_version_id,
        aux_variable=wanted.aux_variable,
        status=status,
        linker=linker,
        basis=decision.basis,
        candidates=decision.accepted,
        source=source,
    )
    link.status = status
    link.aux_dataset_version_id = (
        None if decision.chosen is None else decision.chosen.id
    )
    link.linker = linker
    link.basis = decision.basis
    link.candidates = decision.accepted
    link.tied_dataset_version_ids = json.dumps([each.id for each in decision.tied])
    link.source = source
    session.add(link)
    session.flush()

    return status
