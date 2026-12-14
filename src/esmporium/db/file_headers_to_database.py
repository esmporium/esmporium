"""
Reading files' headers, and recording everything they say

One read of a file's first few kilobytes gives its global attributes (a run's parent
and branch times) and every variable's attributes (the time axis), so whoever asks for
a header gets both recorded. Reading for a parent and reading for a calendar are the
same read.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import wait
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Generic, TypeVar

from sqlmodel import Session, col, select

from esmporium.datasets import HeaderReadOutcome, InformationSource
from esmporium.db.downloads_to_database import local_copy_for_file, routes_for_file
from esmporium.db.header_health import (
    write_header_read_calls,
    write_local_header_reads,
)
from esmporium.db.results_to_database import (
    flushed_id,
    get_or_create,
    get_or_create_data_node,
    save_parent_info,
)
from esmporium.db.schema import (
    DatasetVersionParentInfo,
    DatasetVersionTimeAxis,
    File,
    FileMetadataDoc,
)
from esmporium.downloads import DEFAULT_DATA_NODE_SELECTOR, prepare_routes
from esmporium.enrich import (
    GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT,
    ManyTimeVariablesError,
    NoCalendarError,
    NoTimeUnitsError,
    parse_global_attributes,
    parse_variable_attributes,
)
from esmporium.headers import (
    DEFAULT_PER_DATA_NODE,
    HeaderParseError,
    HeaderReaderUnavailableError,
    HeaderRequest,
    LocalFileSource,
    LocalHeaderRead,
    default_read_budget,
    fan_out,
    read_file_header,
    read_headers,
)

if TYPE_CHECKING:
    from collections.abc import Collection, Hashable, Mapping, Sequence
    from concurrent.futures import Executor
    from pathlib import Path

    import httpx

    from esmporium.datasets import TimeAxis
    from esmporium.downloads import DataNodeSelector, Route
    from esmporium.enrich import GlobalAttributesParser, ParsedTimeVariable
    from esmporium.headers import (
        FileHeader,
        HeaderReadCall,
        HeaderReadCallObserver,
        ReadBudget,
    )

logger = logging.getLogger(__name__)

_Key = TypeVar("_Key", bound="Hashable")


@dataclass(frozen=True)
class FileCandidate:
    """
    One file whose header could be read, and the routes it could be read over
    """

    file_id: int
    """Which [File][esmporium.db.schema.File] this is"""

    filename: str
    """The file's name, for log lines"""

    published_size: int | None
    """How big the search index says it is, as a fallback for the node's figure"""

    routes: tuple[Route, ...]
    """
    Every fetchable route to it, for the selector to choose between

    Empty for a file with no fetchable route, which can still be read from a local copy.
    """

    def to_header_request(self) -> HeaderRequest:
        """
        Build the request that reads this file's header from a data node

        Returns
        -------
        :
            The request
        """
        return HeaderRequest(
            routes=self.routes,
            file_id=self.file_id,
            filename=self.filename,
            published_size=self.published_size,
        )


DEFAULT_MAX_FILE_CANDIDATES = 3
"""
How many of a simulation's files to try before giving up on it

Every file of a simulation carries the same parent and calendar, so any one of them
answers the question. A file whose data nodes do not answer is therefore bad luck
rather than a dead end -- the next file is tried instead, and the simulation is only
given up on once this many have failed.

One would be too few: a simulation whose other files are perfectly readable would be
lost to a single unlucky pick. Every file would be too many, because each unanswered
one costs a timeout, and that time is taken from the simulations still waiting. Three
files of about two routes each is at most six attempts.
"""


def file_candidate(session: Session, file: File) -> FileCandidate:
    """
    Get one file as a candidate to read, with every fetchable route to it

    Parameters
    ----------
    session
        The session to read with

    file
        The file

    Returns
    -------
    :
        The candidate, whose routes are empty if none is fetchable
    """
    return FileCandidate(
        file_id=flushed_id(file),
        filename=file.filename,
        published_size=file.size,
        routes=prepare_routes(routes_for_file(session, flushed_id(file))),
    )


