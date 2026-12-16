"""
Getting a dataset's parent facts out of its files' headers
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlmodel import Session, col, select

from esmporium.datasets import InformationSource
from esmporium.db.file_access_to_database import (
    DEFAULT_BATCH_SIZE,
    DEFAULT_LIMIT,
    build_result_processor_with_file_access,
)
from esmporium.db.file_headers_to_database import (
    DEFAULT_MAX_FILE_CANDIDATES,
    FileCandidate,
    HeaderRead,
    ReadLocation,
    file_candidates,
    read_first_headers,
    record_file_header,
)
from esmporium.db.parents_to_database import ParentSimulation
from esmporium.db.results_to_database import flushed_id, save_parent_info
from esmporium.db.schema import (
    Dataset,
    DatasetVersion,
    DatasetVersionParentInfo,
    ParentResolution,
)
from esmporium.downloads import DEFAULT_DATA_NODE_SELECTOR
from esmporium.enrich.global_attributes import (
    GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT,
)
from esmporium.headers import DEFAULT_PER_DATA_NODE
from esmporium.search import (
    ParentInfo,
    build_parent_dataset_request,
    search_single_project,
)
from esmporium.search.search_api_facade.selectors import DEFAULT_SEARCH_API_SELECTOR

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from concurrent.futures import Executor

    import httpx

    from esmporium.db.parents_to_database import (
        ParentFactsProvider,
        ParentSearcher,
        ParentSearchPlanItem,
    )
    from esmporium.downloads import DataNodeSelector
    from esmporium.enrich.global_attributes import GlobalAttributesParser
    from esmporium.fixes import ParentFixes
    from esmporium.headers import HeaderReadCallObserver, ReadBudget
    from esmporium.search import SearchAPICallObserver
    from esmporium.search.search_api_facade.selectors import SearchAPIFacadeSelector

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class HeaderReadPlanItem:
    """
    One simulation's parent to read, and every dataset version its answer serves

    The unit the saving lives in. A simulation is published as many datasets -- one
    per variable, reporting interval and grid -- and every one of them has the same
    parent, because a parent belongs to the run and not to the variable. So one read
    serves all of them, and a plan is a list of *simulations* rather than of datasets.
    """

    simulation: ParentSimulation
    """Which simulation this reads the parent of"""

    dataset_version_ids: tuple[int, ...]
    """
    Every version this item's answer will be written against

    **The assumption this rests on, stated plainly**: that every dataset of one
    simulation has the same parent, across variables *and* across versions. The first
    half is certain -- a parent is a property of the run. The second is a judgement: a
    republication could in principle correct what a dataset says about its own parent,
    and this would not notice. It is taken because the alternative is a header read per
    version of per dataset, which is the cost that made this unusable before.

    If that assumption is ever found to break, this is the field to narrow.
    """

    candidates: tuple[FileCandidate, ...]
    """
    The files worth trying, best first

    More than one, because a simulation's best candidate can be unreadable for reasons
    that have nothing to do with the simulation -- see
    [DEFAULT_MAX_FILE_CANDIDATES][(m).DEFAULT_MAX_FILE_CANDIDATES]. Bounded for the
    same reason it is not one: an unbounded list is the death spiral.

    Ordered smallest first. Any file of a simulation has the same global attributes, so
    the smallest is as good an answer as any -- and it is the one that costs least if a
    data node ignores our range request and starts sending the whole thing.
    """

    @property
    def file_id(self) -> int:
        """
        The file that will be tried first

        Returns
        -------
        :
            Its id
        """
        return self.candidates[0].file_id

    @property
    def filename(self) -> str:
        """
        The name of the file that will be tried first

        Returns
        -------
        :
            Its name
        """
        return self.candidates[0].filename


@dataclass(frozen=True)
class HeaderReadPlan:
    """
    What reading some versions' parent facts will take
    """

    to_read: tuple[HeaderReadPlanItem, ...]
    """The headers that have to be fetched, one per simulation"""

    reusable: Mapping[int, int]
    """
    Versions whose facts can be copied from another version of the same simulation

    Keyed by the version needing facts, valued by the `DatasetVersionParentInfo` row id
    to copy from. **The fast path, and it costs nothing at all**: if the parent of a
    simulation's `tas` is already stored, its `tos` has the same parent, so there is no
    reason to read a second header. This is what makes attaching ancestry to a whole
    archive affordable.
    """

    unreadable: tuple[ParentSimulation, ...]
    """
    Simulations whose parent cannot be read, because nothing fetchable was published

    Either no file is recorded for any of their datasets, or the only routes published
    are ones that are not bytes over HTTPS -- an OPeNDAP landing page, a Globus web
    app. Reported rather than raised, so that one unreachable simulation does not stop
    the rest, and named so a caller can say *which*.
    """


def _versions_needing_facts(
    session: Session, dataset_version_ids: Collection[int]
) -> dict[int, Dataset]:
    """
    Find which of these versions has no parent assertion yet, and its dataset

    Parameters
    ----------
    session
        The session to read with

    dataset_version_ids
        The versions to consider

    Returns
    -------
    :
        The dataset of each version with no assertion, keyed by version id

        A version which already has one is left out: re-reading a header costs a
        request for an answer we hold, which is what
        [ParentFactsProvider][esmporium.db.ParentFactsProvider] asks of an
        implementation.
    """
    wanted = tuple(dataset_version_ids)
    if not wanted:
        return {}

    already = set(
        session.exec(
            select(DatasetVersionParentInfo.dataset_version_id).where(
                col(DatasetVersionParentInfo.dataset_version_id).in_(wanted)
            )
        ).all()
    )

    rows = session.exec(
        select(DatasetVersion.id, Dataset)
        .join(Dataset, col(DatasetVersion.dataset_id) == col(Dataset.id))
        .where(col(DatasetVersion.id).in_(wanted))
    ).all()

    return {
        version_id: dataset
        for version_id, dataset in rows
        if version_id is not None and version_id not in already
    }


def _stored_assertion_for(
    session: Session, simulation: ParentSimulation
) -> DatasetVersionParentInfo | None:
    """
    Find a header-derived assertion already stored for any version of a simulation

    The cross-dataset fast path. Looks across every dataset of the simulation, not just
    the ones asked about, because the point is that a parent found while chasing one
    variable is the parent of all of them.

    Parameters
    ----------
    session
        The session to read with

    simulation
        The simulation to look for

    Returns
    -------
    :
        An assertion to copy, or `None` if none is stored

        Only a
        [GLOBAL_ATTRIBUTES][esmporium.datasets.InformationSource.GLOBAL_ATTRIBUTES]
        one. A `SEARCH_RECORD` row is not copied, because a project whose index
        publishes parents does not need this path at all; a `FIX` is not copied, because
        a fix is aimed at the version it names and spreading it silently is not a fix's
        job.
    """
    return session.exec(
        select(DatasetVersionParentInfo)
        .join(
            DatasetVersion,
            col(DatasetVersionParentInfo.dataset_version_id) == col(DatasetVersion.id),
        )
        .join(Dataset, col(DatasetVersion.dataset_id) == col(Dataset.id))
        .where(
            col(DatasetVersionParentInfo.source)
            == InformationSource.GLOBAL_ATTRIBUTES.value
        )
        .where(col(Dataset.project) == simulation.project)
        .where(col(Dataset.model) == simulation.model)
        .where(col(Dataset.experiment) == simulation.experiment)
        .where(col(Dataset.variant_label) == simulation.variant_label)
        .order_by(col(DatasetVersionParentInfo.id))
    ).first()


def plan_header_reads(
    session: Session,
    dataset_version_ids: Collection[int],
    *,
    most_candidates: int = DEFAULT_MAX_FILE_CANDIDATES,
) -> HeaderReadPlan:
    """
    Work out what reading these versions' parent facts will take, without doing it

    Parameters
    ----------
    session
        The session to read with

    dataset_version_ids
        The versions to see to

    most_candidates
        The most files to be willing to try per simulation. See
        [DEFAULT_MAX_FILE_CANDIDATES][(m).DEFAULT_MAX_FILE_CANDIDATES].

    Returns
    -------
    :
        The plan. See [HeaderReadPlan][(m).HeaderReadPlan].
    """
    needing = _versions_needing_facts(session, dataset_version_ids)

    by_simulation: dict[ParentSimulation, list[int]] = {}
    for version_id, dataset in needing.items():
        simulation = ParentSimulation(
            project=dataset.project,
            model=dataset.model,
            experiment=dataset.experiment,
            variant_label=dataset.variant_label,
        )
        by_simulation.setdefault(simulation, []).append(version_id)

    to_read: list[HeaderReadPlanItem] = []
    reusable: dict[int, int] = {}
    unreadable: list[ParentSimulation] = []

    for simulation in sorted(by_simulation):
        version_ids = tuple(sorted(by_simulation[simulation]))

        stored = _stored_assertion_for(session, simulation)
        if stored is not None:
            # Already read, for another variable or another version of this run.
            for version_id in version_ids:
                reusable[version_id] = flushed_id(stored)
            continue

        candidates = file_candidates(session, version_ids, most=most_candidates)
        if not candidates:
            unreadable.append(simulation)
            continue

        to_read.append(
            HeaderReadPlanItem(
                simulation=simulation,
                dataset_version_ids=version_ids,
                candidates=candidates,
            )
        )

    return HeaderReadPlan(
        to_read=tuple(to_read),
        reusable=reusable,
        unreadable=tuple(unreadable),
    )


def record_header_parent_facts(
    session: Session,
    item: HeaderReadPlanItem,
    read: HeaderRead,
    *,
    parsers: Mapping[
        str, GlobalAttributesParser
    ] = GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT,
) -> tuple[DatasetVersionParentInfo, ...]:
    """
    Write what one header said, against every dataset version it answers for

    Everything the header said is recorded, not only the parent: see
    [record_file_header][esmporium.db.record_file_header].

    Parameters
    ----------
    session
        The session to write into. Does not commit; the walk owns the boundary.

    item
        The planned read this header came from

    read
        What the file said, and which file it was

    parsers
        Which parser to use per project. See
        [GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT][esmporium.enrich.GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT].

    Returns
    -------
    :
        The parent rows written or reused, one per version

    Raises
    ------
    UnknownProjectGlobalAttributesParserError
        The simulation's project has no parser registered.
    """
    recorded = record_file_header(
        session,
        read,
        dataset_version_ids=item.dataset_version_ids,
        project=item.simulation.project,
        model=item.simulation.model,
        parsers=parsers,
    )
    route = read.header.route

    logger.debug(
        "read the parent of %s out of file %s",
        item.simulation,
        read.file_id,
        extra={
            "simulation": str(item.simulation),
            "file_id": read.file_id,
            "data_node": None if route is None else route.data_node,
            "local_path": None if read.local_path is None else str(read.local_path),
            "declares_a_parent": any(
                row.resolution != ParentResolution.NO_PARENT_DECLARED
                for row in recorded.parent_info
            ),
            "n_versions_answered": len(item.dataset_version_ids),
        },
    )

    return recorded.parent_info


def copy_parent_facts(
    session: Session, *, from_row_id: int, to_dataset_version_ids: Collection[int]
) -> tuple[DatasetVersionParentInfo, ...]:
    """
    Copy a stored header assertion onto other versions of the same simulation

    The fast path, and the one that costs nothing: a parent found while chasing `tas`
    is the parent of `tos` too, so the second variable needs no request at all.

    Parameters
    ----------
    session
        The session to write into. Does not commit.

    from_row_id
        The [DatasetVersionParentInfo][esmporium.db.schema.DatasetVersionParentInfo] row
        to copy

    to_dataset_version_ids
        The versions to copy it onto

    Returns
    -------
    :
        The rows written or reused
    """
    stored = session.get(DatasetVersionParentInfo, from_row_id)
    if stored is None:  # pragma: no cover - the caller just read this row's id
        msg = f"no DatasetVersionParentInfo row with id {from_row_id}"
        raise ValueError(msg)

    info = ParentInfo(
        parent_project=stored.parent_project,
        parent_activity=stored.parent_activity,
        parent_model=stored.parent_model,
        parent_experiment=stored.parent_experiment,
        parent_variant_label=stored.parent_variant_label,
        parent_time_units=stored.parent_time_units,
        branch_time_in_parent=stored.branch_time_in_parent,
        branch_time_in_child=stored.branch_time_in_child,
    )

    return tuple(
        save_parent_info(
            session,
            version_id,
            info,
            InformationSource.GLOBAL_ATTRIBUTES,
            # The file the bytes originally came from, carried across. The fact is
            # still traceable to the bytes it was read out of, which is the whole
            # reason this column exists.
            file_id=stored.file_id,
        )
        for version_id in to_dataset_version_ids
    )


def _read_and_record(  # noqa: PLR0913 - one argument per injection seam
    session: Session,
    items: Sequence[HeaderReadPlanItem],
    *,
    parsers: Mapping[str, GlobalAttributesParser],
    prefer_local: bool,
    client: httpx.Client | None,
    selector: DataNodeSelector,
    observer: HeaderReadCallObserver | None,
    record_health: bool,
    budget: ReadBudget | None,
    executors: Mapping[ReadLocation, Executor] | None,
    per_data_node: int | None,
) -> tuple[HeaderReadPlanItem, ...]:
    """
    Read each simulation's header and record what it said, trying its files in turn

    See [read_first_headers][esmporium.db.read_first_headers] for how the files are
    tried.

    Returns
    -------
    :
        The simulations no file answered for
    """
    by_simulation = {item.simulation: item for item in items}
    reads = read_first_headers(
        session,
        {item.simulation: item.candidates for item in items},
        prefer_local=prefer_local,
        client=client,
        selector=selector,
        observer=observer,
        record_health=record_health,
        budget=budget,
        executors=executors,
        per_data_node=per_data_node,
    )

    for simulation, read in reads.answered.items():
        record_header_parent_facts(
            session, by_simulation[simulation], read, parsers=parsers
        )

    return tuple(item for item in items if item.simulation not in reads.answered)


def build_header_facts_provider(  # noqa: PLR0913 - one argument per injection seam
    *,
    client: httpx.Client | None = None,
    selector: DataNodeSelector = DEFAULT_DATA_NODE_SELECTOR,
    parsers: Mapping[
        str, GlobalAttributesParser
    ] = GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT,
    parent_fixes: ParentFixes | None = None,
    prefer_local: bool = True,
    observer: HeaderReadCallObserver | None = None,
    record_health: bool = True,
    budget: ReadBudget | None = None,
    executors: Mapping[ReadLocation, Executor] | None = None,
    per_data_node: int | None = DEFAULT_PER_DATA_NODE,
) -> ParentFactsProvider:
    """
    Build the [ParentFactsProvider][esmporium.db.ParentFactsProvider] that reads headers

    Parameters
    ----------
    client
        The client to request with, or `None` to build one per hop

        Worth passing for a walk of several hops, which otherwise builds and discards
        a client each time. Also the credentials seam, though no ESGF node has been
        seen to ask for any.

    selector
        Which route to try next for each file. See
        [build_header_read_health_selector][esmporium.db.build_header_read_health_selector]
        for one that prefers the nodes that have answered quickly before.

    parsers
        Which parser turns each project's attributes into a parent. See
        [GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT][esmporium.enrich.GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT].

    parent_fixes
        Corrections for simulations whose published parent is wrong, or `None` for none

        Pass `parent_fixes_from_mapping(PARENT_FIXES)` from [esmporium.fixes][] to
        apply the ones we have evidence for. Applied **as well as** reading the
        header, never instead of it: both rows are kept, which is the whole point of
        holding one per source, and
        [PARENT_INFO_TRUST_ORDER][esmporium.datasets.PARENT_INFO_TRUST_ORDER] makes
        the reader believe the fix. So what a file said stays visible beside the
        correction to it, and a fix can be reviewed later against metadata that may
        since have been republished.

        A fix is applied to a simulation whether or not its header could be read, since
        a simulation nothing serves a header for is exactly one a fix may be the only
        answer for.

    prefer_local
        Whether to read a downloaded copy of a file, where there is one, before asking
        any data node

    observer
        Told about each HTTP attempt, *in addition to* the health recorder

    record_health
        Whether to record every attempt into
        [HeaderReadCallRecord][esmporium.db.schema.HeaderReadCallRecord]

        On by default: a walk that reads headers is the only thing that generates this
        evidence, so not recording it would leave the node ranking with nothing to go
        on next time.

        Buffered while reading and written through the caller's session once reading
        is done -- see the note above on why there is no engine here to write with
        instead. `False` leaves
        [HeaderReadCallRecord][esmporium.db.schema.HeaderReadCallRecord] untouched,
        which is worth having in a test but loses the only evidence a later run could
        rank data nodes by.

    budget
        How much may be fetched from one file, or `None` for
        [HEADER_READ_BUDGET][esmporium.headers.HEADER_READ_BUDGET]

    executors
        Where to run the reads from each
        [ReadLocation][esmporium.db.ReadLocation], or `None` to read one file at a
        time. See [read_first_headers][esmporium.db.read_first_headers].

    per_data_node
        How many reads may be in flight against one data node

    Returns
    -------
    :
        A provider, suitable for `find_parents_by_id(..., facts_provider=...)`
    """

    def provider(session: Session, dataset_version_ids: Collection[int]) -> None:
        plan = plan_header_reads(session, dataset_version_ids)

        if plan.reusable:
            logger.debug(
                "reusing stored parent facts for %d version(s), no request needed",
                len(plan.reusable),
                extra={"n_versions": len(plan.reusable)},
            )
            by_row: dict[int, list[int]] = {}
            for version_id, row_id in plan.reusable.items():
                by_row.setdefault(row_id, []).append(version_id)
            for row_id, version_ids in by_row.items():
                copy_parent_facts(
                    session, from_row_id=row_id, to_dataset_version_ids=version_ids
                )

        if plan.unreadable:
            logger.warning(
                "cannot read a header for %d simulation(s): no fetchable route is "
                "published for any of their files",
                len(plan.unreadable),
                extra={
                    "n_simulations": len(plan.unreadable),
                    "simulations": [str(each) for each in plan.unreadable],
                },
            )

        if not plan.to_read:
            return

        logger.info(
            "reading %d header(s) to get the parents of %d dataset version(s)",
            len(plan.to_read),
            sum(len(item.dataset_version_ids) for item in plan.to_read),
            extra={
                "n_headers": len(plan.to_read),
                "n_versions": sum(
                    len(item.dataset_version_ids) for item in plan.to_read
                ),
            },
        )

        unanswered = _read_and_record(
            session,
            plan.to_read,
            parsers=parsers,
            prefer_local=prefer_local,
            client=client,
            selector=selector,
            observer=observer,
            record_health=record_health,
            budget=budget,
            executors=executors,
            per_data_node=per_data_node,
        )

        for item in unanswered:
            # Left unrecorded rather than raised. The walk checks afterwards that
            # every version it asked about got facts, and reports what is missing per
            # project -- so an unreadable simulation surfaces there with every other
            # simulation's facts already stored, instead of taking them down with it.
            logger.warning(
                "no data node served a header for %s, after trying %d file(s)",
                item.simulation,
                len(item.candidates),
                extra={
                    "simulation": str(item.simulation),
                    "n_files_tried": len(item.candidates),
                    "file_names": [each.filename for each in item.candidates],
                },
            )

    def provider_with_fixes(
        session: Session, dataset_version_ids: Collection[int]
    ) -> None:
        # The versions needing anything, worked out *before* the headers are read, so
        # that a fix still lands for a simulation whose header nothing served -- which
        # is precisely the case a fix may be the only answer for.
        needing = _versions_needing_facts(session, dataset_version_ids)

        provider(session, dataset_version_ids)

        if parent_fixes is None:
            return

        applied = 0
        for version_id, dataset in needing.items():
            simulation = ParentSimulation(
                project=dataset.project,
                model=dataset.model,
                experiment=dataset.experiment,
                variant_label=dataset.variant_label,
            )
            fix = parent_fixes(simulation)
            if fix is None:
                continue

            save_parent_info(session, version_id, fix.info, InformationSource.FIX)
            applied += 1

            logger.info(
                "applied a parent fix to %s: %s",
                simulation,
                fix.reason,
                extra={
                    "simulation": str(simulation),
                    "dataset_version_id": version_id,
                    "fix_reason": fix.reason,
                    "fix_evidence": fix.evidence,
                },
            )

        if applied:
            session.flush()

    return provider_with_fixes


def build_parent_searcher_with_file_access(
    *,
    selector: SearchAPIFacadeSelector = DEFAULT_SEARCH_API_SELECTOR,
    client: httpx.Client | None = None,
    api_call_observer: SearchAPICallObserver | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    limit: int = DEFAULT_LIMIT,
) -> ParentSearcher:
    """
    Build the [ParentSearcher][esmporium.db.ParentSearcher] that a header read needs

    Parameters
    ----------
    selector
        Which search API to use, and what to fall back to

    client
        The client to search with, or `None` to build one per request

    api_call_observer
        Told about each search API call, dataset and file requests alike

    batch_size
        How many datasets to ask about per `type=File` request

    limit
        Page size for the file requests

    Returns
    -------
    :
        A searcher which finds one planned parent's datasets *and* their files
    """

    def searcher(session: Session, item: ParentSearchPlanItem) -> None:
        search_single_project(
            item.to_canonical_query(),
            selector,
            client=client,
            api_call_observer=api_call_observer,
            processor=build_result_processor_with_file_access(
                session,
                client=client,
                batch_size=batch_size,
                limit=limit,
                api_call_observer=api_call_observer,
            ),
            build_request=build_parent_dataset_request,
        )

    return searcher
