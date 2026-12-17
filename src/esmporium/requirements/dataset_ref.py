"""
Naming one dataset, whatever its version: `DatasetRef`, and pinning its version

A dataset is named by **our own database ID**, never by ESGF's `id_project_specific`,
which comes from ESGF and is not something we control or check. An ID is unreadable,
so a [DatasetRef][(m).DatasetRef] takes the ID, filters on the
[Dataset][esmporium.db.schema.Dataset] table's columns, or both:

```text
  DatasetRef(id=4821)                          the ID decides
  DatasetRef(model=..., experiment=..., ...)   the filters must match exactly one
                                               dataset, else an error naming 0 or all
  DatasetRef(id=4821, model=..., ...)          the ID decides, the filters double-check
```

The cost of using IDs, accepted: an ID only means something in the database that
issued it. A requirement holding refs cannot be solved against another database (it
fails loudly, through the double-check) and hashes differently in each.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from esmporium.datasets import DATASET_FACET_COLUMNS, bare_version
from esmporium.formatting import readable_list


class DatasetRef(BaseModel):
    """
    One dataset, named by our database ID, by its columns, or by both

    Resolved by [Catalogue.resolve][esmporium.requirements.Catalogue.resolve]:

    - **ID only**: that dataset; no such dataset is an error.
    - **filters only**: they must match exactly one dataset; none or several is an
      error naming what matched.
    - **both**: the ID decides and every filter must agree with it, else an error
      ("4821 is CanESM5, not ACCESS-ESM1-5").

    Filters are the [Dataset][esmporium.db.schema.Dataset] table's columns. A
    `Dataset` row is already one variable, so a ref never names a CMIP5 bundle.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int | None = None
    """Our database ID of the dataset, i.e. [Dataset.id][esmporium.db.schema.Dataset]"""

    project: str | None = None
    model: str | None = None
    institution: str | None = None
    experiment: str | None = None
    variant_label: str | None = None
    variable: str | None = None
    reporting_interval: str | None = None
    grid_label: str | None = None
    processing_id: str | None = None

    @model_validator(mode="after")
    def _names_something(self) -> DatasetRef:
        if self.id is None and not self.filters():
            msg = "A DatasetRef needs an `id`, filters on the Dataset columns, or both."
            raise ValueError(msg)

        return self

    def filters(self) -> dict[str, str]:
        """
        Get the filters this ref states

        Returns
        -------
        :
            Column name -> value, for every column stated
        """
        return {
            name: value
            for name in DATASET_FACET_COLUMNS
            if (value := getattr(self, name)) is not None
        }

    def describe(self) -> str:
        """
        Describe the ref for a message

        Returns
        -------
        :
            e.g. `#4821 (model=ACCESS-ESM1-5, experiment=piControl)`
        """
        stated = ", ".join(f"{name}={value}" for name, value in self.filters().items())
        if self.id is None:
            return f"({stated})"

        return f"#{self.id} ({stated})" if stated else f"#{self.id}"


class DatasetRefNotFoundError(LookupError):
    """
    Raised when a [DatasetRef][(m).DatasetRef] names no dataset, or several
    """

    def __init__(self, ref: DatasetRef, matches: Iterable[int]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        ref
            The ref

        matches
            The IDs of the datasets it matched, none or several
        """
        self.ref = ref
        self.matches = tuple(sorted(matches))
        found = (
            "no dataset"
            if not self.matches
            else f"{len(self.matches)} datasets ("
            + readable_list([f"#{each}" for each in self.matches], quote=False)
            + ")"
        )
        super().__init__(
            f"{ref.describe()} has to name exactly one dataset, and matches {found}."
            + (" Add filters, or give its `id`." if self.matches else "")
        )


class DatasetRefMismatchError(LookupError):
    """
    Raised when a [DatasetRef][(m).DatasetRef]'s ID names a dataset its filters do not
    """

    def __init__(self, ref: DatasetRef, differences: Mapping[str, Any]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        ref
            The ref

        differences
            Column -> what the dataset with that ID actually has
        """
        self.ref = ref
        self.differences = dict(differences)
        said = "; ".join(
            f"{name} is {actual!r}, not {getattr(ref, name)!r}"
            for name, actual in self.differences.items()
        )
        super().__init__(
            f"Dataset #{ref.id}: {said}. An ID only means something in the database "
            "which issued it, so this ref was probably written against another one."
        )


def resolve_against(
    ref: DatasetRef, datasets: Mapping[int, Mapping[str, str | None]]
) -> int:
    """
    Resolve a ref against some datasets' columns

    The one rule both catalogues apply, so they agree.

    Parameters
    ----------
    ref
        The ref

    datasets
        Dataset ID -> its columns

    Returns
    -------
    :
        The ID of the one dataset `ref` names

    Raises
    ------
    DatasetRefNotFoundError
        It names no dataset, or (by filters alone) several

    DatasetRefMismatchError
        Its ID names a dataset its filters do not
    """
    filters = ref.filters()
    if ref.id is not None:
        columns = datasets.get(ref.id)
        if columns is None:
            raise DatasetRefNotFoundError(ref, ())

        differences = {
            name: columns.get(name)
            for name, value in filters.items()
            if columns.get(name) != value
        }
        if differences:
            raise DatasetRefMismatchError(ref, differences)

        return ref.id

    matches = [
        dataset_id
        for dataset_id, columns in datasets.items()
        if all(columns.get(name) == value for name, value in filters.items())
    ]
    if len(matches) != 1:
        raise DatasetRefNotFoundError(ref, matches)

    return matches[0]


class VersionPin(BaseModel):
    """
    Use this version of this dataset

    For example
    `VersionPin(DatasetRef(id=4821, model="ACCESS-ESM1-5"), "20191112")`.

    The version is accepted with or without the DRS's leading `v` and stored without
    it. This is a known trap: directory paths write `v20191112`, the search indexes
    write `20191112`, and Solr finds nothing for `version=v20191112`. Both spellings
    are accepted so that it never bites.

    A pin is a filter, not a preference: a pinned dataset whose pinned version is not
    held, or is retracted (unless the requirement allows retracted data), is not found
    at all, and the solve says why. Pins apply to every dataset a requirement's own
    queries find (its leaves and their siblings), never to parents, whose version is
    the one their link records, and never to aux datasets, whose version is the one
    their link records too.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    dataset: DatasetRef
    """The dataset pinned"""

    version: str
    """Its version, stored without a leading `v`"""

    def __init__(
        self, dataset: DatasetRef | None = None, version: str | None = None, **data: Any
    ) -> None:
        """
        Initialise, positionally or by name

        Parameters
        ----------
        dataset
            The dataset pinned

        version
            Its version, with or without a leading `v`

        **data
            The same fields by name, as a stored requirement reloads them
        """
        if dataset is not None:
            data["dataset"] = dataset
        if version is not None:
            data["version"] = version
        super().__init__(**data)

    @field_validator("version")
    @classmethod
    def _without_v(cls, value: str) -> str:
        bare = bare_version(value.strip())
        if not bare:
            msg = "A pinned version cannot be empty."
            raise ValueError(msg)

        return bare