def file_candidates(
    session: Session,
    dataset_version_ids: Collection[int],
    *,
    most: int = DEFAULT_MAX_FILE_CANDIDATES,
) -> tuple[FileCandidate, ...]:
    """
    Pick the few files of some versions worth trying, smallest first

    For a question any one of the files answers, such as a run's parent or calendar.

    Parameters
    ----------
    session
        The session to read with

    dataset_version_ids
        The versions whose files may be read

    most
        The most candidates to return. See
        [DEFAULT_MAX_FILE_CANDIDATES][(m).DEFAULT_MAX_FILE_CANDIDATES].

    Returns
    -------
    :
        The files to try, best first, and empty if none can be read at all

        Empty when no file is recorded, or none of them has a route that is bytes over
        HTTPS or a downloaded copy.
    """
    wanted = tuple(dataset_version_ids)
    if not wanted:
        return ()

    files = session.exec(
        select(File)
        .where(col(File.dataset_version_id).in_(wanted))
        # Smallest first, then by name so the choice is deterministic rather than
        # whatever order the database happened to return. A file with no recorded
        # size sorts last: it might be enormous.
        .order_by(
            col(File.size).is_(None),
            col(File.size),
            col(File.filename),
        )
    ).all()

    readable = [
        candidate
        for candidate in (file_candidate(session, each) for each in files)
        if candidate.routes or local_copy_for_file(session, candidate.file_id)
    ]

    candidates: list[FileCandidate] = []
    seen_nodes: set[str] = set()
    for candidate in readable:
        if len(candidates) >= most:
            break

        # Prefer a file on a data node we have not already lined up. A second file on
        # the same node adds nothing a route fallback would not already have tried,
        # and the point of a second candidate is to reach a *different* node.
        nodes = {route.data_node for route in candidate.routes}
        if candidates and nodes <= seen_nodes:
            continue

        seen_nodes |= nodes
        candidates.append(candidate)

    if candidates:
        return tuple(candidates)

    # Nothing reached a new node, which happens when every file is on one node. Fall
    # back to the smallest readable file rather than reporting nothing readable: one
    # node is still a node.
    return tuple(readable[:1])


@dataclass(frozen=True)
class HeaderRead:
    """
    One file's header, and where its bytes came from
    """

    header: FileHeader
    """What the read found"""

    file_id: int
    """The file that was read"""

    local_path: Path | None = None
    """The downloaded copy the bytes were read from, or `None` for a data node"""


class ReadLocation(str, Enum):
    """
    Where a file's bytes are read from, which is what decides how a read is paced

    Each has its own executor in [read_first_headers][(m).read_first_headers] and
    [enrich_datasets][esmporium.db.enrich_datasets], because which one is slow depends
    on the system: a data node is a round trip away, and a local copy is usually close
    but, on some shared filesystems, slower still.
    """

    LOCAL = "local"
    """A downloaded copy of the file"""

    REMOTE = "remote"
    """A data node, over HTTP range requests"""


@dataclass(frozen=True)
class FirstHeaderReads(Generic[_Key]):
    """
    What [read_first_headers][(m).read_first_headers] found for each key
    """

    answered: Mapping[_Key, HeaderRead]
    """The header read for each key one of its files answered for"""

    over_budget: frozenset[_Key]
    """
    The keys nothing answered for where a read ran out of its budget

    [TRUNCATED_HEADER][esmporium.datasets.HeaderReadOutcome.TRUNCATED_HEADER]: the
    file was there and could be read with a bigger budget, which is worth telling
    whoever chose the budget.
    """


