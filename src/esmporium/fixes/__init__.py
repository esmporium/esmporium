"""
Corrected metadata, for the cases where what was published is wrong

Some of what ESGF publishes is simply incorrect, and no amount of care in reading it
helps. This is where a correction goes instead.

Kept as its own package rather than inside [esmporium.db][] because a fix is a
statement about the *data*, not about our database -- and because the intention is that
these can eventually be shared, which means they have to be a thing in their own right
rather than an implementation detail of how we happen to store facts.

Two kinds of fix:

- **parents**, correcting a simulation whose published parent is wrong or missing. See
  [esmporium.fixes.parents][]. And which *release* of the parent a child's link uses,
  which nothing published says. See [esmporium.fixes.parent_versions][].
- **aux**, which aux dataset goes with some data where the linker's rule is wrong for
  it. See [esmporium.fixes.aux][].
- **siblings**, choosing which simulation a run is compared with where nothing
  published says, e.g. which of two piClim-control runs an ERF uses. Defined in
  [esmporium.requirements.sibling_fixes][], beside the rules they override, because
  `esmporium.requirements` may not import from here (this package reaches
  [esmporium.db][]), and re-exported here so that every fix is found in one place.
"""

from esmporium.fixes.aux import AUX_FIXES, AuxFix
from esmporium.fixes.parent_versions import PARENT_VERSION_FIXES, ParentVersionFix
from esmporium.fixes.parents import (
    PARENT_FIXES,
    ParentFix,
    ParentFixes,
    no_parent_fixes,
    parent_fixes_from_mapping,
)
from esmporium.requirements.sibling_fixes import (
    SiblingFix,
    SiblingFixes,
    SiblingFixKey,
    no_sibling_fixes,
    sibling_fixes_from_mapping,
)

__all__ = [
    "AUX_FIXES",
    "PARENT_FIXES",
    "PARENT_VERSION_FIXES",
    "AuxFix",
    "ParentFix",
    "ParentFixes",
    "ParentVersionFix",
    "SiblingFix",
    "SiblingFixKey",
    "SiblingFixes",
    "no_parent_fixes",
    "no_sibling_fixes",
    "parent_fixes_from_mapping",
    "sibling_fixes_from_mapping",
]
