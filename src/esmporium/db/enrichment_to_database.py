"""
Recording the time information a dataset version's search record does not carry

[enrich_by_id][(m).enrich_by_id] plans which sources each version still needs,
retrieves them (filenames from the database, headers and time bounds from a
downloaded copy or a data node), hands every retrieval to every parser that applies,
and writes what the parsers return. It does not decide what is worth recording: what
can be learnt from a source lives in that source's parser.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, TypeVar

from sqlmodel import Session, col, select

from esmporium.datasets import (
    TIME_RANGE_STATUS_BY_NO_RANGE_REASON,
    TIME_RANGE_TRUST_ORDER,
    Assumption,
    BranchPoint,
    BranchTimeInChild,
    EmptyTimeRangeError,
    InformationSource,
    MismatchedTimeAxisError,
    NoEpochError,
    SourcedTimeRange,
    TimeAxis,
    TimePoint,
    TimeRangeStatus,
    TimeUnits,
    UnknownCalendarError,
    UnknownProjectBranchTimeInChildError,
    UnknownProjectTimeAxisError,
    UnknownTimeUnitsError,
    VersionTimeRange,
    branch_time_in_child_convention,
    convert_time_point,
    convert_time_range,
    has_no_time_axis,
    widen_to_whole_steps,
)
from esmporium.db.database_catalogue import (
    UnknownDatasetVersionError,
    find_datasets,
    report_unsettled,
)
from esmporium.db.file_headers_to_database import (
    FileCandidate,
    FirstHeaderReads,
    HeaderRead,
    ReadLocation,
    RecordedHeader,
    file_candidate,
    file_candidates,
    read_first_headers,
    record_file_header,
    record_stored_file_metadata,
    stored_file_metadata,
)
from esmporium.db.parents_to_database import ParentSimulation, preferred_parent_info
from esmporium.db.results_to_database import (
    flushed_id,
    get_or_create,
    replace_time_range_values,
    save_parent_info,
)
from esmporium.db.schema import (
    Dataset,
    DatasetParentLink,
    DatasetVersion,
    DatasetVersionBranchPoint,
    DatasetVersionParentInfo,
    DatasetVersionTimeAxis,
    DatasetVersionTimeRange,
    File,
    FileMetadataDoc,
    FileTimeRange,
    ParentResolution,
)
from esmporium.downloads import DEFAULT_DATA_NODE_SELECTOR
from esmporium.enrich import (
    GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT,
    ON_A_STEP_EDGE_WITHIN_SECONDS,
    NotComparable,
    StampPrecisionMismatchError,
    TimeRangeDisagreement,
    TimeVariableMismatchError,
    UnknownProjectClimatologyIntervalsError,
    UnknownProjectFilenameTimeParserError,
    UnknownReportingIntervalError,
    UnreadableTimestampError,
    combine_file_ranges,
    compare_branch_time_in_child,
    compare_time_ranges,
    natural_step_for,
    parse_filename,
    parse_variable_values,
)
from esmporium.headers import (
    DEFAULT_PER_DATA_NODE,
    HEADER_READ_BUDGET,
    TIME_BOUNDS_READ_BUDGET,
)
from esmporium.requirements import (
    DEFAULT_VERSION_RANK,
    EnrichmentInput,
    MissingTimeFact,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Hashable, Iterable, Mapping, Sequence
    from concurrent.futures import Executor

    import httpx

    from esmporium.datasets import NoRangeReason
    from esmporium.downloads import DataNodeSelector
    from esmporium.enrich import GlobalAttributesParser, ParsedTimeVariable
    from esmporium.fixes import ParentFixes
    from esmporium.headers import HeaderReadCallObserver, ReadBudget
    from esmporium.query import QueryProtocol
    from esmporium.requirements import Ranker

logger = logging.getLogger(__name__)

_Key = TypeVar("_Key", bound="Hashable")


ENRICHMENT_SOURCES: frozenset[InformationSource] = frozenset(
    {
        InformationSource.FILENAME,
        InformationSource.GLOBAL_ATTRIBUTES,
        InformationSource.VARIABLE_ATTRIBUTES,
        InformationSource.VARIABLE_VALUES,
    }
)
"""
The sources [enrich_by_id][(m).enrich_by_id] can be asked to retrieve

A search record's time is recorded when the search is saved, and a fix is written by
whoever makes it (a branch time, for instance, is a parent fix), so neither is
retrieved here.
"""

DEFAULT_SOURCES: frozenset[InformationSource] = frozenset(
    {
        InformationSource.FILENAME,
        InformationSource.GLOBAL_ATTRIBUTES,
        InformationSource.VARIABLE_ATTRIBUTES,
    }
)
"""
The sources a version given by id alone is enriched from

The cheap ones: filenames are already in the database, and one header read per
simulation gives the global and variable attributes of every version in it. Reading
time bounds costs a few requests per *file*, so it is only ever done when asked for.
"""

SOURCES_BY_MISSING_FACT: Mapping[MissingTimeFact, frozenset[InformationSource]] = {
    MissingTimeFact.TIME_RANGE: frozenset({InformationSource.FILENAME}),
    MissingTimeFact.TIME_BOUNDS: frozenset({InformationSource.VARIABLE_VALUES}),
    MissingTimeFact.CALENDAR: frozenset({InformationSource.VARIABLE_ATTRIBUTES}),
    MissingTimeFact.BRANCH_POINT: DEFAULT_SOURCES,
}
"""
The cheapest sources which record each missing fact

A range comes off the filenames, with no request at all; when the filenames have been
read and gave none a check can use (daily data, say), the time bounds give one, and
reading them records each file's header too. A calendar needs a header.
A branch point needs the published branch times (global attributes), both runs'
time axes (variable attributes) and both runs' ranges (filenames), so it also brings in
the child's linked parent.
"""

DEFAULT_ENRICHMENT_BATCH_SIZE = 50
"""How many versions to enrich between commits"""


class NotAnEnrichmentSourceError(ValueError):
    """
    Raised when enrichment is asked to retrieve a source it does not retrieve
    """

    def __init__(self, sources: Collection[InformationSource]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        sources
            The sources asked for which are not retrieved here
        """
        self.sources = tuple(sources)
        asked = ", ".join(sorted(each.value for each in self.sources))
        allowed = ", ".join(sorted(each.value for each in ENRICHMENT_SOURCES))
        super().__init__(
            f"Enrichment does not retrieve {asked}. It retrieves {allowed}. A search "
            "record's time is recorded when the search is saved, and a fix is not "
            "retrieved but written by whoever makes it."
        )


class BranchPointOutsideParentRangeError(ValueError):
    """
    Raised when a fixed branch time places the branch outside the parent's data
    """

    def __init__(
        self,
        parent_info_id: int,
        in_parent: TimePoint,
        parent_range: SourcedTimeRange,
    ) -> None:
        """
        Initialise the error

        Parameters
        ----------
        parent_info_id
            The fixed parent-info row

        in_parent
            Where the fix places the branch, on the parent's axis

        parent_range
            What the parent's data spans
        """
        self.parent_info_id = parent_info_id
        self.in_parent = in_parent
        self.parent_range = parent_range
        super().__init__(
            f"The fix on parent-info row {parent_info_id} places the branch at "
            f"{in_parent}, outside the parent's data, which runs from "
            f"{parent_range.range.start} to {parent_range.range.end_exclusive} "
            f"according to its {parent_range.source.value}. A fix outranks every "
            "published source, so one that contradicts the data is refused."
        )