def read_first_headers(  # noqa: PLR0913 - one argument per injection seam
    session: Session,
    candidates: Mapping[_Key, Sequence[FileCandidate]],
    *,
    prefer_local: bool = True,
    time_bounds: bool = False,
    client: httpx.Client | None = None,
    selector: DataNodeSelector = DEFAULT_DATA_NODE_SELECTOR,
    observer: HeaderReadCallObserver | None = None,
    record_health: bool = True,
    budget: ReadBudget | None = None,
    executors: Mapping[ReadLocation, Executor] | None = None,
    per_data_node: int | None = DEFAULT_PER_DATA_NODE,
) -> FirstHeaderReads[_Key]:
    """
    Read one header for each key, from the first of its candidate files that answers

    Downloaded copies are read first when `prefer_local` is set. Then **one pass per
    candidate file, not one request per candidate**: the first pass asks every key's
    best file at once, and only the keys that pass could not answer come back for
    their second. So a run where everything works costs one read per key, and a key
    whose best file lives on a dead node costs a bounded handful rather than being
    given up on.

    Parameters
    ----------
    session
        The session to read local copies' locations with, and to write what each read
        cost through. Does not commit. Used only from the calling thread.

    candidates
        The files to try for each key, best first

    prefer_local
        Whether to read a downloaded copy, where there is one, before any data node

    time_bounds
        Whether to read the first and last time bounds too. See
        [read_header][esmporium.headers.read_header].

    client
        The client to request with, or `None` to build one per pass

    selector
        Which route to try next for each file

    observer
        Told about each HTTP attempt, as well as the health recorder

    record_health
        Whether to record what each read cost: each HTTP attempt into
        [HeaderReadCallRecord][esmporium.db.schema.HeaderReadCallRecord], and each
        read of a local copy into
        [LocalHeaderReadRecord][esmporium.db.schema.LocalHeaderReadRecord]

    budget
        How much may be fetched from one file, or `None` for the default for this
        kind of read (see [default_read_budget][esmporium.headers.default_read_budget])

    executors
        Where to run the reads from each [ReadLocation][(m).ReadLocation], or `None`
        to run every read one at a time in this thread

        A location missing from the mapping is read one at a time in this thread.
        See [read_headers][esmporium.headers.read_headers] for what fits.

    per_data_node
        How many reads may be in flight against one data node

    Returns
    -------
    :
        The header read for each key that one of its files answered for, and which of
        the others ran out of budget

        A key nothing answered for is left out of
        [answered][(m).FirstHeaderReads.answered], so a caller can say which.
    """
    executors = executors or {}
    if budget is None:
        budget = default_read_budget(time_bounds=time_bounds)
    answered: dict[_Key, HeaderRead] = {}
    over_budget: set[_Key] = set()

    if prefer_local:
        _read_local_copies(
            session,
            candidates,
            time_bounds=time_bounds,
            budget=budget,
            executor=executors.get(ReadLocation.LOCAL),
            record_health=record_health,
            answered=answered,
            over_budget=over_budget,
        )

    remote = {
        key: tuple(each for each in files if each.routes)
        for key, files in candidates.items()
        if key not in answered
    }
    _read_from_data_nodes(
        session,
        {key: files for key, files in remote.items() if files},
        time_bounds=time_bounds,
        client=client,
        selector=selector,
        observer=observer,
        record_health=record_health,
        budget=budget,
        executor=executors.get(ReadLocation.REMOTE),
        per_data_node=per_data_node,
        answered=answered,
        over_budget=over_budget,
    )

    return FirstHeaderReads(
        answered=answered, over_budget=frozenset(over_budget - set(answered))
    )


