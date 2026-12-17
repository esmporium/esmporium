"""
Version strings: how they are written, and which is newest

ESGF writes a version as a publication date, `20191112`, and the directory layout (the
DRS) writes the same version with a `v`, `v20191112`. The search indexes store it
without the `v`, and Solr finds nothing for `version=v20191112`, so it is stored and
compared here without one.

"Newest" cannot simply be the largest string. CMIP5 replicas carry inconsistent
version strings across nodes: CEDA labels some versions `1`, `2` and `4` where NCI
uses dates for the same data, and as text `"4"` sorts above `"20120727"`. Measured
2026-12-17: of 347 CMIP5 `tas` `Amon` datasets (historical and rcp85), 35 carry both
kinds. So a date ranks above anything else, then each kind is ordered newest first.
"""

from __future__ import annotations

DATE_VERSION_LENGTH = 8
"""How many digits a version written as a date has, e.g. `20191112`"""


def bare_version(version: str) -> str:
    """
    Get a version string as stored, without the DRS's leading `v`

    Parameters
    ----------
    version
        The version, with or without a `v`

    Returns
    -------
    :
        The version without it

    Examples
    --------
    >>> bare_version("v20191112")
    '20191112'
    >>> bare_version("20191112")
    '20191112'
    """
    if version.startswith("v") and version[1:].isdigit():
        return version[1:]

    return version


def newest_first(version: str) -> tuple[int, int, tuple[int, ...]]:
    """
    Get a sort key which puts the newest version first

    Sorting ascending by this key gives, in order: dates (8 digits), newest first;
    then other numbers (CMIP5's `1`, `2`, `4`), largest first; then anything else,
    in reverse text order.

    Parameters
    ----------
    version
        The version, with or without a `v`

    Returns
    -------
    :
        The key

    Examples
    --------
    >>> sorted(["4", "20120115", "1", "20120727"], key=newest_first)
    ['20120727', '20120115', '4', '1']
    """
    bare = bare_version(version)
    if bare.isdigit() and len(bare) == DATE_VERSION_LENGTH:
        return (0, -int(bare), ())

    if bare.isdigit():
        return (1, -int(bare), ())

    # Reverse text order: each character negated, and a sentinel so that a longer
    # string comes before its own prefix, as it would in a descending sort.
    return (2, 0, (*(-ord(character) for character in bare), 1))
