"""
Corrected aux links: which aux dataset a person says goes with some data

A link is a linker's answer (see [esmporium.requirements.aux_linking][]), and a rule
can be wrong for a model: NESM3's only `sftlf` is in `lig127k`, the last interglacial,
whose land-sea mask is not today's. An [AuxFix][(m).AuxFix] states the answer
instead, and [find_aux_by_id][esmporium.db.find_aux_by_id] applies it before any
linker, recording the link as [AuxLinkSource.FIX][esmporium.db.schema.AuxLinkSource]
with the fix's `why` as its basis.
"""

from __future__ import annotations

from dataclasses import dataclass

from esmporium.datasets import bare_version
from esmporium.requirements import DatasetRef


@dataclass(frozen=True)
class AuxFix:
    """
    Use this aux version for every data dataset a ref matches, for one aux variable

    For example:

    ```python
    AuxFix(
        data=DatasetRef(model="NESM3", grid_label="gn"),
        variable="sftlf",
        aux=DatasetRef(id=9312),
        aux_version="20190812",
        why="lig127k's land mask differs; piControl's sftlf from the modelling centre",
    )
    ```

    Unlike a version pin's ref, `data` may match many datasets (a whole model), since
    a fix is usually "every run of this model". `aux` must match exactly one.
    """

    data: DatasetRef
    """The data datasets this applies to; every version of each"""

    variable: str
    """The aux variable"""

    aux: DatasetRef
    """The aux dataset to link, which must name exactly one"""

    aux_version: str
    """Its version, with or without a leading `v`"""

    why: str
    """Why this aux, written for whoever reviews the fix later. Required."""

    def __post_init__(self) -> None:
        """
        Store the version without a `v`, and refuse a fix which does not say why

        Raises
        ------
        ValueError
            `why` is empty
        """
        if not self.why.strip():
            msg = "An AuxFix has to say why."
            raise ValueError(msg)

        object.__setattr__(self, "aux_version", bare_version(self.aux_version))


AUX_FIXES: tuple[AuxFix, ...] = ()
"""
The aux corrections we have: none yet

Built up from cases met and checked, as [PARENT_FIXES][esmporium.fixes.PARENT_FIXES]
is. Pass it, or your own, as `find_aux_by_id(..., fixes=...)`.
"""
