"""
Aux linkers: which aux dataset version goes with a data version

A global mean needs each cell's area (`areacella`), and a land or sea variable needs
the land or sea fraction (`sftlf`, `sftof`). These are published as their own datasets,
at very different granularities: per experiment and variant, per experiment, once per
model (UKESM1-0-LL publishes `sftlf` for piControl only), and with no realisation at
all in CMIP5 (`r0i0p0`). File headers name the aux *variable* and never the dataset.

So which aux version goes with a data version is a rule's answer, recorded once, in
the database, by [find_aux_by_id][esmporium.db.find_aux_by_id]: a **linker** is handed
one data version and every candidate aux version a narrow search found (same project,
model, grid label and aux variable), and says which one to link, if any. A requirement
only reads the link.

```text
  SameRun()        accepts: same model, grid, experiment, variant
                   (CMIP5: same model, grid, experiment, physics index; fx is r0i0pN)
  SameModelGrid()  accepts: same model and grid label     ← the default
                   ranked by default: closest run, then fx, then newest version
  both:  rank=()  → 1 accepted: linked   2+ accepted: AMBIGUOUS
         rank=(…) → ranked, linked if one is best, AMBIGUOUS if still tied
```

`SameRun` ranks nothing unless given a ranking. `SameModelGrid` ranks by
[CLOSEST_FIRST][(m).CLOSEST_FIRST], then [FIXED_FIRST][(m).FIXED_FIRST], then
[NEWEST_VERSION][(m).NEWEST_VERSION] unless given another; pass `rank=()` to rank
nothing.

Linkers and their rankers are pydantic models, stored by import path, so a user's own
is a class in their own package; as for [Ranker][esmporium.requirements.Ranker], editing
its code changes answers without changing what is stored.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated, Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, PlainValidator

from esmporium.datasets import newest_first
from esmporium.formatting import readable_list
from esmporium.requirements.catalogue import dataset_key
from esmporium.requirements.ranking import (
    RANKER_TYPE_KEY,
    serialise_rankers,
    validate_rankers,
)
from esmporium.requirements.sibling_matching import (
    physics_index_cmip5,
    physics_index_cmip6,
    physics_index_cmip7,
)

if TYPE_CHECKING:
    from esmporium.requirements.catalogue import CatalogueEntry


@dataclass(frozen=True)
class FindAuxInput:
    """
    One data version whose aux dataset is wanted, for one aux variable

    What [find_aux_by_id][esmporium.db.find_aux_by_id] takes, and what a solve which
    needs a link nobody has recorded hands back.
    """

    dataset_version_id: int
    """The data version's [DatasetVersion][esmporium.db.schema.DatasetVersion] id"""

    aux_variable: str
    """The aux variable, e.g. `sftlf`"""


@dataclass(frozen=True)
class AuxLinkDecision:
    """
    What a linker decided for one data version
    """

    chosen: CatalogueEntry | None
    """The aux version to link, or `None`"""

    accepted: int
    """How many candidates the linker accepted, before ranking"""

    tied: tuple[CatalogueEntry, ...]
    """The candidates still tied after ranking, when nothing was chosen from several"""

    basis: str
    """Why, in words, for an explanation"""


class AuxRanker(Protocol):
    """
    Orders aux candidates for one data version: which is better

    Like a [Ranker][esmporium.requirements.Ranker], but handed the data version as
    well, because "closest" means closest *to it*. Lower is better, and a candidate is
    never dropped.
    """

    def rank(
        self, data: CatalogueEntry, candidates: Sequence[CatalogueEntry]
    ) -> Sequence[int]:
        """
        Rank candidates

        Parameters
        ----------
        data
            The data version the aux is for

        candidates
            The candidates, at least two

        Returns
        -------
        :
            One number per candidate; lower is better
        """
        ...

    def describe(self) -> str:
        """Say what this ranks by, for a message"""
        ...


AuxRankers = Annotated[
    tuple[AuxRanker, ...],
    PlainValidator(validate_rankers),
    PlainSerializer(serialise_rankers),
]
"""Field type for a linker's rankers, stored as rankers are"""


class AuxLinker(Protocol):
    """
    Decides which aux version, if any, goes with one data version

    Implement `link` and `describe`, and make it a pydantic model so the link can say
    which linker made it.
    """

    def link(
        self, data: CatalogueEntry, candidates: Sequence[CatalogueEntry]
    ) -> AuxLinkDecision:
        """
        Decide

        Parameters
        ----------
        data
            The data version

        candidates
            Every aux version the narrow search found: same project, model, grid label
            and aux variable; any experiment, variant, frequency or version (not
            retracted)

        Returns
        -------
        :
            One candidate and why, or none and why
        """
        ...

    def describe(self) -> str:
        """Say what this links by, recorded on the link for explanations"""
        ...