@dataclass(frozen=True)
class CannotEnrich:
    """
    One source of one version that could not be recorded, and why
    """

    dataset_version_id: int
    """The version"""

    source: InformationSource
    """The source"""

    reason: str
    """Why, for a person to read"""


@dataclass(frozen=True)
class VersionDisagreement:
    """
    Two sources which say different things about one version's data
    """

    dataset_version_id: int
    """The version"""

    disagreement: TimeRangeDisagreement
    """How they differ. The more trusted one answers."""


@dataclass(frozen=True)
class EnrichmentReport:
    """
    What a run of [enrich_by_id][(m).enrich_by_id] did
    """

    dataset_version_ids: tuple[int, ...]
    """Every version that was enriched, including the parents brought in"""

    rows_written: Mapping[str, int]
    """How many rows were written or replaced, by table"""

    cannot_enrich: tuple[CannotEnrich, ...]
    """What could not be recorded, and why. Tried again on the next run."""

    disagreements: tuple[VersionDisagreement, ...]
    """Where the sources recorded for a version disagree"""


@dataclass
class _Run:
    """What one run has done so far"""

    rows_written: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    cannot_enrich: list[CannotEnrich] = field(default_factory=list)
    disagreements: list[VersionDisagreement] = field(default_factory=list)

    def wrote(self, table: str, n: int = 1) -> None:
        self.rows_written[table] += n

    def cannot(
        self,
        dataset_version_ids: Iterable[int],
        source: InformationSource,
        reason: str,
    ) -> None:
        for version_id in dataset_version_ids:
            self.cannot_enrich.append(CannotEnrich(version_id, source, reason))
            logger.info(
                "cannot record %s for dataset version %s: %s",
                source.value,
                version_id,
                reason,
                extra={"dataset_version_id": version_id, "source": source.value},
            )


@dataclass(frozen=True)
class _Reading:
    """How to read headers, as [enrich_by_id][(m).enrich_by_id] was told"""

    prefer_local: bool
    client: httpx.Client | None
    selector: DataNodeSelector
    observer: HeaderReadCallObserver | None
    record_health: bool
    executors: Mapping[ReadLocation, Executor] | None
    per_data_node: int | None
    header_budget: ReadBudget
    time_bounds_budget: ReadBudget

    def budget(self, *, time_bounds: bool) -> ReadBudget:
        return self.time_bounds_budget if time_bounds else self.header_budget

    def read(
        self,
        session: Session,
        candidates: Mapping[_Key, Sequence[FileCandidate]],
        *,
        time_bounds: bool = False,
    ) -> FirstHeaderReads[_Key]:
        return read_first_headers(
            session,
            candidates,
            prefer_local=self.prefer_local,
            time_bounds=time_bounds,
            client=self.client,
            selector=self.selector,
            observer=self.observer,
            record_health=self.record_health,
            budget=self.budget(time_bounds=time_bounds),
            executors=self.executors,
            per_data_node=self.per_data_node,
        )


@dataclass(frozen=True)
class _Version:
    """One version and the facets of its dataset that enrichment reads"""

    dataset_version_id: int
    project: str
    model: str
    experiment: str
    variant_label: str
    reporting_interval: str

    @property
    def simulation(self) -> ParentSimulation:
        return ParentSimulation(
            project=self.project,
            model=self.model,
            experiment=self.experiment,
            variant_label=self.variant_label,
        )

    @property
    def has_no_time_axis(self) -> bool:
        try:
            return has_no_time_axis(self.project, self.reporting_interval)
        except UnknownProjectTimeAxisError:
            return False


def sources_for(
    dataset_versions: Iterable[EnrichmentInput | int],
    sources: Collection[InformationSource] | None = None,
) -> dict[int, frozenset[InformationSource]]:
    """
    Work out which sources each version is to be enriched from

    Parameters
    ----------
    dataset_versions
        The versions, each as a [DatasetVersion][esmporium.db.schema.DatasetVersion] id
        or as an [EnrichmentInput][esmporium.requirements.EnrichmentInput] (a version id
        and the fact it is missing), which is how
        [SolveResult.enrich_by_id_inputs][esmporium.requirements.SolveResult.enrich_by_id_inputs]
        hands them back

    sources
        The sources to use for every version, or `None` to let each input say

        With `None`, an [EnrichmentInput][esmporium.requirements.EnrichmentInput] gets
        the cheapest sources which record the fact it is missing
        ([SOURCES_BY_MISSING_FACT][(m).SOURCES_BY_MISSING_FACT]), and a bare id gets
        [DEFAULT_SOURCES][(m).DEFAULT_SOURCES].

    Returns
    -------
    :
        The sources, by version id

    Raises
    ------
    NotAnEnrichmentSourceError
        `sources` names a source enrichment does not retrieve
    """
    if sources is not None:
        refused = set(sources) - ENRICHMENT_SOURCES
        if refused:
            raise NotAnEnrichmentSourceError(refused)

    wanted: dict[int, set[InformationSource]] = defaultdict(set)
    for each in dataset_versions:
        if isinstance(each, EnrichmentInput):
            version_id = each.dataset_version_id
            implied = SOURCES_BY_MISSING_FACT[MissingTimeFact(each.missing)]
        else:
            version_id = each
            implied = DEFAULT_SOURCES

        wanted[version_id] |= set(sources) if sources is not None else implied

    return {version_id: frozenset(each) for version_id, each in wanted.items()}


def _wants_branch_point(
    dataset_versions: Iterable[EnrichmentInput | int],
    sources: Collection[InformationSource] | None,
) -> set[int]:
    """Find the versions whose linked parent is to be enriched too."""
    if sources is not None:
        return set()

    return {
        each.dataset_version_id if isinstance(each, EnrichmentInput) else each
        for each in dataset_versions
        if not isinstance(each, EnrichmentInput)
        or MissingTimeFact(each.missing) == MissingTimeFact.BRANCH_POINT
    }


def linked_parent_version(session: Session, dataset_version_id: int) -> int | None:
    """
    Get the parent version a child's believed parent-info row resolved to

    Parameters
    ----------
    session
        The session to read with

    dataset_version_id
        The id of the child's [DatasetVersion][esmporium.db.schema.DatasetVersion]

    Returns
    -------
    :
        The parent version's id, or `None` if the child's parent is not resolved
    """
    link = _link_of(session, dataset_version_id)
    return None if link is None else link[1].parent_dataset_version_id


def _link_of(
    session: Session, dataset_version_id: int
) -> tuple[DatasetVersionParentInfo, DatasetParentLink] | None:
    """Find the believed parent-info row of a version and its link, if resolved."""
    rows = session.exec(
        select(DatasetVersionParentInfo).where(
            col(DatasetVersionParentInfo.dataset_version_id) == dataset_version_id
        )
    ).all()
    preferred = preferred_parent_info(rows)
    if preferred is None or preferred.resolution != ParentResolution.RESOLVED:
        return None

    link = session.exec(
        select(DatasetParentLink).where(
            col(DatasetParentLink.parent_info_id) == flushed_id(preferred)
        )
    ).one_or_none()
    if link is None:
        return None

    return preferred, link