def _read_from_data_nodes(  # noqa: PLR0913 - one argument per injection seam
    session: Session,
    candidates: Mapping[_Key, Sequence[FileCandidate]],
    *,
    time_bounds: bool,
    client: httpx.Client | None,
    selector: DataNodeSelector,
    observer: HeaderReadCallObserver | None,
    record_health: bool,
    budget: ReadBudget,
    executor: Executor | None,
    per_data_node: int | None,
    answered: dict[_Key, HeaderRead],
    over_budget: set[_Key],
) -> None:
    """Read one header per key from data nodes, one pass per candidate file."""
    if not candidates:
        return

    # Buffered rather than written as they happen. A `Session` must not be shared
    # between threads, and writing through a second connection would block on this
    # one's write lock -- so the attempts are collected here and written through the
    # caller's session once reading is finished and single-threaded again.
    collected: list[HeaderReadCall] = []
    guard = threading.Lock()

    def collect(call: HeaderReadCall) -> None:
        with guard:
            collected.append(call)

    watching: list[HeaderReadCallObserver] = []
    if record_health:
        watching.append(collect)
    if observer is not None:
        watching.append(observer)

    try:
        for attempt in range(max(len(files) for files in candidates.values())):
            asking = [
                (key, files[attempt])
                for key, files in candidates.items()
                if key not in answered and attempt < len(files)
            ]
            if not asking:
                break

            if attempt:
                logger.info(
                    "trying another file for %d header(s) whose first did not answer",
                    len(asking),
                    extra={"n_headers": len(asking), "candidate_number": attempt + 1},
                )

            results = read_headers(
                [candidate.to_header_request() for _, candidate in asking],
                client=client,
                selector=selector,
                observer=fan_out(*watching) if watching else None,
                time_bounds=time_bounds,
                budget=budget,
                executor=executor,
                per_data_node=per_data_node,
            )

            for (key, candidate), result in zip(asking, results, strict=True):
                if result.header is not None:
                    answered[key] = HeaderRead(result.header, candidate.file_id)
                elif any(
                    each.outcome is HeaderReadOutcome.TRUNCATED_HEADER
                    for each in result.failures
                ):
                    over_budget.add(key)
    finally:
        # In a `finally` so that a read which raises still leaves behind what the data
        # nodes did, which is the evidence needed to work out why.
        if collected:
            write_header_read_calls(session, collected)


def _read_local_copies(  # noqa: PLR0913 - the reads, and how to run them
    session: Session,
    candidates: Mapping[_Key, Sequence[FileCandidate]],
    *,
    time_bounds: bool,
    budget: ReadBudget,
    executor: Executor | None,
    record_health: bool,
    answered: dict[_Key, HeaderRead],
    over_budget: set[_Key],
) -> None:
    """Read one header per key from the first of its files with a readable copy."""
    # Where the copies are is a database question, so it is answered here, in the
    # calling thread; only the reading goes to the executor.
    copies = {
        key: copies_of_key
        for key, files in candidates.items()
        if (
            copies_of_key := tuple(
                (candidate, path)
                for candidate in files
                if (path := local_copy_for_file(session, candidate.file_id)) is not None
            )
        )
    }
    if not copies:
        return

    keys = list(copies)
    failure: BaseException | None = None
    if executor is None:
        finished = [
            _read_first_local_copy(copies[key], time_bounds=time_bounds, budget=budget)
            for key in keys
        ]
    else:
        futures = [
            executor.submit(
                _read_first_local_copy,
                copies[key],
                time_bounds=time_bounds,
                budget=budget,
            )
            for key in keys
        ]
        # Every read is waited for before any error is raised, so what the others
        # cost is still recorded.
        wait(futures)
        failure = next(
            (error for future in futures if (error := future.exception()) is not None),
            None,
        )
        finished = [future.result() for future in futures if not future.exception()]

    if record_health:
        write_local_header_reads(
            session, [each for _, reads in finished for each in reads]
        )

    if failure is not None:
        raise failure

    for key, (read, reads) in zip(keys, finished, strict=True):
        if read is not None:
            answered[key] = read
        elif any(each.outcome is HeaderReadOutcome.TRUNCATED_HEADER for each in reads):
            over_budget.add(key)


