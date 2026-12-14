"""
Where a file's bytes come from: a data node, a local file, or bytes already in hand

Every reader in this package takes a [ByteSource][(m).ByteSource] and asks it for
the bytes at an offset. It is not told where they come from, so one parser serves a
remote file, a local copy and a test fixture alike.
"""

from __future__ import annotations

import os
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from esmporium.headers.errors import TruncatedHeaderError, UnreadableHeaderError

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from contextlib import AbstractContextManager
    from types import TracebackType

DEFAULT_BLOCK_BYTES = 64 * 1024
"""
The least a source fetches whenever a read asks for bytes it does not hold yet

Sized from measurement: the header of every CMIP5 and CMIP6 file sampled, global and
variable attributes included, ends within 42,231 bytes, so one block from the start
of a file holds all of it. Readers then ask for many small pieces, and a block turns
those into one fetch.
"""


@dataclass(frozen=True)
class ReadBudget:
    """
    How much one read of one file may fetch before it gives up

    A ceiling, not a target: a read stops fetching as soon as the reader has what it
    asked for, so a file which needs less than the budget costs only what it needs.
    The budget exists so that a pathological file cannot be fetched in full, one
    request at a time, which is the cost reading only a header exists to avoid.
    """

    max_requests: int
    """The most separate fetches of the file"""

    max_bytes: int
    """The most bytes to fetch from the file in total"""

    block_bytes: int = DEFAULT_BLOCK_BYTES
    """The least to fetch whenever a read misses what is held"""


HEADER_READ_BUDGET = ReadBudget(max_requests=8, max_bytes=1024 * 1024)
"""
The budget for reading a file's header alone

A header takes one fetch on every file sampled, global and variable attributes
included. The headroom is for a netCDF-4 file whose attributes are stored late.
"""

TIME_BOUNDS_READ_BUDGET = ReadBudget(
    max_requests=32, max_bytes=32 * DEFAULT_BLOCK_BYTES
)
"""
The budget for reading a file's header and its first and last time bounds

In a chunked netCDF-4 file each end of the time variable and of its bounds is found
by walking that variable's chunk index, and each node of the index can sit anywhere
in the file, so the fetches grow with how deep the index is -- with the number of
chunks, roughly its logarithm -- and not with the file's size. Measured: 2 requests on
the CMIP5 and CMIP7 files recorded, 6 on the CMIP6 one, and 11 (704 KiB) on ACCESS-CM2
`piControl` `tas` `Amon`, one 449 MB file of 6,000 steps (2026-12-14). Thirty-two is
about three times the deepest seen, and the bytes are a whole block per request, so
the byte ceiling can never be reached before the request ceiling.
"""


def default_read_budget(*, time_bounds: bool) -> ReadBudget:
    """
    Get the budget for a kind of read

    Parameters
    ----------
    time_bounds
        Whether the read takes the first and last time bounds as well as the header

    Returns
    -------
    :
        [TIME_BOUNDS_READ_BUDGET][(m).TIME_BOUNDS_READ_BUDGET] or
        [HEADER_READ_BUDGET][(m).HEADER_READ_BUDGET]
    """
    return TIME_BOUNDS_READ_BUDGET if time_bounds else HEADER_READ_BUDGET


class BytesNotHeldError(Exception):
    """
    A read asked for bytes the source does not hold, while it was told not to fetch

    Not a failure. Raised only inside [ByteSource.held_only][(m).ByteSource.held_only],
    so that a reader running under a lock (`h5py`'s) leaves it before the bytes are
    fetched; whoever is driving the read fetches them with
    [ByteSource.fetch][(m).ByteSource.fetch] and reads again.
    """

    def __init__(self, offset: int, count: int) -> None:
        """
        Initialise

        Parameters
        ----------
        offset
            Where the read wanted to start

        count
            How many bytes it wanted
        """
        super().__init__(f"{count} bytes from offset {offset} are not held")
        self.offset = offset
        self.count = count


