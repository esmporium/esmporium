"""
Corrected parent versions: which release of the parent a child's link uses

A parent's *version* is not a fact about the data, it is a choice we made: no CMIP
vocabulary records a parent version, only the parent run. It is chosen once, in the
database, when [find_parents_by_id][esmporium.db.find_parents_by_id] records the link,
by [choose_parent_version][esmporium.db.choose_parent_version]. A requirement's
version pins never reach parents.

So the one way to change it is a fix, here, the same path every other correction to
parent information takes: a [ParentVersionFix][(m).ParentVersionFix] names a child
version and the parent version it should use, and `find_parents_by_id` consults it
before its rule.
"""

from __future__ import annotations

from dataclasses import dataclass

from esmporium.datasets import bare_version
from esmporium.requirements import DatasetRef


@dataclass(frozen=True)
class ParentVersionFix:
    """
    Use this release of the parent for this version of the child

    For example, every child `v20190406` of UKESM1-0-LL historical `tas` uses its
    piControl's `v20200630`:

    ```python
    ParentVersionFix(
        child=DatasetRef(model="UKESM1-0-LL", experiment="historical", variable="tas"),
        child_version="20190406",
        parent_version="20200630",
        why="v20200828 changed the ocean grid's metadata; the analysis used v20200630",
    )
    ```

    Applied by [find_parents_by_id][esmporium.db.find_parents_by_id] (its
    `parent_version_fixes`) when a link is recorded, and recorded on the link as
    [FIXED][esmporium.db.schema.ParentVersionChoice.FIXED]. Changing a link already
    recorded needs the walk run again for that child.
    """

    child: DatasetRef
    """The child dataset, which must name exactly one"""

    child_version: str
    """The child's version this applies to, with or without a leading `v`"""

    parent_version: str
    """The release of the parent to use, with or without a leading `v`"""

    why: str
    """Why this release, written for whoever reviews the fix later. Required."""

    def __post_init__(self) -> None:
        """
        Store both versions without a `v`, and refuse a fix which does not say why

        Raises
        ------
        ValueError
            `why` is empty
        """
        if not self.why.strip():
            msg = "A ParentVersionFix has to say why."
            raise ValueError(msg)

        object.__setattr__(self, "child_version", bare_version(self.child_version))
        object.__setattr__(self, "parent_version", bare_version(self.parent_version))


PARENT_VERSION_FIXES: tuple[ParentVersionFix, ...] = ()
"""
The parent-version corrections we have: none yet

Built up from cases met and checked, as [PARENT_FIXES][esmporium.fixes.PARENT_FIXES]
is. Pass it, or your own, as `find_parents_by_id(..., parent_version_fixes=...)`.
"""