def _versions(session: Session, dataset_version_ids: Collection[int]) -> list[_Version]:
    """Read each version and its dataset's facets, in id order."""
    rows = session.exec(
        select(DatasetVersion, Dataset)
        .join(Dataset, col(DatasetVersion.dataset_id) == col(Dataset.id))
        .where(col(DatasetVersion.id).in_(tuple(dataset_version_ids)))
        .order_by(col(DatasetVersion.id))
    ).all()

    found = [
        _Version(
            dataset_version_id=flushed_id(version),
            project=dataset.project,
            model=dataset.model,
            experiment=dataset.experiment,
            variant_label=dataset.variant_label,
            reporting_interval=dataset.reporting_interval,
        )
        for version, dataset in rows
    ]

    missing = set(dataset_version_ids) - {each.dataset_version_id for each in found}
    if missing:
        raise UnknownDatasetVersionError(missing)

    return found


def plan_enrichment(
    session: Session, wanted: Mapping[int, Collection[InformationSource]]
) -> dict[int, frozenset[InformationSource]]:
    """
    Work out which of the sources wanted for each version are not recorded yet

    Running it again after a run that stopped part way picks up where it stopped.

    Parameters
    ----------
    session
        The session to read with

    wanted
        The sources wanted, by version id

    Returns
    -------
    :
        The sources still to record, by version id. A version with nothing left to
        record is left out.

        A version with no time axis (`fx`) is never planned a header read for its
        time axis, since it has none to record.
    """
    versions = {each.dataset_version_id: each for each in _versions(session, wanted)}
    ids = tuple(wanted)

    def ranges_held(source: InformationSource) -> set[int]:
        return set(
            session.exec(
                select(DatasetVersionTimeRange.dataset_version_id).where(
                    col(DatasetVersionTimeRange.dataset_version_id).in_(ids),
                    col(DatasetVersionTimeRange.source) == source,
                )
            ).all()
        )

    done = {
        InformationSource.FILENAME: ranges_held(InformationSource.FILENAME),
        InformationSource.VARIABLE_VALUES: ranges_held(
            InformationSource.VARIABLE_VALUES
        ),
        InformationSource.GLOBAL_ATTRIBUTES: set(
            session.exec(
                select(DatasetVersionParentInfo.dataset_version_id).where(
                    col(DatasetVersionParentInfo.dataset_version_id).in_(ids),
                    col(DatasetVersionParentInfo.source)
                    == InformationSource.GLOBAL_ATTRIBUTES,
                )
            ).all()
        ),
        InformationSource.VARIABLE_ATTRIBUTES: set(
            session.exec(
                select(DatasetVersionTimeAxis.dataset_version_id).where(
                    col(DatasetVersionTimeAxis.dataset_version_id).in_(ids),
                    col(DatasetVersionTimeAxis.source)
                    == InformationSource.VARIABLE_ATTRIBUTES,
                )
            ).all()
        ),
    }

    plan: dict[int, frozenset[InformationSource]] = {}
    for version_id, sources in wanted.items():
        to_do = {source for source in sources if version_id not in done[source]}
        if versions[version_id].has_no_time_axis:
            to_do.discard(InformationSource.VARIABLE_ATTRIBUTES)
        if to_do:
            plan[version_id] = frozenset(to_do)

    return plan


def enrich_by_query(  # noqa: PLR0913 - one argument per injection seam
    session: Session,
    query: QueryProtocol,
    *,
    allow_retracted: bool = False,
    version_pins: Mapping[int, str] | None = None,
    version_rank: Sequence[Ranker] = DEFAULT_VERSION_RANK,
    sources: Collection[InformationSource] | None = None,
    prefer_local: bool = True,
    client: httpx.Client | None = None,
    selector: DataNodeSelector = DEFAULT_DATA_NODE_SELECTOR,
    observer: HeaderReadCallObserver | None = None,
    record_health: bool = True,
    parsers: Mapping[
        str, GlobalAttributesParser
    ] = GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT,
    executors: Mapping[ReadLocation, Executor] | None = None,
    per_data_node: int | None = DEFAULT_PER_DATA_NODE,
    header_budget: ReadBudget = HEADER_READ_BUDGET,
    time_bounds_budget: ReadBudget = TIME_BOUNDS_READ_BUDGET,
    batch_size: int = DEFAULT_ENRICHMENT_BATCH_SIZE,
) -> EnrichmentReport:
    """
    Record what the files of the versions a query finds say about their time

    [find_datasets][esmporium.db.find_datasets] chooses the versions, and
    [enrich_by_id][(m).enrich_by_id] enriches them.

    Why there is no version argument for the search itself: see
    [to_search_plan][esmporium.search.to_search_plan]. Every version is saved, and
    [find_datasets][esmporium.db.find_datasets] chooses.

    Parameters
    ----------
    session
        The session to write with. See [enrich_by_id][(m).enrich_by_id].

    query
        Which datasets to enrich. The same query object a search takes.

    allow_retracted
        Whether retracted versions count. Passed to
        [find_datasets][esmporium.db.find_datasets], which chooses one version per
        dataset.

    version_pins
        Dataset ID -> the only version of it which counts. Passed to
        [find_datasets][esmporium.db.find_datasets].

    version_rank
        How to choose between the versions of one dataset. A dataset whose
        versions are still tied after every ranker is skipped. Skipped datasets, and
        pins which could not be honoured, are logged as warnings by
        [report_unsettled][esmporium.db.report_unsettled].

    sources
        See [enrich_by_id][(m).enrich_by_id].

    prefer_local
        See [enrich_by_id][(m).enrich_by_id].

    client
        See [enrich_by_id][(m).enrich_by_id].

    selector
        See [enrich_by_id][(m).enrich_by_id].

    observer
        See [enrich_by_id][(m).enrich_by_id].

    record_health
        See [enrich_by_id][(m).enrich_by_id].

    parsers
        See [enrich_by_id][(m).enrich_by_id].

    executors
        See [enrich_by_id][(m).enrich_by_id].

    per_data_node
        See [enrich_by_id][(m).enrich_by_id].

    header_budget
        See [enrich_by_id][(m).enrich_by_id].

    time_bounds_budget
        See [enrich_by_id][(m).enrich_by_id].

    batch_size
        See [enrich_by_id][(m).enrich_by_id].

    Returns
    -------
    :
        What was done, what could not be, and where the sources disagree
    """
    entries = report_unsettled(
        find_datasets(
            session,
            query,
            allow_retracted=allow_retracted,
            version_pins=version_pins,
            version_rank=version_rank,
        ),
        logger,
    )

    return enrich_by_id(
        session,
        [entry.id for entry in entries],
        sources=sources,
        prefer_local=prefer_local,
        client=client,
        selector=selector,
        observer=observer,
        record_health=record_health,
        parsers=parsers,
        executors=executors,
        per_data_node=per_data_node,
        header_budget=header_budget,
        time_bounds_budget=time_bounds_budget,
        batch_size=batch_size,
    )