class ByteSource(Protocol):
    """
    Something which hands out a file's bytes by offset

    Implementations: [HeldBytesSource][(m).HeldBytesSource] for bytes already in
    hand, [LocalFileSource][(m).LocalFileSource] for a file on disk, and
    [RangeSource][esmporium.headers.RangeSource] for a file on a data node.
    """

    @property
    def size(self) -> int:
        """
        How long the whole file is, in bytes

        Returns
        -------
        :
            The length
        """

    @property
    def bytes_read(self) -> int:
        """
        How many bytes have been fetched or read from the file so far

        Returns
        -------
        :
            The count
        """

    @property
    def n_requests(self) -> int:
        """
        How many separate fetches or reads of the file there have been so far

        Returns
        -------
        :
            The count
        """

    def read(self, offset: int, count: int) -> bytes:
        """
        Get `count` bytes of the file, starting at `offset`

        Parameters
        ----------
        offset
            Where to start, counted from the start of the file

        count
            How many bytes to get

        Returns
        -------
        :
            Exactly `count` bytes

        Raises
        ------
        esmporium.headers.TruncatedHeaderError
            The bytes are not held, and getting them is not allowed: they are beyond
            what the source holds, or fetching them would exceed its budget.

        esmporium.headers.UnreadableHeaderError
            The bytes asked for run past the end of the file, so whatever pointed
            there is wrong.

        BytesNotHeldError
            Inside [held_only][(c).held_only], the bytes are not held yet.
        """

    def held_only(self) -> AbstractContextManager[None]:
        """
        Serve only the bytes already held, raising for the rest rather than fetching

        For a reader that runs under a lock: it reads inside this, and on a
        [BytesNotHeldError][(m).BytesNotHeldError] the caller leaves the lock,
        [fetches][(c).fetch] the bytes and reads again, so the wait for them is not
        spent holding the lock.

        Returns
        -------
        :
            A context manager
        """

    def fetch(self, offset: int, count: int) -> None:
        """
        Fetch bytes not yet held, within the source's budget

        Parameters
        ----------
        offset
            Where to start

        count
            How many bytes are wanted

        Raises
        ------
        esmporium.headers.TruncatedHeaderError
            The source cannot get them: they are not held and it does not fetch, or
            fetching them would exceed its budget.
        """


def check_within_file(offset: int, count: int, *, size: int) -> None:
    """
    Check that a read lies inside the file

    Parameters
    ----------
    offset
        Where the read starts

    count
        How many bytes it wants

    size
        How long the file is

    Raises
    ------
    UnreadableHeaderError
        The read starts before the file or runs past its end.
    """
    if offset < 0 or count < 0 or offset + count > size:
        msg = (
            f"something in this file points at {count} bytes from offset {offset}, "
            f"which is outside the file's {size} bytes"
        )
        raise UnreadableHeaderError(msg)


