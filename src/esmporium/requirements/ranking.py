"""
Rankers: which of several candidates is better, in an order the user writes

There are two choices in a solve, made in two places, and a ranking can apply to
either:

```text
  version_rank   in `find`, per dataset   which VERSION of each dataset
                                          default (NewestVersion(),)
  rank           in `solve`, per role     which DATASET fills the role
                                          default ()
```

A ranker gives each candidate a number, lower being better, and **never drops one**:
an unlisted value ranks after every listed one. Refusing is what filters and queries
are for. Rankers in a tuple are applied in order, each narrowing to its best, so the
first is what matters most.

**Nothing is added to break a tie.** Whatever is still tied after every ranker is
reported as ambiguous, never quietly picked: in `rank` by
[Cardinality.ONE][esmporium.requirements.Cardinality], in `version_rank` by naming the
versions left. `version_rank=()` therefore means "never choose a version for me".

A ranker is a pydantic model stored with its import path, the way a
[Constraint][esmporium.requirements.Constraint] is, so a user's own ranker is a class
in their own package. One risk is accepted rather than solved: a requirement's hash
covers a ranker's import path and fields, never its code, so editing a ranker's code
changes answers under the same hash. The same is true of a user-defined constraint.
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Annotated, Any, Protocol, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    PlainSerializer,
    PlainValidator,
    field_validator,
)

from esmporium.datasets import newest_first
from esmporium.formatting import readable_list
from esmporium.requirements.facet_checks import (
    UnrankableFacetError,
    check_project_facets_are_shared,
    unanswerable_facets,
)

if TYPE_CHECKING:
    from esmporium.requirements.catalogue import CatalogueEntry

RANKER_TYPE_KEY = "type"
"""Key under which a stored ranker carries the class to rebuild it as"""


class Ranker(Protocol):
    """
    Orders candidates: which is better, without ever refusing one

    The extension point for ranking. Implement `rank` and `describe` and make it a
    pydantic model so that a requirement using it can be stored. Optionally give it a
    `facets_read` attribute naming the facets it reads, so a solve loads them.

    Examples
    --------
    >>> from pydantic import BaseModel, ConfigDict
    >>> class PreferInstitution(BaseModel):
    ...     model_config = ConfigDict(frozen=True)
    ...     institution: str
    ...
    ...     def rank(self, candidates):
    ...         return [
    ...             0 if each.institution == self.institution else 1
    ...             for each in candidates
    ...         ]
    ...
    ...     def describe(self):
    ...         return f"institution {self.institution} first"
    """

    def rank(self, candidates: Sequence[CatalogueEntry]) -> Sequence[int]:
        """
        Rank candidates

        Parameters
        ----------
        candidates
            The candidates, at least two

        Returns
        -------
        :
            One number per candidate, in the same order; lower is better
        """
        ...

    def describe(self) -> str:
        """
        Say what this ranks by, for a message

        Required, so that "ranking by X did not narrow this to one" can name a ranker
        the solver knows nothing about.

        Returns
        -------
        :
            e.g. `grid_label: gn, then gr`
        """
        ...


class NotARankerError(TypeError):
    """
    Raised when something which is not a ranker is given as one
    """

    def __init__(self, value: object, path: str | None = None) -> None:
        """
        Initialise the error

        Parameters
        ----------
        value
            What was given

        path
            The stored import path it was loaded from, if it was
        """
        self.value = value
        self.path = path
        where = f" (stored as {path!r})" if path else ""
        if isinstance(value, Mapping) and not path:
            super().__init__(
                f"{value!r} is not a ranker. `rank` takes rankers only, e.g. "
                '`rank=(FacetRank("grid_label", ("gn", "gr")),)`: the `prefer={...}` '
                "dictionary is gone, because the order of the rankers is part of the "
                "requirement."
            )
            return

        super().__init__(
            f"{value!r}{where} is not a ranker: a ranker has a `rank(candidates)` "
            "method and a `describe()` method, and this has not both."
        )


class NotSerialisableRankerError(TypeError):
    """
    Raised when a ranker cannot be written down, so its requirement cannot be stored
    """

    def __init__(self, ranker: object) -> None:
        """
        Initialise the error

        Parameters
        ----------
        ranker
            The ranker
        """
        self.ranker = ranker
        super().__init__(
            f"{type(ranker).__qualname__} is not a pydantic model, so a requirement "
            "using it cannot be written down. Make it a `pydantic.BaseModel` whose "
            "fields are what it ranks by."
        )


class UnresolvableRankerError(TypeError):
    """
    Raised when a stored ranker names a class which cannot be found
    """

    def __init__(self, path: str, cause: Exception) -> None:
        """
        Initialise the error

        Parameters
        ----------
        path
            The stored `"module:QualName"`

        cause
            What went wrong importing or looking it up
        """
        self.path = path
        self.cause = cause
        super().__init__(
            f"Cannot load the ranker stored as {path!r}: {cause}. Put the class back "
            "where it was, or rebuild the requirement and store it again."
        )


def acts_as_ranker(value: object) -> bool:
    """
    Determine whether something can rank and describe itself

    Parameters
    ----------
    value
        The candidate ranker

    Returns
    -------
    :
        `True` if it is an instance with callable `rank` and `describe`
    """
    return (
        not isinstance(value, type)
        and callable(getattr(value, "rank", None))
        and callable(getattr(value, "describe", None))
    )


def facets_ranked_on(rankers: Sequence[Ranker]) -> frozenset[str]:
    """
    Get the facets some rankers read

    Parameters
    ----------
    rankers
        The rankers

    Returns
    -------
    :
        Every name in each ranker's `facets_read`, where it has one
    """
    named: set[str] = set()
    for ranker in rankers:
        named |= set(getattr(ranker, "facets_read", frozenset()))

    return frozenset(named)


def best_by(
    rankers: Sequence[Ranker], candidates: Sequence[CatalogueEntry]
) -> list[CatalogueEntry]:
    """
    Narrow candidates by each ranker in turn, keeping the best

    Parameters
    ----------
    rankers
        The rankers, most important first

    candidates
        The candidates

    Returns
    -------
    :
        The candidates tied best after every ranker, in the order given; all of
        them when there are no rankers
    """
    remaining = list(candidates)
    for ranker in rankers:
        if len(remaining) < 2:  # noqa: PLR2004 - one or none needs no ranking
            break

        ranks = list(ranker.rank(remaining))
        best = min(ranks)
        remaining = [
            candidate
            for candidate, rank in zip(remaining, ranks, strict=True)
            if rank == best
        ]

    return remaining


class FacetRank(BaseModel):
    """
    Rank candidates by one facet's value, in a given order

    For example `FacetRank("grid_label", ("gn", "gr"))`: `gn` first, then `gr`, then
    anything else. An unlisted value ranks after every listed one rather than being
    dropped.

    With `other_terms=True` the facet is named as a search document names it and is
    never checked, the escape hatch for a facet we do not model: a name no candidate
    records ranks them all equally, narrowing nothing.

    Without it, the facet must be one we model (checked when the requirement is built)
    and some candidate must record it, else
    [UnrankableFacetError][esmporium.requirements.UnrankableFacetError]; and a
    project-specific facet only some candidates record raises
    [MixedProjectFacetError][esmporium.requirements.MixedProjectFacetError], because it
    would quietly rank every dataset of the other projects last.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    facet: str
    """The facet"""

    order: tuple[str, ...]
    """Its values, best first"""

    other_terms: bool = False
    """Whether `facet` is named as a search document names it, unchecked"""

    def __init__(
        self,
        facet: str | None = None,
        order: Sequence[str] | None = None,
        **data: Any,
    ) -> None:
        """
        Initialise, positionally or by name

        Parameters
        ----------
        facet
            The facet

        order
            Its values, best first

        **data
            The same by name, and `other_terms`
        """
        if facet is not None:
            data["facet"] = facet
        if order is not None:
            data["order"] = tuple(order)
        super().__init__(**data)

    @field_validator("order")
    @classmethod
    def _something_to_rank_by(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value:
            msg = "A FacetRank needs at least one value to rank first."
            raise ValueError(msg)

        return value

    @property
    def facets_read(self) -> frozenset[str]:
        """The facet this reads"""
        return frozenset({self.facet})

    def rank(self, candidates: Sequence[CatalogueEntry]) -> list[int]:
        """
        Rank candidates by their value of the facet

        Parameters
        ----------
        candidates
            The candidates

        Returns
        -------
        :
            The position of each one's value in `order`, or `len(order)` when it is
            not listed

        Raises
        ------
        UnrankableFacetError
            No candidate records a modelled facet

        MixedProjectFacetError
            Only some candidates record a project-specific facet
        """
        if not self.other_terms:
            unrankable = unanswerable_facets([self.facet], candidates)
            if unrankable:
                raise UnrankableFacetError(
                    unrankable, "the tied candidates", len(candidates)
                )
            check_project_facets_are_shared([self.facet], candidates, "rank")

        return [
            self.order.index(value)
            if (value := candidate.facet(self.facet)) in self.order
            else len(self.order)
            for candidate in candidates
        ]

    def describe(self) -> str:
        """
        Say what this ranks by

        Returns
        -------
        :
            e.g. `grid_label: 'gn', then 'gr'`
        """
        order = readable_list(list(self.order)).replace(" and ", ", then ")
        hatch = " (as search documents name it)" if self.other_terms else ""
        return f"{self.facet}{hatch}: {order}"


class NewestVersion(BaseModel):
    """
    Rank versions newest first: dates before anything else, then newest

    By [newest_first][esmporium.datasets.newest_first], so a CMIP5 date beats CEDA's
    short `4`. The default `version_rank`, on its own.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    def rank(self, candidates: Sequence[CatalogueEntry]) -> list[int]:
        """
        Rank candidates by version

        Parameters
        ----------
        candidates
            The candidates

        Returns
        -------
        :
            0 for the newest version, 1 for the next, ...; two candidates with one
            version string tie
        """
        keys = sorted({newest_first(each.version) for each in candidates})
        return [keys.index(newest_first(each.version)) for each in candidates]

    def describe(self) -> str:
        """Say what this ranks by"""
        return "newest version first"


class LatestFirst(BaseModel):
    """
    Rank versions ESGF flags `latest` before those it does not

    Replaces the old "latest and not retracted" filter as a preference: a dataset
    whose only live version is not flagged latest is still found.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    def rank(self, candidates: Sequence[CatalogueEntry]) -> list[int]:
        """
        Rank candidates by ESGF's `latest` flag

        Parameters
        ----------
        candidates
            The candidates

        Returns
        -------
        :
            0 for a version flagged latest, 1 for one which is not
        """
        return [0 if each.is_latest else 1 for each in candidates]

    def describe(self) -> str:
        """Say what this ranks by"""
        return "versions ESGF flags latest first"


DEFAULT_VERSION_RANK: tuple[Ranker, ...] = (NewestVersion(),)
"""The default `version_rank`: newest version first, which never ties"""


def describe_rankers(rankers: Sequence[Ranker]) -> str:
    """
    Describe some rankers for a message

    Parameters
    ----------
    rankers
        The rankers

    Returns
    -------
    :
        Each one's description, in order, or `"nothing"` for none
    """
    if not rankers:
        return "nothing"

    return "; then ".join(ranker.describe() for ranker in rankers)


def _resolve(path: str) -> object:
    module_name, _, qualname = path.partition(":")
    try:
        target: Any = importlib.import_module(module_name)
        for attribute in qualname.split("."):
            target = getattr(target, attribute)
    except (ImportError, AttributeError) as exc:
        raise UnresolvableRankerError(path, exc) from exc

    return target


def _load_ranker(value: object) -> Ranker:
    if acts_as_ranker(value):
        return cast("Ranker", value)

    if isinstance(value, Mapping) and RANKER_TYPE_KEY in value:
        stored = cast("Mapping[str, Any]", value)
        path = str(stored[RANKER_TYPE_KEY])
        target = _resolve(path)
        if not isinstance(target, type) or not issubclass(target, BaseModel):
            raise NotARankerError(target, path)

        loaded: object = target.model_validate(
            {k: v for k, v in stored.items() if k != RANKER_TYPE_KEY}
        )
        if not acts_as_ranker(loaded):
            raise NotARankerError(loaded, path)

        return cast("Ranker", loaded)

    raise NotARankerError(value)


def validate_rankers(value: object) -> tuple[Any, ...]:
    """
    Get a tuple of rankers from rankers or their stored forms

    Duck-typed: anything with `rank` and `describe` is accepted, so aux rankers, whose
    `rank` takes the data version as well, are stored the same way.

    Parameters
    ----------
    value
        A sequence of rankers, or of their stored forms

    Returns
    -------
    :
        The rankers

    Raises
    ------
    NotARankerError
        `value` is not a sequence, or one of its entries is not a ranker
    """
    if not isinstance(value, (list, tuple)):
        raise NotARankerError(value)

    return tuple(_load_ranker(each) for each in value)


def serialise_rankers(value: tuple[Any, ...]) -> list[dict[str, Any]]:
    """
    Write rankers down, each with the class to rebuild it as

    Parameters
    ----------
    value
        The rankers

    Returns
    -------
    :
        One mapping per ranker: its fields, plus [RANKER_TYPE_KEY][(m).RANKER_TYPE_KEY]

    Raises
    ------
    NotSerialisableRankerError
        One of them is not a pydantic model
    """
    written = []
    for ranker in value:
        if not isinstance(ranker, BaseModel):
            raise NotSerialisableRankerError(ranker)

        cls = type(ranker)
        written.append(
            {
                RANKER_TYPE_KEY: f"{cls.__module__}:{cls.__qualname__}",
                **ranker.model_dump(mode="json"),
            }
        )

    return written


Rankers = Annotated[
    tuple[Ranker, ...],
    PlainValidator(validate_rankers),
    PlainSerializer(serialise_rankers),
]
"""
Field type for holding rankers on a pydantic model

Stored as `[{"type": "module:QualName", ...fields}]`, as
[Constraints][esmporium.requirements.constraints.Constraints] are, so the order, the
classes and their fields are all part of a requirement's hash. Loading imports the
module the stored text names, so only load requirements you trust.
"""