def enrich_by_id(  # noqa: PLR0913 - one argument per injection seam
    session: Session,
    dataset_versions: Iterable[EnrichmentInput | int],
    *,
    sources: Collection[InformationSource] | None = None,
    prefer_local: bool = True,
    client: httpx.Client | None = None,
    selector: DataNodeSelector = DEFAULT_DATA_NODE_SELECTOR,
    observer: HeaderReadCallObserver | None = None,
    record_health: bool = True,
    parsers: Mapping[
        str, GlobalAttributesParser
    ] = GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT,
    executors: Mapping[ReadLocation, Executor] | None = None,
    per_data_node: int | None = DEFAULT_PER_DATA_NODE,
    header_budget: ReadBudget = HEADER_READ_BUDGET,
    time_bounds_budget: ReadBudget = TIME_BOUNDS_READ_BUDGET,
    batch_size: int = DEFAULT_ENRICHMENT_BATCH_SIZE,
    parent_fixes: ParentFixes | None = None,
) -> EnrichmentReport:
    """
    Record what the files of some dataset versions, given by id, say about their time

    For each version, and each source it still needs (see
    [plan_enrichment][(m).plan_enrichment]):

    - [FILENAME][esmporium.datasets.InformationSource.FILENAME]: every file's stamps,
      as a [FileTimeRange][esmporium.db.schema.FileTimeRange], combined into the
      version's [DatasetVersionTimeRange][esmporium.db.schema.DatasetVersionTimeRange].
      No request.
    - [GLOBAL_ATTRIBUTES][esmporium.datasets.InformationSource.GLOBAL_ATTRIBUTES] and
      [VARIABLE_ATTRIBUTES][esmporium.datasets.InformationSource.VARIABLE_ATTRIBUTES]:
      one header per simulation, recorded against every version of it in the run
      (see [record_file_header][esmporium.db.record_file_header]). A header already
      read is parsed again from its
      [FileMetadataDoc][esmporium.db.schema.FileMetadataDoc] rather than fetched.
    - [VARIABLE_VALUES][esmporium.datasets.InformationSource.VARIABLE_VALUES]: every
      file's first and last time bounds, combined into a dated range and a natural
      range for the version. A few requests per file, so only when asked for.

    Then the version's sources are compared with each other, and the branch point of
    every child whose parent is resolved is derived again, placed on each axis both
    runs' ranges are recorded on
    ([DatasetVersionBranchPoint][esmporium.db.schema.DatasetVersionBranchPoint]).

    Parameters
    ----------
    session
        The session to write with. Committed after every batch, so a long run that
        fails keeps what it learnt.

    dataset_versions
        The versions, each as a [DatasetVersion][esmporium.db.schema.DatasetVersion] id
        or as an [EnrichmentInput][esmporium.requirements.EnrichmentInput] (a version id
        and the fact it is missing), which is how
        [SolveResult.enrich_by_id_inputs][esmporium.requirements.SolveResult.enrich_by_id_inputs]
        hands them back

    sources
        The sources to retrieve for every version, or `None` to let each input say.
        See [sources_for][(m).sources_for].

        With `None`, a version whose branch point is wanted, or which is given by id
        alone, brings in its resolved parent's version too, with the same sources: a
        branch point is placed on both runs' axes.

    prefer_local
        Whether to read a downloaded copy of a file, where there is one, before asking
        any data node

    client
        The client to request with, or `None` to build one per read

    selector
        Which route to try next for each file

    observer
        Told about each HTTP attempt, as well as the health recorder

    record_health
        Whether to record each HTTP attempt into
        [HeaderReadCallRecord][esmporium.db.schema.HeaderReadCallRecord]

    parsers
        Which parser reads each project's global attributes

    executors
        Where to run the reads from each [ReadLocation][esmporium.db.ReadLocation],
        or `None` to read one file at a time in this thread

        Serial by default; parallelism is opt-in. Pass a
        `concurrent.futures.ThreadPoolExecutor` for each location to read from, and
        size it from the recorded cost of earlier reads
        ([HeaderReadCallRecord][esmporium.db.schema.HeaderReadCallRecord] for data
        nodes, [LocalHeaderReadRecord][esmporium.db.schema.LocalHeaderReadRecord]
        for local copies) rather than from these starting points, which are
        judgements and not measurements:

        - `REMOTE`: 8 threads, with `per_data_node` at its default of 2. A read is
          almost all waiting on a data node, and the per-node limit keeps us a polite
          guest however many threads there are, so more threads mostly help when the
          files are spread over many nodes.
        - `LOCAL`: 4 threads on a local disk. On a shared or network filesystem
          (Lustre, GPFS, NFS) start at 4 and measure; such a filesystem can be slower
          per read than a data node, and is where more threads help most. On some
          it may be quicker to pass `prefer_local=False` instead.

        Threads are what fits: the netCDF-4 reader waits for bytes outside `h5py`'s
        lock, so threads wait on the network or the disk together, and the session,
        the per-node limit and the health records stay in this process. The
        executors are the caller's and are not shut down here; one executor may be
        given for both locations.

    per_data_node
        How many reads may be in flight against one data node

    header_budget
        How much may be fetched from one file when reading its header alone

    time_bounds_budget
        How much may be fetched from one file when reading its first and last time
        bounds as well

        A file whose chunk index is deep needs more fetches to reach its last time
        bounds; one which runs out is reported in
        [cannot_enrich][(m).EnrichmentReport.cannot_enrich] as needing a larger
        budget. See
        [TIME_BOUNDS_READ_BUDGET][esmporium.headers.TIME_BOUNDS_READ_BUDGET].

    batch_size
        How many versions to enrich between commits

    parent_fixes
        Corrections for simulations whose published parent is wrong, or `None` for none

        Applied to each version whose global attributes are read, beside what the
        header said, as [find_parents_by_id][esmporium.db.find_parents_by_id]'s
        header reader applies them. So a fix stating `branch_time_in_child` reaches a
        check which reads it without the parent ever being found, such as
        [SpansFromBranchPoint][esmporium.requirements.SpansFromBranchPoint]. Pass
        `parent_fixes_from_mapping(PARENT_FIXES)` from [esmporium.fixes][] to apply
        the ones we have evidence for.

    Returns
    -------
    :
        What was done, what could not be, and where the sources disagree

    Raises
    ------
    NotAnEnrichmentSourceError
        `sources` names a source enrichment does not retrieve

    UnknownDatasetVersionError
        An input names a version the database does not hold

    BranchPointOutsideParentRangeError
        A fixed branch time places the branch outside its parent's recorded data

    MissingCalendarsExtraError
        Placing a date on a month needs `cftime`, which is not installed
    """
    dataset_versions = tuple(dataset_versions)
    wanted = sources_for(dataset_versions, sources)
    for child in sorted(_wants_branch_point(dataset_versions, sources)):
        parent = linked_parent_version(session, child)
        if parent is not None:
            wanted[parent] = wanted.get(parent, frozenset()) | wanted[child]

    run = _Run()
    plan = plan_enrichment(session, wanted)
    versions = _versions(session, wanted)
    reading = _Reading(
        prefer_local=prefer_local,
        client=client,
        selector=selector,
        observer=observer,
        record_health=record_health,
        executors=executors,
        per_data_node=per_data_node,
        header_budget=header_budget,
        time_bounds_budget=time_bounds_budget,
    )

    logger.info(
        "enriching %d dataset version(s), %d of which have sources still to record",
        len(versions),
        len(plan),
        extra={"n_versions": len(versions), "n_planned": len(plan)},
    )

    for start in range(0, len(versions), batch_size):
        batch = versions[start : start + batch_size]
        _enrich_batch(
            session,
            batch,
            {
                each.dataset_version_id: plan.get(each.dataset_version_id, frozenset())
                for each in batch
            },
            run=run,
            parsers=parsers,
            reading=reading,
            parent_fixes=parent_fixes,
        )
        session.commit()

    return EnrichmentReport(
        dataset_version_ids=tuple(each.dataset_version_id for each in versions),
        rows_written=dict(run.rows_written),
        cannot_enrich=tuple(run.cannot_enrich),
        disagreements=tuple(run.disagreements),
    )