class HeldBytesSource:
    r"""
    A file's bytes which are already in hand, in one or more pieces

    Serves only what it holds, and raises for anything else rather than making it
    up. Used for test fixtures, and for reading bytes fetched some other way.

    Examples
    --------
    >>> source = HeldBytesSource(b"CDF\x01rest of the header", size=1000)
    >>> source.read(0, 4)
    b'CDF\x01'

    >>> try:
    ...     source.read(500, 4)
    ... except TruncatedHeaderError as error:
    ...     error.bytes_needed
    504
    """

    def __init__(self, held: bytes | Mapping[int, bytes], *, size: int) -> None:
        """
        Initialise

        Parameters
        ----------
        held
            The bytes held: either the start of the file, or a mapping from the
            offset each piece starts at to the piece

        size
            How long the **whole** file is, which is more than what is held
            whenever only part of the file is
        """
        pieces = {0: held} if isinstance(held, bytes) else dict(held)
        for start, piece in pieces.items():
            check_within_file(start, len(piece), size=size)

        self._pieces = pieces
        self._size = size
        self._bytes_read = sum(len(piece) for piece in pieces.values())
        self._n_requests = len(pieces)

    @property
    def size(self) -> int:
        """
        How long the whole file is

        Returns
        -------
        :
            The length
        """
        return self._size

    @property
    def bytes_read(self) -> int:
        """
        How many bytes are held

        Returns
        -------
        :
            The count
        """
        return self._bytes_read

    @property
    def n_requests(self) -> int:
        """
        How many pieces the bytes are in

        Returns
        -------
        :
            The count
        """
        return self._n_requests

    def read(self, offset: int, count: int) -> bytes:
        """
        Get `count` held bytes, starting at `offset`

        Parameters
        ----------
        offset
            Where to start

        count
            How many bytes to get

        Returns
        -------
        :
            Exactly `count` bytes

        Raises
        ------
        TruncatedHeaderError
            Those bytes are not all held in one piece.
        """
        check_within_file(offset, count, size=self._size)
        for start, piece in self._pieces.items():
            if start <= offset and offset + count <= start + len(piece):
                return piece[offset - start : offset - start + count]

        raise self._not_held(offset, count)

    def held_only(self) -> AbstractContextManager[None]:
        """
        Do nothing differently: this source only ever serves what it holds

        Returns
        -------
        :
            A context manager which changes nothing
        """
        return nullcontext()

    def fetch(self, offset: int, count: int) -> None:
        """
        Refuse, because this source has nowhere to fetch from

        Parameters
        ----------
        offset
            Where to start

        count
            How many bytes are wanted

        Raises
        ------
        TruncatedHeaderError
            Always.
        """
        raise self._not_held(offset, count)

    def _not_held(self, offset: int, count: int) -> TruncatedHeaderError:
        return TruncatedHeaderError(
            offset + count,
            reason=(
                f"only {self._bytes_read} bytes of it are held, in "
                f"{self._n_requests} piece(s), and these are not among them"
            ),
        )


class BlockCache:
    """
    The bytes of a file fetched so far, and the rule for fetching more

    Shared by every source which fetches: a read of bytes it does not hold fetches at
    least a block from where the read starts, and refuses to go past a budget of
    bytes and of fetches. Subclasses say how one fetch is done.
    """

    def __init__(self, *, budget: ReadBudget = HEADER_READ_BUDGET) -> None:
        """
        Initialise

        Parameters
        ----------
        budget
            How much may be fetched from the file
        """
        self.budget = budget
        self._pieces: dict[int, bytes] = {}
        self._bytes_read = 0
        self._n_requests = 0
        self._held_only = False

    @property
    def block_bytes(self) -> int:
        """
        The least fetched whenever a read misses what is held

        Returns
        -------
        :
            The count of bytes
        """
        return self.budget.block_bytes

    @contextmanager
    def held_only(self) -> Iterator[None]:
        """
        Serve only the bytes already held, raising for the rest rather than fetching

        See [ByteSource.held_only][(m).ByteSource.held_only].

        Yields
        ------
        :
            Nothing
        """
        self._held_only = True
        try:
            yield
        finally:
            self._held_only = False

    @property
    def bytes_read(self) -> int:
        """
        How many bytes have been fetched so far

        Returns
        -------
        :
            The count
        """
        return self._bytes_read

    @property
    def n_requests(self) -> int:
        """
        How many fetches there have been so far

        Returns
        -------
        :
            The count
        """
        return self._n_requests

    def _held(self, offset: int, count: int) -> bytes | None:
        """
        Get bytes from what is already held, if one piece holds all of them

        Parameters
        ----------
        offset
            Where to start

        count
            How many bytes

        Returns
        -------
        :
            The bytes, or `None` if no single piece holds them
        """
        for start, piece in self._pieces.items():
            if start <= offset and offset + count <= start + len(piece):
                return piece[offset - start : offset - start + count]

        return None

    def _fetch(self, start: int, end: int) -> bytes:
        """
        Fetch the bytes from `start` up to, not including, `end`

        Parameters
        ----------
        start
            The first byte to fetch

        end
            One past the last byte to fetch

        Returns
        -------
        :
            Exactly `end - start` bytes
        """
        raise NotImplementedError

    def _file_size(self) -> int:
        """
        How long the file is

        Returns
        -------
        :
            The length
        """
        raise NotImplementedError

    def _read_through_cache(self, offset: int, count: int) -> bytes:
        """
        Get bytes from what is held, fetching a block from `offset` if they are not

        Parameters
        ----------
        offset
            Where to start

        count
            How many bytes to get

        Returns
        -------
        :
            Exactly `count` bytes

        Raises
        ------
        TruncatedHeaderError
            Fetching them would go past the budget.

        BytesNotHeldError
            Inside [held_only][(c).held_only], they are not held.
        """
        held = self._held(offset, count)
        if held is not None:
            return held

        if self._held_only:
            check_within_file(offset, count, size=self._file_size())
            raise BytesNotHeldError(offset, count)

        return self._fetch_block(offset, count)[:count]

    def fetch(self, offset: int, count: int) -> None:
        """
        Fetch bytes not yet held, within the budget

        Parameters
        ----------
        offset
            Where to start

        count
            How many bytes are wanted

        Raises
        ------
        TruncatedHeaderError
            Fetching them would go past the budget.
        """
        if self._held(offset, count) is None:
            self._fetch_block(offset, count)

    def _fetch_block(self, offset: int, count: int) -> bytes:
        """
        Fetch at least a block from `offset`, within the budget, and keep it

        Parameters
        ----------
        offset
            Where to start

        count
            How many bytes are wanted

        Returns
        -------
        :
            What was fetched, starting at `offset`: at least `count` bytes

        Raises
        ------
        TruncatedHeaderError
            Fetching them would go past the budget.
        """
        size = self._file_size()
        check_within_file(offset, count, size=size)
        end = min(size, offset + max(count, self.budget.block_bytes))

        if self._n_requests + 1 > self.budget.max_requests:
            raise TruncatedHeaderError(
                offset + count,
                reason=(
                    "getting them would take a fetch beyond the "
                    f"{self.budget.max_requests} this read may make"
                ),
            )

        if self._bytes_read + (end - offset) > self.budget.max_bytes:
            # Shrunk to only what was asked for before giving up, so a read near the
            # budget is not refused for the sake of a block it did not need.
            end = offset + count

        if self._bytes_read + (end - offset) > self.budget.max_bytes:
            raise TruncatedHeaderError(
                offset + count,
                reason=(
                    "getting them would take this read past the "
                    f"{self.budget.max_bytes} bytes it may fetch, of which it has "
                    f"already fetched {self._bytes_read}"
                ),
            )

        fetched = self._fetch(offset, end)
        self._pieces[offset] = fetched
        self._bytes_read += len(fetched)
        self._n_requests += 1

        return fetched