PHYSICS_INDEX_BY_PROJECT: Mapping[str, Callable[[str], str | None]] = {
    "CMIP5": physics_index_cmip5,
    "CMIP6": physics_index_cmip6,
    "CMIP7": physics_index_cmip7,
}
"""How to read the physics index out of a variant label, per project"""


def physics_index(entry: CatalogueEntry) -> str | None:
    """
    Get an entry's physics index, where its project's variant labels say

    Parameters
    ----------
    entry
        The entry

    Returns
    -------
    :
        e.g. `"p1"`, or `None` where the project is not one we read, or the label is
        not of its form
    """
    reader = PHYSICS_INDEX_BY_PROJECT.get(entry.project)
    if reader is None or entry.variant_label is None:
        return None

    return reader(entry.variant_label)


def same_run(data: CatalogueEntry, aux: CatalogueEntry) -> bool:
    """
    Determine whether an aux dataset is from the data's own run

    Same model, grid label and experiment, and the same variant -- except in CMIP5,
    whose fixed fields have no realisation (`r0i0p1`), where the physics index stands
    for the run.

    Parameters
    ----------
    data
        The data version

    aux
        The candidate

    Returns
    -------
    :
        `True` if `aux` is from `data`'s run
    """
    if not same_model_grid(data, aux) or data.experiment != aux.experiment:
        return False

    if data.project == "CMIP5":
        index = physics_index(data)
        return index is not None and index == physics_index(aux)

    return data.variant_label == aux.variant_label


def same_model_grid(data: CatalogueEntry, aux: CatalogueEntry) -> bool:
    """
    Determine whether an aux dataset is of the data's model and grid

    Parameters
    ----------
    data
        The data version

    aux
        The candidate

    Returns
    -------
    :
        `True` if the two share project, model and grid label (CMIP5 has no grid
        label, so there it is project and model)
    """
    return (
        data.project == aux.project
        and data.model == aux.model
        and data.grid_label == aux.grid_label
    )


def stored_form(linker: object) -> str:
    """
    Get the JSON a linker is recorded as: its import path and fields

    Parameters
    ----------
    linker
        The linker

    Returns
    -------
    :
        Canonical JSON. A linker which is not a pydantic model is recorded by its
        import path alone, since its fields cannot be written down.
    """
    cls = type(linker)
    fields = linker.model_dump(mode="json") if isinstance(linker, BaseModel) else {}
    return json.dumps(
        {RANKER_TYPE_KEY: f"{cls.__module__}:{cls.__qualname__}", **fields},
        sort_keys=True,
    )


def describe_aux(entry: CatalogueEntry) -> str:
    """
    Describe an aux version for a message

    Returns
    -------
    :
        e.g. `#42 (piControl r1i1p1f1 fx v20190705)`
    """
    return (
        f"#{entry.id} ({entry.experiment} {entry.variant_label} "
        f"{entry.reporting_interval} v{entry.version})"
    )


def _decide(
    linker: AuxLinker,
    accepts: Callable[[CatalogueEntry, CatalogueEntry], bool],
    rankers: Sequence[AuxRanker],
    data: CatalogueEntry,
    candidates: Sequence[CatalogueEntry],
) -> AuxLinkDecision:
    """
    Accept, rank, and link one or report why not: the rule both built-ins share
    """
    name = linker.describe()
    accepted = [each for each in candidates if accepts(data, each)]
    if not accepted:
        return AuxLinkDecision(
            None,
            0,
            (),
            f"{name} accepted none of the {len(candidates)} candidate(s)"
            if candidates
            else f"{name} found no candidate at all",
        )

    remaining = list(accepted)
    for ranker in rankers:
        if len(remaining) < 2:  # noqa: PLR2004 - one or none needs no ranking
            break
        ranks = list(ranker.rank(data, remaining))
        best = min(ranks)
        remaining = [
            each for each, rank in zip(remaining, ranks, strict=True) if rank == best
        ]

    if len(remaining) == 1:
        (chosen,) = remaining
        return AuxLinkDecision(
            chosen,
            len(accepted),
            (),
            f"{name}: {describe_aux(chosen)}"
            + ("" if len(accepted) == 1 else f", best of {len(accepted)} accepted"),
        )

    ranked_by = (
        "; then ".join(ranker.describe() for ranker in rankers)
        if rankers
        else "nothing"
    )
    return AuxLinkDecision(
        None,
        len(accepted),
        tuple(remaining),
        f"{name} accepted {len(accepted)}, and ranking by {ranked_by} left "
        + readable_list([describe_aux(each) for each in remaining], quote=False)
        + " tied; re-link with a ranking which tells them apart, e.g. "
        "`CLOSEST_FIRST` and `NEWEST_VERSION`",
    )