def _read_first_local_copy(
    copies: Sequence[tuple[FileCandidate, Path]],
    *,
    time_bounds: bool,
    budget: ReadBudget,
) -> tuple[HeaderRead | None, tuple[LocalHeaderRead, ...]]:
    """
    Read the header of the first of these copies that reads, and say what each cost

    Touches no session, so it can run in any thread.
    """
    reads: list[LocalHeaderRead] = []
    for candidate, path in copies:
        started = time.monotonic()
        source: LocalFileSource | None = None
        try:
            with LocalFileSource(path, budget=budget) as source:
                header = read_file_header(source, time_bounds=time_bounds)
        except HeaderReaderUnavailableError:
            # A missing install, not a bad copy: no other copy or data node will read
            # this either, so stop with the message saying what to install.
            raise
        except (OSError, HeaderParseError) as error:
            reads.append(
                LocalHeaderRead(
                    file_id=candidate.file_id,
                    local_path=str(path),
                    outcome=(
                        error.outcome if isinstance(error, HeaderParseError) else None
                    ),
                    error=f"{type(error).__name__}: {error}",
                    bytes_read=source.bytes_read if source is not None else 0,
                    n_reads=source.n_requests if source is not None else 0,
                    seconds=time.monotonic() - started,
                )
            )
            logger.warning(
                "could not read the downloaded copy of %s at %s: %s",
                candidate.filename,
                path,
                error,
                extra={"file_id": candidate.file_id, "local_path": str(path)},
            )
            continue

        reads.append(
            LocalHeaderRead(
                file_id=candidate.file_id,
                local_path=str(path),
                outcome=HeaderReadOutcome.SUCCESS,
                error=None,
                bytes_read=header.bytes_read,
                n_reads=header.n_requests,
                seconds=time.monotonic() - started,
            )
        )
        logger.debug(
            "read the header of %s from its downloaded copy",
            candidate.filename,
            extra={
                "file_id": candidate.file_id,
                "local_path": str(path),
                "bytes_read": header.bytes_read,
                "n_requests": header.n_requests,
            },
        )
        return HeaderRead(header, candidate.file_id, local_path=path), tuple(reads)

    return None, tuple(reads)


@dataclass(frozen=True)
class RecordedHeader:
    """
    What recording one file's header wrote
    """

    parent_info: tuple[DatasetVersionParentInfo, ...]
    """The parent rows written, one per version, or none if the parent was not wanted"""

    axes: tuple[DatasetVersionTimeAxis, ...]
    """The time axis rows written or kept, one per version, or none for no time axis"""

    time_variable: ParsedTimeVariable | None
    """What the file's time variable says, or `None` when it has none we could read"""


def record_file_header(  # noqa: PLR0913 - a read, and what it answers for
    session: Session,
    read: HeaderRead,
    *,
    dataset_version_ids: Collection[int],
    project: str,
    model: str,
    record_parent: bool = True,
    parsers: Mapping[
        str, GlobalAttributesParser
    ] = GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT,
) -> RecordedHeader:
    """
    Record everything one header said, against every version it answers for

    Writes the file's [FileMetadataDoc][esmporium.db.schema.FileMetadataDoc], replacing
    an earlier read of the same file, then what its attributes say: see
    [record_header_attributes][(m).record_header_attributes].

    Parameters
    ----------
    session
        The session to write into. Does not commit.

    read
        The header, and where it came from

    dataset_version_ids
        Every version the header answers for: the file's own, and any others of the
        same simulation

    project
        The project of the simulation, which picks the parser of its global attributes

    model
        The model that ran it, as [Dataset.model][esmporium.db.schema.Dataset.model]
        spells it

    record_parent
        Whether to record the parent the global attributes declare

    parsers
        Which parser to use per project for the global attributes

    Returns
    -------
    :
        What was written

    Raises
    ------
    UnknownProjectGlobalAttributesParserError
        The parent is wanted and the project has no parser registered
    """
    save_file_metadata(session, read)

    return record_header_attributes(
        session,
        global_attributes=read.header.global_attributes,
        variable_attributes=read.header.variable_attributes,
        file_id=read.file_id,
        dataset_version_ids=dataset_version_ids,
        project=project,
        model=model,
        record_parent=record_parent,
        parsers=parsers,
    )