def _enrich_batch(  # noqa: PLR0913 - a batch, and how to enrich it
    session: Session,
    batch: Sequence[_Version],
    plan: Mapping[int, frozenset[InformationSource]],
    *,
    run: _Run,
    parsers: Mapping[str, GlobalAttributesParser],
    reading: _Reading,
    parent_fixes: ParentFixes | None = None,
) -> None:
    """Enrich one batch of versions, then derive the branch points they touch."""
    ids = [each.dataset_version_id for each in batch]
    children = _children_touching(session, ids)
    _delete_branch_points(session, children)

    def planned(source: InformationSource) -> list[_Version]:
        return [each for each in batch if source in plan[each.dataset_version_id]]

    for version in planned(InformationSource.FILENAME):
        _record_filenames(session, version, run=run)

    header_versions = [
        each
        for each in batch
        if plan[each.dataset_version_id]
        & {InformationSource.GLOBAL_ATTRIBUTES, InformationSource.VARIABLE_ATTRIBUTES}
    ]
    if header_versions:
        _record_headers(
            session,
            header_versions,
            plan,
            run=run,
            parsers=parsers,
            reading=reading,
        )

    if parent_fixes is not None:
        for version in planned(InformationSource.GLOBAL_ATTRIBUTES):
            fix = parent_fixes(version.simulation)
            if fix is not None:
                save_parent_info(
                    session,
                    version.dataset_version_id,
                    fix.info,
                    InformationSource.FIX,
                )
                run.wrote("datasetversionparentinfo", 1)

    values_versions = planned(InformationSource.VARIABLE_VALUES)
    if values_versions:
        _record_time_values(
            session, values_versions, run=run, parsers=parsers, reading=reading
        )

    for version_id in ids:
        _compare_sources(session, version_id, run=run)

    for child in sorted(children):
        run.wrote(
            "datasetversionbranchpoint", len(derive_branch_points(session, child))
        )


def _children_touching(
    session: Session, dataset_version_ids: Sequence[int]
) -> set[int]:
    """Find the children whose branch point these versions' rows are used by."""
    ids = tuple(dataset_version_ids)
    as_parent = session.exec(
        select(DatasetParentLink.child_dataset_version_id).where(
            col(DatasetParentLink.parent_dataset_version_id).in_(ids)
        )
    ).all()
    as_child = session.exec(
        select(DatasetParentLink.child_dataset_version_id).where(
            col(DatasetParentLink.child_dataset_version_id).in_(ids)
        )
    ).all()
    return set(as_parent) | set(as_child)


def _delete_branch_points(session: Session, children: Collection[int]) -> None:
    """Drop the derived branch points of these children, to be derived again."""
    if not children:
        return

    for row in session.exec(
        select(DatasetVersionBranchPoint).where(
            col(DatasetVersionBranchPoint.child_dataset_version_id).in_(tuple(children))
        )
    ).all():
        session.delete(row)
    session.flush()


def _record_filenames(session: Session, version: _Version, *, run: _Run) -> None:
    """Record every file's filename range, and the version's combined from them."""
    source = InformationSource.FILENAME
    version_id = version.dataset_version_id

    if version.has_no_time_axis:
        _write_version_ranges(
            session,
            version_id,
            source,
            [_without_range(version_id, source, TimeRangeStatus.NO_TIME_AXIS)],
            run=run,
        )
        return

    files = _files_of(session, version_id)
    if not files:
        run.cannot(
            [version_id],
            source,
            "no files are recorded; search with file access to record them",
        )
        return

    naturals: list[SourcedTimeRange] = []
    no_range: NoRangeReason | TimeRangeStatus | None = None
    for file in files:
        try:
            parsed = parse_filename(
                file.filename,
                project=version.project,
                reporting_interval=version.reporting_interval,
            )
        except (
            UnknownProjectFilenameTimeParserError,
            UnknownProjectClimatologyIntervalsError,
        ) as error:
            run.cannot([version_id], source, str(error))
            return
        except (
            UnknownReportingIntervalError,
            UnreadableTimestampError,
            StampPrecisionMismatchError,
        ) as error:
            logger.warning(
                "cannot read the time in filename %s: %s", file.filename, error
            )
            no_range = no_range or TimeRangeStatus.UNREADABLE
            continue

        if parsed is None:
            no_range = no_range or TimeRangeStatus.UNREADABLE
            continue

        file_id = flushed_id(file)
        if parsed.natural is None:
            _write_file_range(
                session,
                FileTimeRange.raw_only(
                    file_id=file_id,
                    source=source,
                    start_raw=parsed.published.start_raw,
                    end_raw=parsed.published.end_raw,
                ),
                run=run,
            )
            no_range = no_range or parsed.no_range_because
            continue

        _write_file_range(
            session,
            FileTimeRange.from_sourced(
                parsed.natural,
                file_id=file_id,
                start_raw=parsed.published.start_raw,
                end_raw=parsed.published.end_raw,
            ),
            run=run,
        )
        naturals.append(parsed.natural)

    if no_range is not None:
        _write_version_ranges(
            session,
            version_id,
            source,
            [_without_range(version_id, source, _status_of(no_range))],
            run=run,
        )
        return

    combined = _combine(naturals)
    if combined is None:
        _write_version_ranges(
            session,
            version_id,
            source,
            [_without_range(version_id, source, TimeRangeStatus.UNREADABLE)],
            run=run,
        )
        return

    _write_version_ranges(
        session,
        version_id,
        source,
        [
            DatasetVersionTimeRange.from_sourced(
                SourcedTimeRange(
                    combined.range,
                    source,
                    Assumption.LAST_STEP_IS_ONE_REPORTING_INTERVAL,
                ),
                dataset_version_id=version_id,
                combined=combined,
            )
        ],
        run=run,
    )


def _record_headers(  # noqa: PLR0913 - versions, and how to read for them
    session: Session,
    versions: Sequence[_Version],
    plan: Mapping[int, frozenset[InformationSource]],
    *,
    run: _Run,
    parsers: Mapping[str, GlobalAttributesParser],
    reading: _Reading,
) -> None:
    """Record one header per simulation, against every version of it here."""
    by_simulation: dict[ParentSimulation, list[_Version]] = defaultdict(list)
    for version in versions:
        by_simulation[version.simulation].append(version)

    to_read: dict[
        ParentSimulation,
        tuple[tuple[FileCandidate, ...], list[int], set[InformationSource], bool],
    ] = {}
    for simulation, members in sorted(by_simulation.items()):
        ids = [each.dataset_version_id for each in members]
        wanted: set[InformationSource] = set().union(*(plan[each] for each in ids))
        record_parent = InformationSource.GLOBAL_ATTRIBUTES in wanted
        if record_parent and simulation.project not in parsers:
            run.cannot(
                ids,
                InformationSource.GLOBAL_ATTRIBUTES,
                f"no parser of project {simulation.project!r}'s global attributes "
                "is registered",
            )
            record_parent = False

        stored = _stored_header_of(session, ids)
        if stored is not None:
            recorded = record_stored_file_metadata(
                session,
                stored,
                dataset_version_ids=ids,
                project=simulation.project,
                model=simulation.model,
                record_parent=record_parent,
                parsers=parsers,
            )
            _count_header(run, recorded, ids, wanted)
            continue

        candidates = file_candidates(session, ids)
        if not candidates:
            for source in wanted:
                run.cannot(
                    ids,
                    source,
                    "no file has a fetchable route or a downloaded copy",
                )
            continue

        to_read[simulation] = (candidates, ids, wanted, record_parent)

    if not to_read:
        return

    reads = reading.read(
        session, {simulation: each[0] for simulation, each in to_read.items()}
    )
    for simulation, (_, ids, wanted, record_parent) in to_read.items():
        read = reads.answered.get(simulation)
        if read is None:
            reason = (
                _over_budget_reason(
                    "reading a header", reading.header_budget, "header_budget"
                )
                if simulation in reads.over_budget
                else "no downloaded copy or data node served a header"
            )
            for source in wanted:
                run.cannot(ids, source, reason)
            continue

        recorded = record_file_header(
            session,
            read,
            dataset_version_ids=ids,
            project=simulation.project,
            model=simulation.model,
            record_parent=record_parent,
            parsers=parsers,
        )
        run.wrote("filemetadatadoc")
        _count_header(run, recorded, ids, wanted)