class SameRun(BaseModel):
    """
    Link only an aux dataset from the data's own run

    See [same_run][(m).same_run]. Finds aux for about half of CMIP6 data (measured
    2026-12-17); the rest is linked as `NONE_FOUND`.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    rank: AuxRankers = ()
    """How to break a tie among accepted candidates; none by default, so ties stay"""

    def link(
        self, data: CatalogueEntry, candidates: Sequence[CatalogueEntry]
    ) -> AuxLinkDecision:
        """See [AuxLinker.link][(m).AuxLinker.link]"""
        return _decide(self, same_run, self.rank, data, candidates)

    def describe(self) -> str:
        """Say what this links by"""
        return "SameRun"


class SameModelGrid(BaseModel):
    """
    Link any aux dataset of the data's model and grid label

    Variant, physics index, institution, experiment and frequency may all differ. The
    default linker: one aux version often serves many data versions (UKESM1-0-LL's
    piControl `sftlf` for every experiment). Aux is often published per experiment
    (ACCESS-CM2 publishes `areacella` for 84), so many candidates are usually
    accepted, and the default ranking prefers the data's own run.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    rank: AuxRankers = Field(
        default_factory=lambda: (*CLOSEST_FIRST, *FIXED_FIRST, *NEWEST_VERSION)
    )
    """
    How to break a tie among accepted candidates

    By default the closest run first, then fixed fields, then the newest version. Pass
    `()` to rank nothing, so that every tie is reported as `AMBIGUOUS`.
    """

    def link(
        self, data: CatalogueEntry, candidates: Sequence[CatalogueEntry]
    ) -> AuxLinkDecision:
        """See [AuxLinker.link][(m).AuxLinker.link]"""
        return _decide(self, same_model_grid, self.rank, data, candidates)

    def describe(self) -> str:
        """Say what this links by"""
        return "SameModelGrid"


class Closeness(BaseModel):
    """
    Rank aux by how close its run is to the data's

    0 same experiment and variant, 1 same experiment, 2 same variant, 3 same physics
    index, 4 anything else.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    def rank(
        self, data: CatalogueEntry, candidates: Sequence[CatalogueEntry]
    ) -> list[int]:
        """See [AuxRanker.rank][(m).AuxRanker.rank]"""

        def level(aux: CatalogueEntry) -> int:
            same_experiment = aux.experiment == data.experiment
            same_variant = aux.variant_label == data.variant_label
            if same_experiment and same_variant:
                return 0
            if same_experiment:
                return 1
            if same_variant:
                return 2
            index = physics_index(data)
            if index is not None and index == physics_index(aux):
                return 3
            return 4

        return [level(each) for each in candidates]

    def describe(self) -> str:
        """Say what this ranks by"""
        return (
            "closest run first (experiment and variant, experiment, variant, physics)"
        )


class AuxNewestVersion(BaseModel):
    """
    Rank each aux dataset's newest version before its older ones

    Compares versions within one dataset only: two datasets' newest versions tie.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    def rank(
        self,
        data: CatalogueEntry,
        candidates: Sequence[CatalogueEntry],
    ) -> list[int]:
        """See [AuxRanker.rank][(m).AuxRanker.rank]"""
        newest: dict[int, tuple[int, int, tuple[int, ...]]] = {}
        for each in candidates:
            key = newest_first(each.version)
            dataset = dataset_key(each)
            if dataset not in newest or key < newest[dataset]:
                newest[dataset] = key

        return [
            0 if newest_first(each.version) == newest[dataset_key(each)] else 1
            for each in candidates
        ]

    def describe(self) -> str:
        """Say what this ranks by"""
        return "newest version of each aux dataset first"


class FixedFirst(BaseModel):
    """
    Rank fixed fields (`fx`) before time-varying aux, where a run publishes both
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    def rank(
        self,
        data: CatalogueEntry,
        candidates: Sequence[CatalogueEntry],
    ) -> list[int]:
        """See [AuxRanker.rank][(m).AuxRanker.rank]"""
        return [0 if each.reporting_interval == "fx" else 1 for each in candidates]

    def describe(self) -> str:
        """Say what this ranks by"""
        return "fixed fields first"


CLOSEST_FIRST: tuple[AuxRanker, ...] = (Closeness(),)
"""Same experiment and variant, then same experiment, then variant, then physics"""

NEWEST_VERSION: tuple[AuxRanker, ...] = (AuxNewestVersion(),)
"""Newest of one aux dataset's versions"""

FIXED_FIRST: tuple[AuxRanker, ...] = (FixedFirst(),)
"""Fixed fields before time-varying aux (CMIP7 publishes monthly `areacello`)"""

DEFAULT_AUX_LINKER: Any = SameModelGrid()
"""The linker [find_aux_by_id][esmporium.db.find_aux_by_id] uses unless given one"""