class LocalFileSource(BlockCache):
    """
    A file on disk

    Reads in blocks, and counts what it reads, as a remote source does, so a local
    read can be compared with a remote one on the same terms.

    Use as a context manager, or call [close][(c).close], to close the file.
    """

    def __init__(
        self,
        path: os.PathLike[str] | str,
        *,
        budget: ReadBudget = HEADER_READ_BUDGET,
    ) -> None:
        """
        Initialise, opening the file

        Parameters
        ----------
        path
            The file to read

        budget
            How much may be read from the file
        """
        super().__init__(budget=budget)
        self.path = path
        self._handle = open(path, "rb")
        self._size = os.fstat(self._handle.fileno()).st_size

    @property
    def size(self) -> int:
        """
        How long the file is

        Returns
        -------
        :
            The length
        """
        return self._size

    def _file_size(self) -> int:
        return self._size

    def _fetch(self, start: int, end: int) -> bytes:
        self._handle.seek(start)
        fetched = self._handle.read(end - start)
        if len(fetched) != end - start:
            msg = (
                f"{self.path} gave {len(fetched)} bytes from offset {start} where it "
                f"is {self._size} bytes long and {end - start} were asked for"
            )
            raise UnreadableHeaderError(msg)

        return fetched

    def read(self, offset: int, count: int) -> bytes:
        """
        Get `count` bytes of the file, starting at `offset`

        Parameters
        ----------
        offset
            Where to start

        count
            How many bytes to get

        Returns
        -------
        :
            Exactly `count` bytes
        """
        return self._read_through_cache(offset, count)

    def close(self) -> None:
        """Close the file"""
        self._handle.close()

    def __enter__(self) -> LocalFileSource:
        """
        Use as a context manager

        Returns
        -------
        :
            This source
        """
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the file, however the block ended"""
        self.close()