def _unread_reason(
    n_unread: int, n_files: int, n_over_budget: int, budget: ReadBudget
) -> str:
    """Say how many of a version's files could not be read, and why if it is known."""
    reason = f"{n_unread} of {n_files} files could not be read"
    if n_over_budget:
        reason += f", {n_over_budget} of them because " + _over_budget_reason(
            "reading their time bounds", budget, "time_bounds_budget"
        )

    return reason


def _over_budget_reason(what: str, budget: ReadBudget, argument: str) -> str:
    """Say that a read ran out of budget, and which argument raises it."""
    return (
        f"{what} needed more than the {budget.max_requests} requests and "
        f"{budget.max_bytes} bytes allowed per file; pass a larger `{argument}` "
        "to enrich_by_id"
    )


def _count_header(
    run: _Run,
    recorded: RecordedHeader,
    ids: Sequence[int],
    wanted: Collection[InformationSource],
) -> None:
    """Count what a header wrote, and say which versions it gave no axis."""
    run.wrote("datasetversionparentinfo", len(recorded.parent_info))
    run.wrote("datasetversiontimeaxis", len(recorded.axes))
    if InformationSource.VARIABLE_ATTRIBUTES in wanted and not recorded.axes:
        run.cannot(
            ids,
            InformationSource.VARIABLE_ATTRIBUTES,
            "the file read has no time variable whose attributes give an axis",
        )


def _stored_header_of(
    session: Session, dataset_version_ids: Sequence[int]
) -> FileMetadataDoc | None:
    """Find a header already read from a file of any of these versions."""
    for file in session.exec(
        select(File)
        .where(col(File.dataset_version_id).in_(tuple(dataset_version_ids)))
        .order_by(col(File.id))
    ).all():
        stored = stored_file_metadata(session, flushed_id(file))
        if stored is not None:
            return stored

    return None


def _record_time_values(
    session: Session,
    versions: Sequence[_Version],
    *,
    run: _Run,
    parsers: Mapping[str, GlobalAttributesParser],
    reading: _Reading,
) -> None:
    """Record every file's first and last time bounds, and each version's range."""
    source = InformationSource.VARIABLE_VALUES
    files_by_version: dict[int, list[File]] = {}
    for version in versions:
        version_id = version.dataset_version_id
        if version.has_no_time_axis:
            _write_version_ranges(
                session,
                version_id,
                source,
                [_without_range(version_id, source, TimeRangeStatus.NO_TIME_AXIS)],
                run=run,
            )
            continue

        files = _files_of(session, version_id)
        if not files:
            run.cannot(
                [version_id],
                source,
                "no files are recorded; search with file access to record them",
            )
            continue
        files_by_version[version_id] = files

    if not files_by_version:
        return

    reads = reading.read(
        session,
        {
            flushed_id(file): (file_candidate(session, file),)
            for files in files_by_version.values()
            for file in files
        },
        time_bounds=True,
    )

    for version in versions:
        version_id = version.dataset_version_id
        if version_id not in files_by_version:
            continue
        files = files_by_version[version_id]

        dated: list[SourcedTimeRange] = []
        no_range: NoRangeReason | TimeRangeStatus | None = None
        n_unread = 0
        n_over_budget = 0
        for file in files:
            read = reads.answered.get(flushed_id(file))
            if read is None:
                n_unread += 1
                n_over_budget += flushed_id(file) in reads.over_budget
                continue

            parsed = _record_file_values(
                session, version, read, run=run, parsers=parsers
            )
            if isinstance(parsed, SourcedTimeRange):
                dated.append(parsed)
            else:
                no_range = no_range or parsed

        if n_unread:
            run.cannot(
                [version_id],
                source,
                _unread_reason(
                    n_unread, len(files), n_over_budget, reading.time_bounds_budget
                ),
            )
            continue

        if no_range is not None:
            _write_version_ranges(
                session,
                version_id,
                source,
                [_without_range(version_id, source, _status_of(no_range))],
                run=run,
            )
            continue

        _write_version_values(session, version, dated, run=run)


def _record_file_values(
    session: Session,
    version: _Version,
    read: HeaderRead,
    *,
    run: _Run,
    parsers: Mapping[str, GlobalAttributesParser],
) -> SourcedTimeRange | NoRangeReason | TimeRangeStatus:
    """Record one file's header and its time bounds' range."""
    source = InformationSource.VARIABLE_VALUES
    recorded = record_file_header(
        session,
        read,
        dataset_version_ids=[version.dataset_version_id],
        project=version.project,
        model=version.model,
        record_parent=version.project in parsers,
        parsers=parsers,
    )
    run.wrote("filemetadatadoc")
    _count_header(run, recorded, [version.dataset_version_id], ())

    time_variable: ParsedTimeVariable | None = recorded.time_variable
    values = read.header.time_bounds
    if time_variable is None:
        return TimeRangeStatus.NO_TIME_AXIS
    if values is None:
        return TimeRangeStatus.UNREADABLE

    try:
        parsed = parse_variable_values(
            values,
            time_variable,
            project=version.project,
            reporting_interval=version.reporting_interval,
        )
    except (
        TimeVariableMismatchError,
        EmptyTimeRangeError,
        UnknownReportingIntervalError,
        UnknownProjectClimatologyIntervalsError,
    ) as error:
        logger.warning(
            "cannot read the time bounds of file %s: %s", read.file_id, error
        )
        return TimeRangeStatus.UNREADABLE

    start_raw = None if values.first_bounds is None else repr(values.first_bounds[0])
    end_raw = None if values.last_bounds is None else repr(values.last_bounds[1])
    if parsed.dated is None:
        if start_raw is not None and end_raw is not None:
            _write_file_range(
                session,
                FileTimeRange.raw_only(
                    file_id=read.file_id,
                    source=source,
                    start_raw=start_raw,
                    end_raw=end_raw,
                    calendar_raw=time_variable.calendar_raw,
                ),
                run=run,
            )
        return parsed.no_range_because or TimeRangeStatus.UNREADABLE

    if start_raw is None or end_raw is None:  # pragma: no cover - a range needs both
        return TimeRangeStatus.UNREADABLE

    _write_file_range(
        session,
        FileTimeRange.from_sourced(
            parsed.dated,
            file_id=read.file_id,
            start_raw=start_raw,
            end_raw=end_raw,
            calendar_raw=time_variable.calendar_raw,
        ),
        run=run,
    )
    return parsed.dated