def save_file_metadata(session: Session, read: HeaderRead) -> FileMetadataDoc:
    """
    Write everything a read of a file's header found, replacing an earlier read

    Parameters
    ----------
    session
        The session to write into. Does not commit.

    read
        The header, and where it came from

    Returns
    -------
    :
        The row, flushed
    """
    route = read.header.route
    data_node_id = (
        flushed_id(get_or_create_data_node(session, route.data_node))
        if route is not None
        else None
    )
    built = FileMetadataDoc.from_file_header(
        read.header,
        file_id=read.file_id,
        data_node_id=data_node_id,
        local_path=str(read.local_path) if read.local_path is not None else None,
    )

    stored = get_or_create(
        session,
        lambda: stored_file_metadata(session, read.file_id),
        lambda: built,
    )
    if stored is not built:
        for column in (
            "global_attributes",
            "variable_attributes",
            "layout",
            "file_size",
            "data_node_id",
            "data_access_id",
            "url",
            "local_path",
            "retrieved_at",
        ):
            setattr(stored, column, getattr(built, column))
        session.add(stored)
        session.flush()

    return stored


def stored_file_metadata(session: Session, file_id: int) -> FileMetadataDoc | None:
    """
    Find what an earlier read of a file's header found, if it was read

    Parameters
    ----------
    session
        The session to read with

    file_id
        The file

    Returns
    -------
    :
        The row, or `None` if the file's header has not been read
    """
    return session.exec(
        select(FileMetadataDoc).where(col(FileMetadataDoc.file_id) == file_id)
    ).one_or_none()


def record_stored_file_metadata(  # noqa: PLR0913 - a stored read, and what it answers for
    session: Session,
    stored: FileMetadataDoc,
    *,
    dataset_version_ids: Collection[int],
    project: str,
    model: str,
    record_parent: bool = True,
    parsers: Mapping[
        str, GlobalAttributesParser
    ] = GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT,
) -> RecordedHeader:
    """
    Record what an earlier read of a file's header said, without reading it again

    Parameters
    ----------
    session
        The session to write into. Does not commit.

    stored
        What the earlier read found

    dataset_version_ids
        Every version it answers for

    project
        The project of the simulation

    model
        The model that ran it

    record_parent
        Whether to record the parent the global attributes declare

    parsers
        Which parser to use per project for the global attributes

    Returns
    -------
    :
        What was written
    """
    return record_header_attributes(
        session,
        global_attributes=json.loads(stored.global_attributes),
        variable_attributes=json.loads(stored.variable_attributes),
        file_id=stored.file_id,
        dataset_version_ids=dataset_version_ids,
        project=project,
        model=model,
        record_parent=record_parent,
        parsers=parsers,
    )


def record_header_attributes(  # noqa: PLR0913 - attributes, and what they answer for
    session: Session,
    *,
    global_attributes: Mapping[str, object],
    variable_attributes: Mapping[str, Mapping[str, object]],
    file_id: int,
    dataset_version_ids: Collection[int],
    project: str,
    model: str,
    record_parent: bool = True,
    parsers: Mapping[
        str, GlobalAttributesParser
    ] = GLOBAL_ATTRIBUTES_PARSERS_BY_PROJECT,
) -> RecordedHeader:
    """
    Record what a file's global and variable attributes say

    - The parent its global attributes declare, as a
      [GLOBAL_ATTRIBUTES][esmporium.datasets.InformationSource.GLOBAL_ATTRIBUTES]
      parent-info row for every version.
    - The time axis its time variable is on, as a
      [VARIABLE_ATTRIBUTES][esmporium.datasets.InformationSource.VARIABLE_ATTRIBUTES]
      axis row for every version. See [save_time_axis][(m).save_time_axis] for which
      file's axis a version keeps.

    Every row names `file_id`, including on versions whose own files were not read,
    because that is the file the fact really came from.

    Parameters
    ----------
    session
        The session to write into. Does not commit.

    global_attributes
        The file's global attributes

    variable_attributes
        Every variable's attributes, keyed by variable name

    file_id
        The file they were read from

    dataset_version_ids
        Every version they answer for

    project
        The project of the simulation

    model
        The model that ran it

    record_parent
        Whether to record the parent

    parsers
        Which parser to use per project for the global attributes

    Returns
    -------
    :
        What was written

        A time variable whose attributes do not give an axis -- no units, no calendar,
        or more than one variable marked as time -- writes no axis row, and is logged.
    """
    versions = tuple(sorted(dataset_version_ids))

    parent_info: tuple[DatasetVersionParentInfo, ...] = ()
    if record_parent:
        info = parse_global_attributes(
            global_attributes, project=project, model=model, parsers=parsers
        )
        parent_info = tuple(
            save_parent_info(
                session,
                version_id,
                info,
                InformationSource.GLOBAL_ATTRIBUTES,
                file_id=file_id,
            )
            for version_id in versions
        )

    try:
        time_variable = parse_variable_attributes(variable_attributes).time
    except (ManyTimeVariablesError, NoTimeUnitsError, NoCalendarError) as error:
        logger.warning(
            "the time variable of file %s gives no time axis: %s",
            file_id,
            error,
            extra={"file_id": file_id},
        )
        time_variable = None

    axes: tuple[DatasetVersionTimeAxis, ...] = ()
    if time_variable is not None:
        axes = tuple(
            save_time_axis(session, version_id, time_variable.axis, file_id=file_id)
            for version_id in versions
        )

    return RecordedHeader(
        parent_info=parent_info, axes=axes, time_variable=time_variable
    )


