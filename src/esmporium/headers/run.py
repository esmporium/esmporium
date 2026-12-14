"""
Reading many files' headers, across routes, nodes and threads
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import wait
from dataclasses import dataclass
from typing import TYPE_CHECKING

import httpx

from esmporium.datasets import HeaderReadOutcome
from esmporium.downloads import (
    DEFAULT_DATA_NODE_SELECTOR,
    DataNodeLimiter,
    SelectorOfferedNoRouteError,
    build_data_node_limiter,
    no_data_node_limit,
)
from esmporium.headers.contents import DEFAULT_TIME_VARIABLE
from esmporium.headers.errors import (
    HeaderParseError,
    HeaderReadError,
    HeaderReaderUnavailableError,
)
from esmporium.headers.fetching import (
    DEFAULT_CONNECT_TIMEOUT_SECONDS,
    DEFAULT_READ_TIMEOUT_SECONDS,
    read_header,
)

if TYPE_CHECKING:
    from collections.abc import Iterable
    from concurrent.futures import Executor

    from tenacity import Retrying

    from esmporium.downloads import DataNodeSelector, Route
    from esmporium.headers.contents import FileHeader
    from esmporium.headers.health import HeaderReadCallObserver
    from esmporium.headers.sources import ReadBudget

logger = logging.getLogger(__name__)

DEFAULT_PER_DATA_NODE = 2
"""
How many header reads may run at once against any one data node, by default
"""

_PERMANENT_OUTCOMES = frozenset(
    {
        HeaderReadOutcome.MISSING,
        HeaderReadOutcome.NEEDS_CREDENTIALS,
        # Both are facts about the file rather than about any node, so every mirror
        # of it will answer the same way and a later run will too.
        HeaderReadOutcome.UNSUPPORTED_FORMAT,
        HeaderReadOutcome.TRUNCATED_HEADER,
    }
)
"""
Outcomes which will not change by trying again later