def _write_version_values(
    session: Session,
    version: _Version,
    dated: Sequence[SourcedTimeRange],
    *,
    run: _Run,
) -> None:
    """Write a version's dated range from its files' bounds, and its natural range."""
    source = InformationSource.VARIABLE_VALUES
    version_id = version.dataset_version_id

    combined = _combine(dated)
    if combined is None:
        _write_version_ranges(
            session,
            version_id,
            source,
            [_without_range(version_id, source, TimeRangeStatus.UNREADABLE)],
            run=run,
        )
        return

    natural_axis = TimeAxis(TimeUnits(natural_step_for(version.reporting_interval)))
    natural, widened = widen_to_whole_steps(
        combined.range, natural_axis, within_seconds=ON_A_STEP_EDGE_WITHIN_SECONDS
    )

    _write_version_ranges(
        session,
        version_id,
        source,
        [
            DatasetVersionTimeRange.from_sourced(
                SourcedTimeRange(combined.range, source),
                dataset_version_id=version_id,
                combined=combined,
            ),
            DatasetVersionTimeRange.from_sourced(
                SourcedTimeRange(
                    natural,
                    source,
                    Assumption.PART_STEPS_COUNT_AS_COVERED if widened else None,
                ),
                dataset_version_id=version_id,
                combined=VersionTimeRange(
                    range=natural,
                    is_contiguous=combined.is_contiguous,
                    n_files=combined.n_files,
                ),
            ),
        ],
        run=run,
    )


def _combine(ranges: Sequence[SourcedTimeRange]) -> VersionTimeRange | None:
    """
    Combine files' ranges onto the first one's axis

    Dated ranges counted from different dates are moved onto one axis first; `None`
    when they cannot be, or there are none.
    """
    if not ranges:
        return None

    axis = ranges[0].range.axis
    try:
        on_one_axis = [
            each.range
            if each.range.axis.is_comparable_with(axis)
            else convert_time_range(each.range, axis)
            for each in ranges
        ]
        return combine_file_ranges(on_one_axis)
    except (MismatchedTimeAxisError, UnknownCalendarError, NoEpochError) as error:
        logger.warning("cannot combine the ranges of a version's files: %s", error)
        return None


def _status_of(reason: NoRangeReason | TimeRangeStatus) -> TimeRangeStatus:
    """Get the status a version records for a source which gave no range."""
    if isinstance(reason, TimeRangeStatus):
        return reason

    return TIME_RANGE_STATUS_BY_NO_RANGE_REASON[reason]


def _without_range(
    dataset_version_id: int, source: InformationSource, status: TimeRangeStatus
) -> DatasetVersionTimeRange:
    return DatasetVersionTimeRange.without_range(
        dataset_version_id=dataset_version_id, source=source, status=status
    )


def _files_of(session: Session, dataset_version_id: int) -> list[File]:
    """Get a version's files, by name."""
    return list(
        session.exec(
            select(File)
            .where(col(File.dataset_version_id) == dataset_version_id)
            .order_by(col(File.filename))
        ).all()
    )


def _write_file_range(session: Session, built: FileTimeRange, *, run: _Run) -> None:
    """Write one file's range from one source, replacing an earlier one."""
    stored = get_or_create(
        session,
        lambda: session.exec(
            select(FileTimeRange).where(
                col(FileTimeRange.file_id) == built.file_id,
                col(FileTimeRange.source) == built.source,
            )
        ).one_or_none(),
        lambda: built,
    )
    if stored is not built:
        for column in (
            "start_raw",
            "end_raw",
            "start",
            "end_exclusive",
            "units",
            "calendar",
            "calendar_raw",
            "assumption",
            "recorded_at",
        ):
            setattr(stored, column, getattr(built, column))
        session.add(stored)
        session.flush()

    run.wrote("filetimerange")


def _write_version_ranges(
    session: Session,
    dataset_version_id: int,
    source: InformationSource,
    built: Sequence[DatasetVersionTimeRange],
    *,
    run: _Run,
) -> list[DatasetVersionTimeRange]:
    """
    Replace what one source says a version spans with these rows

    A row on the same units as one held replaces it in place, and a held row on units
    no longer given is deleted, so a source never says two things on one axis.
    """
    held = {
        row.units or "": row
        for row in session.exec(
            select(DatasetVersionTimeRange).where(
                col(DatasetVersionTimeRange.dataset_version_id) == dataset_version_id,
                col(DatasetVersionTimeRange.source) == source,
            )
        ).all()
    }

    written = []
    for row in built:
        stored = held.pop(row.units or "", None)
        if stored is None:
            session.add(row)
            written.append(row)
            continue

        changed = replace_time_range_values(stored, row)
        if changed is not None:
            logger.info(
                "dataset version %s's %s range now says %s, where it said %s",
                dataset_version_id,
                source.value,
                changed[1],
                changed[0],
                extra={"dataset_version_id": dataset_version_id},
            )
        session.add(stored)
        written.append(stored)

    for stale in held.values():
        session.delete(stale)

    session.flush()
    run.wrote("datasetversiontimerange", len(written))
    return written


def _recorded_ranges(
    session: Session, dataset_version_id: int
) -> list[tuple[DatasetVersionTimeRange, SourcedTimeRange]]:
    """Get a version's recorded ranges, most trusted source first."""
    rows = session.exec(
        select(DatasetVersionTimeRange).where(
            col(DatasetVersionTimeRange.dataset_version_id) == dataset_version_id,
            col(DatasetVersionTimeRange.status) == TimeRangeStatus.RECORDED,
        )
    ).all()
    ranked = []
    for row in rows:
        sourced = row.to_sourced()
        if sourced is not None:
            ranked.append((row, sourced))

    return sorted(
        ranked,
        key=lambda each: (
            TIME_RANGE_TRUST_ORDER.index(each[1].source),
            flushed_id(each[0]),
        ),
    )


def _compare_sources(session: Session, dataset_version_id: int, *, run: _Run) -> None:
    """Compare each of a version's ranges with every less trusted one, and log."""
    ranked = [sourced for _, sourced in _recorded_ranges(session, dataset_version_id)]
    for i, more in enumerate(ranked):
        for less in ranked[i + 1 :]:
            if less.source == more.source:
                continue

            try:
                found = compare_time_ranges(more, less)
            except (UnknownCalendarError, NoEpochError):
                continue

            if found is None or isinstance(found, NotComparable):
                continue

            run.disagreements.append(VersionDisagreement(dataset_version_id, found))
            logger.warning(
                "dataset version %s: its %s say it spans %s to %s, and its %s say "
                "%s to %s",
                dataset_version_id,
                more.source.value,
                more.range.start,
                more.range.end_exclusive,
                less.source.value,
                less.range.start,
                less.range.end_exclusive,
                extra={"dataset_version_id": dataset_version_id},
            )


def _preferred_axis(
    session: Session, dataset_version_id: int
) -> DatasetVersionTimeAxis | None:
    """Get the axis row to believe for a version: a fix's, else its attributes'."""
    rows = {
        InformationSource(row.source): row
        for row in session.exec(
            select(DatasetVersionTimeAxis).where(
                col(DatasetVersionTimeAxis.dataset_version_id) == dataset_version_id
            )
        ).all()
    }
    return rows.get(InformationSource.FIX) or rows.get(
        InformationSource.VARIABLE_ATTRIBUTES
    )