def save_time_axis(
    session: Session, dataset_version_id: int, axis: TimeAxis, *, file_id: int
) -> DatasetVersionTimeAxis:
    """
    Write the time axis a file's attributes put a version's data on

    One [VARIABLE_ATTRIBUTES][esmporium.datasets.InformationSource.VARIABLE_ATTRIBUTES]
    row per version. An axis read from one of the version's own files is kept over one
    read from another version of the same simulation, because a run's calendar is
    shared but its time units are not guaranteed to be. Otherwise the newer read
    replaces the older one. Either way a difference is logged, which is how a run
    whose versions are on different units shows itself.

    Parameters
    ----------
    session
        The session to write into. Does not commit.

    dataset_version_id
        The version

    axis
        The axis the file's time variable is on

    file_id
        The file whose attributes said so

    Returns
    -------
    :
        The row written or kept, flushed
    """
    built = DatasetVersionTimeAxis.from_time_axis(
        axis,
        dataset_version_id=dataset_version_id,
        source=InformationSource.VARIABLE_ATTRIBUTES,
        file_id=file_id,
    )
    stored = get_or_create(
        session,
        lambda: _find_time_axis(
            session, dataset_version_id, InformationSource.VARIABLE_ATTRIBUTES
        ),
        lambda: built,
    )
    if stored is built:
        return stored

    differs = (stored.units, stored.calendar) != (built.units, built.calendar)
    keep = _is_own_file(session, stored.file_id, dataset_version_id) and not (
        _is_own_file(session, file_id, dataset_version_id)
    )
    if differs:
        logger.warning(
            "dataset version %s: file %s puts its time on %r (%s), where file %s "
            "said %r (%s); keeping the %s",
            dataset_version_id,
            file_id,
            built.units,
            built.calendar,
            stored.file_id,
            stored.units,
            stored.calendar,
            "earlier, from the version's own file" if keep else "newer",
            extra={"dataset_version_id": dataset_version_id, "file_id": file_id},
        )

    if not keep:
        stored.units = built.units
        stored.calendar = built.calendar
        stored.file_id = file_id
        stored.recorded_at = built.recorded_at
        session.add(stored)
        session.flush()

    return stored


def _find_time_axis(
    session: Session, dataset_version_id: int, source: InformationSource
) -> DatasetVersionTimeAxis | None:
    """Find one source's axis row for a version, if we hold one."""
    return session.exec(
        select(DatasetVersionTimeAxis).where(
            col(DatasetVersionTimeAxis.dataset_version_id) == dataset_version_id,
            col(DatasetVersionTimeAxis.source) == source,
        )
    ).one_or_none()


def _is_own_file(
    session: Session, file_id: int | None, dataset_version_id: int
) -> bool:
    """Whether a file is one of a version's own."""
    if file_id is None:
        return False

    file = session.get(File, file_id)
    return file is not None and file.dataset_version_id == dataset_version_id