Note what is **not** here: [UNREADABLE_BYTES][esmporium.datasets.HeaderReadOutcome.UNREADABLE_BYTES]
is corrupt data rather than an unreadable format, and another copy of the file may well
be fine.
"""  # noqa: E501


@dataclass(frozen=True)
class HeaderRequest:
    """
    One file whose header we want, and everything needed to go and get it
    """

    routes: tuple[Route, ...]
    """
    Every route we know of for this file
    """

    file_id: int | None = None
    """
    Which [File][esmporium.db.schema.File] this is
    """

    filename: str | None = None
    """What to call this file in a log line, when there is something to call it"""

    published_size: int | None = None
    """
    How long the search index says the file is

    Only a fallback for when a data node does not report a size. See
    [read_header][esmporium.headers.read_header].
    """

    @property
    def label(self) -> str:
        """
        Something to call this file in a log line

        Returns
        -------
        :
            The filename if there is one, and otherwise the file id or a placeholder
        """
        if self.filename is not None:
            return self.filename

        return f"file {self.file_id}" if self.file_id is not None else "an unnamed file"


@dataclass(frozen=True)
class RouteFailure:
    """One route that was tried for a header and did not serve it"""

    route: Route
    """The route that was tried"""

    outcome: HeaderReadOutcome
    """How it failed"""

    error: Exception
    """The exception it failed with, kept live so a caller can inspect it"""


@dataclass(frozen=True)
class HeaderReadResult:
    """
    What came of trying to read one file's header
    """

    request: HeaderRequest
    """What was asked for"""

    header: FileHeader | None = None
    """The header, or `None` if no route served one"""

    failures: tuple[RouteFailure, ...] = ()
    """
    Every route that was tried and failed, in the order they were tried

    Kept in full, including on a success: "it took four mirrors" is worth knowing, and
    whether to give up depends on *all* of them rather than only the last.
    """

    @property
    def succeeded(self) -> bool:
        """
        Whether a header was read

        Returns
        -------
        :
            `True` if there is a header
        """
        return self.header is not None

    @property
    def give_up(self) -> bool:
        """
        Whether this is worth trying again in a later run

        Returns
        -------
        :
            `True` if there is nothing to gain by asking again

            A read with no failures at all and no header counts as giving up: nothing
            was tried, so trying again changes nothing.
        """
        if self.succeeded:
            return False

        if not self.failures:
            return True

        return all(failure.outcome in _PERMANENT_OUTCOMES for failure in self.failures)

    @property
    def last_error(self) -> Exception | None:
        """
        The most recent failure's exception, if anything failed

        Returns
        -------
        :
            The exception, or `None` if nothing failed
        """
        return self.failures[-1].error if self.failures else None


ResultCallback = Callable[[HeaderReadResult], None]
"""
Told about each file as soon as its header is read or given up on
"""


def read_one_header(  # noqa: PLR0913 - the keyword-only extras are deliberate injection seams
    client: httpx.Client,
    request: HeaderRequest,
    *,
    selector: DataNodeSelector = DEFAULT_DATA_NODE_SELECTOR,
    observer: HeaderReadCallObserver | None = None,
    max_routes: int | None = None,
    limiter: DataNodeLimiter = no_data_node_limit,
    time_bounds: bool = False,
    time_variable: str = DEFAULT_TIME_VARIABLE,
    budget: ReadBudget | None = None,
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT_SECONDS,
    read_timeout: float = DEFAULT_READ_TIMEOUT_SECONDS,
    retrying: Retrying | None = None,
) -> HeaderReadResult:
    """
    Read one file's header, working through its routes until one serves it

    Parameters
    ----------
    client
        The client to request with

    request
        The file to read, and its routes

    selector
        Which route to try next, given every route and a 0-based attempt index

        See [DataNodeSelector][esmporium.downloads.DataNodeSelector]. Shared with the
        download layer on purpose: which node holds a file is the same question
        whichever end of it you want.

    observer
        Told about each HTTP attempt as it happens

    max_routes
        The most routes to try before giving up, or `None` for no limit

    limiter
        Decides when a read against one data node may start

    time_bounds
        Whether to read the first and last values and bounds of the time coordinate
        too. See [read_header][esmporium.headers.read_header].

    time_variable
        Which variable is the time coordinate

    budget
        How much may be fetched from one file before giving up on it, or `None` for
        the default for this kind of read (see
        [default_read_budget][esmporium.headers.default_read_budget])

    connect_timeout
        How long to wait for a node to accept a connection

    read_timeout
        How long to wait for the bytes of one range once connected

    retrying
        The retry policy for one route, or `None` for the default

    Returns
    -------
    :
        What came of it, success or not

        A file no route served comes back with `header=None` and every failure
        recorded, rather than raising: one file failing is not a reason to abandon a
        run.

    Raises
    ------
    esmporium.downloads.SelectorOfferedNoRouteError
        The selector offered nothing at all, so nothing was tried. Asking for a header
        is asking for it to be read, and "we tried and nobody had it" is a different
        answer from "nobody was asked" -- so this one is loud.

    esmporium.headers.HeaderReaderUnavailableError
        The file is netCDF-4/HDF5 and `h5netcdf` is not installed. This is a fact about
        this machine, not the file or the data node, so no other route or file will
        do better, and the run stops here rather than reporting the data nodes as
        having failed.
    """
    failures: list[RouteFailure] = []
    abandoned_nodes: set[str] = set()
    offered_anything = False
    attempt = 0

    while (route := selector(request.routes, attempt)) is not None:
        offered_anything = True

        if max_routes is not None and attempt >= max_routes:
            logger.debug(
                "giving up on %s after %d route(s)",
                request.label,
                attempt,
                extra={"file_name": request.label, "max_routes": max_routes},
            )
            break

        if route.data_node in abandoned_nodes:
            # This node already failed in a way that its other URLs will repeat. Step
            # past them rather than spending a timeout each to learn the same thing.
            attempt += 1
            continue

        try:
            # The slot is held around the whole read, retries included, so a node
            # which is already busy is not asked for more while it works through what
            # it has.
            with limiter(route.data_node):
                header = read_header(
                    client,
                    route,
                    time_bounds=time_bounds,
                    time_variable=time_variable,
                    budget=budget,
                    published_size=request.published_size,
                    connect_timeout=connect_timeout,
                    read_timeout=read_timeout,
                    retrying=retrying,
                    observer=observer,
                    file_id=request.file_id,
                )
        except HeaderReaderUnavailableError:
            # A missing install, not a failed route: let it out as itself, with the
            # message saying what to install.
            raise
        except (HeaderReadError, HeaderParseError) as error:
            failures.append(
                RouteFailure(route=route, outcome=error.outcome, error=error)
            )

            if error.outcome.stops_this_data_node:
                abandoned_nodes.add(route.data_node)

            if error.outcome.stops_this_file:
                # Every mirror holds the same bytes, so every mirror would answer the
                # same way. Measured 2026-12-11, live: an ACCESS-CM2 `piControl` file
                # over its budget went on to a second CEDA route (the same failure),
                # a 404, a 30 s connect timeout and four 502s before giving up.
                logger.debug(
                    "%s failed for %s (%s), which every route would repeat; giving up",
                    route.data_node,
                    request.label,
                    error.outcome,
                    extra={
                        "data_node": route.data_node,
                        "file_name": request.label,
                        "outcome": str(error.outcome),
                    },
                )
                break

            logger.debug(
                "%s failed for %s (%s), trying the next route",
                route.data_node,
                request.label,
                error.outcome,
                extra={
                    "data_node": route.data_node,
                    "file_name": request.label,
                    "outcome": str(error.outcome),
                    "data_node_abandoned": error.outcome.stops_this_data_node,
                },
            )
            attempt += 1
            continue

        return HeaderReadResult(
            request=request, header=header, failures=tuple(failures)
        )

    if not offered_anything:
        raise SelectorOfferedNoRouteError(request.routes, selector)

    return HeaderReadResult(request=request, header=None, failures=tuple(failures))


def read_headers(  # noqa: PLR0913 - the keyword-only extras are deliberate injection seams
    requests: Iterable[HeaderRequest],
    *,
    client: httpx.Client | None = None,
    selector: DataNodeSelector = DEFAULT_DATA_NODE_SELECTOR,
    observer: HeaderReadCallObserver | None = None,
    max_routes: int | None = None,
    on_result: ResultCallback | None = None,
    time_bounds: bool = False,
    time_variable: str = DEFAULT_TIME_VARIABLE,
    budget: ReadBudget | None = None,
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT_SECONDS,
    read_timeout: float = DEFAULT_READ_TIMEOUT_SECONDS,
    retrying: Retrying | None = None,
    executor: Executor | None = None,
    per_data_node: int | None = DEFAULT_PER_DATA_NODE,
) -> tuple[HeaderReadResult, ...]:
    """
    Read the headers of many files, optionally several at once

    Parameters
    ----------
    requests
        The files to read

    client
        The client to request with, or `None` to build and close one

    selector
        Which route to try next for each file

    observer
        Told about each HTTP attempt as it happens

        Called from whichever thread made the attempt, so an implementation touching
        anything shared has to be safe for that.

    max_routes
        The most routes to try per file, or `None` for no limit

    on_result
        Told about each file as soon as it is finished

        See [ResultCallback][(m).ResultCallback]. This is how a long run survives
        being killed.

    time_bounds
        Whether to read the first and last values and bounds of the time coordinate
        too. See [read_header][esmporium.headers.read_header].

    time_variable
        Which variable is the time coordinate

    budget
        How much may be fetched from one file before giving up on it, or `None` for
        the default for this kind of read (see
        [default_read_budget][esmporium.headers.default_read_budget])

    connect_timeout
        How long to wait for a node to accept a connection

    read_timeout
        How long to wait for the bytes of one range once connected

    retrying
        The retry policy for one route, or `None` for the default

    executor
        Where to run the reads, or `None` to read one file at a time in this thread

        Serial by default, as downloading is: parallelism is worth asking for
        deliberately rather than being the thing that happens when nobody chose. Pass
        a `concurrent.futures.ThreadPoolExecutor`; its size is how many files are
        read at once. The executor is the caller's, and is not shut down here.

        Threads are what fits: a read spends its time waiting on a data node, the
        netCDF-4 reader waits outside `h5py`'s lock (see
        [esmporium.headers.hdf5][]), and the per-data-node limit, the client and
        `on_result` are shared in this process.

    per_data_node
        How many reads may be in flight against one data node, or `None` for no limit

        Only applied when an `executor` is given, since one at a time cannot exceed it.

    Returns
    -------
    :
        One result per *request*, in the order the requests were given

        Position is preserved whatever order the threads finish in, so a result can be
        matched back to what was asked for.
    """
    ordered = tuple(requests)
    if not ordered:
        return ()

    limiter = (
        build_data_node_limiter(per_data_node)
        if executor is not None and per_data_node is not None
        else no_data_node_limit
    )

    owns_client = client is None
    if client is None:
        client = httpx.Client(follow_redirects=True)

    def read_one(indexed: tuple[int, HeaderRequest]) -> tuple[int, HeaderReadResult]:
        # Carries the request's position with it, so results can be put back in the
        # order they were asked for however they come back.
        index, request = indexed
        result = read_one_header(
            client,
            request,
            selector=selector,
            observer=observer,
            max_routes=max_routes,
            limiter=limiter,
            time_bounds=time_bounds,
            time_variable=time_variable,
            budget=budget,
            connect_timeout=connect_timeout,
            read_timeout=read_timeout,
            retrying=retrying,
        )
        if on_result is not None:
            on_result(result)

        return index, result

    try:
        todo = tuple(enumerate(ordered))
        if executor is not None:
            # Every read is waited for before any error is raised, so whatever the
            # other reads handed to `on_result` has been acted on, and nothing is
            # still using the client when it is closed.
            futures = [executor.submit(read_one, each) for each in todo]
            wait(futures)
            finished = [future.result() for future in futures]
        else:
            finished = [read_one(each) for each in todo]
    finally:
        if owns_client:
            client.close()

    results = dict(finished)

    return tuple(results[index] for index in range(len(ordered)))