def _ranges_by_axis(
    session: Session, dataset_version_id: int
) -> dict[TimeAxis, tuple[DatasetVersionTimeRange, SourcedTimeRange]]:
    """Get the most trusted recorded range on each axis a version is recorded on."""
    by_axis: dict[TimeAxis, tuple[DatasetVersionTimeRange, SourcedTimeRange]] = {}
    for row, sourced in _recorded_ranges(session, dataset_version_id):
        by_axis.setdefault(sourced.range.axis, (row, sourced))

    return by_axis


def _same_kind(parent: TimeAxis, child: TimeAxis) -> bool:
    """Whether two runs' axes are the kind one branch point is placed on together."""
    if parent.units.is_natural and child.units.is_natural:
        return parent.units.step == child.units.step

    return not parent.units.is_natural and not child.units.is_natural


def derive_branch_points(  # noqa: PLR0911, PLR0912 - one return per missing input
    session: Session, child_dataset_version_id: int
) -> list[DatasetVersionBranchPoint]:
    """
    Place where a child branched on the axes both runs' ranges are recorded on

    From the child's believed parent-info row, once it is resolved to a parent version:
    `branch_time_in_parent` is read on the parent's axis (its `parent_time_units`, the
    parent's calendar) and placed on every axis the parent's ranges are recorded on;
    `branch_time_in_child` likewise on the child's. One row per pair of axes of the same
    kind (natural axes of one step, or two dated axes). Rows held for the child are
    replaced.

    Where the child's project publishes no `branch_time_in_child` (CMIP5), its end is
    left unplaced and the row names
    [BRANCH_TIME_IN_CHILD_IS_FIRST_TIME_BOUND][esmporium.datasets.Assumption.BRANCH_TIME_IN_CHILD_IS_FIRST_TIME_BOUND].

    Parameters
    ----------
    session
        The session to write into. Does not commit.

    child_dataset_version_id
        The id of the child's [DatasetVersion][esmporium.db.schema.DatasetVersion]

    Returns
    -------
    :
        The rows written, which is none while anything they need is not recorded: a
        resolved parent, the published branch time and its units (CMIP5 needs a fix
        for these), either run's time axis, or either run's range

    Raises
    ------
    BranchPointOutsideParentRangeError
        The believed parent-info row is a fix, and it places the branch outside the
        parent's recorded data
    """
    _delete_branch_points(session, [child_dataset_version_id])

    linked = _link_of(session, child_dataset_version_id)
    if linked is None:
        return []
    info, link = linked
    parent_version_id = link.parent_dataset_version_id

    if info.branch_time_in_parent is None or info.parent_time_units is None:
        logger.debug(
            "dataset version %s: no branch time with units is recorded; a CMIP5 run "
            "needs a fix to give one",
            child_dataset_version_id,
        )
        return []

    parent_axis = _preferred_axis(session, parent_version_id)
    if parent_axis is None:
        return []

    try:
        published_in_parent = TimePoint(
            info.branch_time_in_parent,
            TimeAxis(TimeUnits.parse(info.parent_time_units), parent_axis.calendar),
        )
    except UnknownTimeUnitsError as error:
        logger.warning(
            "dataset version %s: cannot read the parent's time units: %s",
            child_dataset_version_id,
            error,
        )
        return []

    child = session.exec(
        select(Dataset)
        .join(DatasetVersion, col(DatasetVersion.dataset_id) == col(Dataset.id))
        .where(col(DatasetVersion.id) == child_dataset_version_id)
    ).one()
    try:
        convention = branch_time_in_child_convention(child.project)
    except UnknownProjectBranchTimeInChildError as error:
        logger.warning("%s", error)
        return []

    child_axis = _preferred_axis(session, child_dataset_version_id)
    published_in_child = None
    assumption = None
    if convention == BranchTimeInChild.ASSUMED_FIRST_TIME_BOUND:
        assumption = Assumption.BRANCH_TIME_IN_CHILD_IS_FIRST_TIME_BOUND
    elif info.branch_time_in_child is not None and child_axis is not None:
        published_in_child = TimePoint(
            info.branch_time_in_child, child_axis.to_time_axis()
        )

    parent_ranges = _ranges_by_axis(session, parent_version_id)
    child_ranges = _ranges_by_axis(session, child_dataset_version_id)
    if not parent_ranges or not child_ranges:
        return []

    written = []
    for parent_on, (parent_row, parent_range) in parent_ranges.items():
        in_parent = _placed(published_in_parent, parent_on)
        if in_parent is None:
            continue

        _check_branch_in_parent(info, in_parent, parent_range)

        pairs: list[tuple[TimePoint | None, DatasetVersionTimeRange | None]] = []
        if published_in_child is None:
            pairs.append((None, None))
        else:
            for child_on, (child_row, child_range) in child_ranges.items():
                if not _same_kind(parent_on, child_on):
                    continue

                in_child = _placed(published_in_child, child_on)
                if in_child is not None:
                    pairs.append((in_child, child_row))
                    _check_branch_in_child(
                        child_dataset_version_id, in_child, child_range
                    )

        for in_child, placed_with in pairs:
            row = DatasetVersionBranchPoint.from_branch_point(
                BranchPoint(in_parent=in_parent, in_child=in_child),
                parent_info_id=flushed_id(info),
                child_dataset_version_id=child_dataset_version_id,
                assumption=assumption,
                parent_axis_id=flushed_id(parent_axis),
                parent_range_id=flushed_id(parent_row),
                child_axis_id=(
                    flushed_id(child_axis)
                    if child_axis is not None and in_child is not None
                    else None
                ),
                child_range_id=(
                    flushed_id(placed_with) if placed_with is not None else None
                ),
            )
            session.add(row)
            written.append(row)

    session.flush()
    return written


def _placed(point: TimePoint, axis: TimeAxis) -> TimePoint | None:
    """Get a published time on another axis, or `None` if it cannot be placed there."""
    try:
        return convert_time_point(point, axis)
    except (MismatchedTimeAxisError, UnknownCalendarError, NoEpochError) as error:
        logger.debug("cannot place %s on %s: %s", point, axis, error)
        return None


def _check_branch_in_parent(
    info: DatasetVersionParentInfo, in_parent: TimePoint, parent_range: SourcedTimeRange
) -> None:
    """Refuse a fix which branches outside the parent's data; log a published one."""
    if parent_range.range.runs_up_to(in_parent):
        return

    if InformationSource(info.source) == InformationSource.FIX:
        raise BranchPointOutsideParentRangeError(
            flushed_id(info), in_parent, parent_range
        )

    logger.warning(
        "dataset version %s branched at %s, outside its parent's data, which runs from "
        "%s to %s according to its %s; the published branch time is worth a fix",
        info.dataset_version_id,
        in_parent,
        parent_range.range.start,
        parent_range.range.end_exclusive,
        parent_range.source.value,
        extra={"dataset_version_id": info.dataset_version_id},
    )


def _check_branch_in_child(
    child_dataset_version_id: int, in_child: TimePoint, child_range: SourcedTimeRange
) -> None:
    """Log a published branch time in the child which is not where its data starts."""
    if child_range.source != InformationSource.VARIABLE_VALUES:
        return

    found = compare_branch_time_in_child(in_child, child_range.range.start)
    if found is not None:
        logger.info(
            "dataset version %s's branch_time_in_child is %s, and its data starts "
            "at %s",
            child_dataset_version_id,
            found.in_child,
            found.first_bound,
            extra={"dataset_version_id": child_dataset_version_id},
        )
