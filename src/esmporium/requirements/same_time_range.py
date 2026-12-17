"""
SameTimeRange: several datasets have to span the same period

A check comparing the datasets of several roles, side by side, on what is recorded
about each one's time: a Gregory regression uses temperature and radiation together,
so they have to cover the same years. Attach it to the
[Scope][esmporium.requirements.Scope] holding those roles, or to the
[Requirement][esmporium.requirements.Requirement]. Or attach it to a leaf with a
lineage, to compare each dataset with the members of its own lineage: a timeslice ERF
compares each piClim run with its own sibling piClim-control.

Unlike [Covers][esmporium.requirements.Covers] there is no branch point between the
datasets to line them up: they are compared as their ranges stand, so they have to be
on one axis, and two which are not is a fact about the data rather than something to
enrich. See the note above `CoversNeedsATimeAxisError` in
`esmporium.requirements.covers`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from esmporium.datasets import (
    InformationSource,
    TimeAxis,
    TimeRange,
    TimeRangeRecord,
    TimeStep,
    preferred_time_range,
    year_and_month,
)
from esmporium.formatting import readable_list
from esmporium.requirements.catalogue import CatalogueEntry
from esmporium.requirements.constraints import (
    ISSUE_TRACKER_URL,
    ConstraintView,
    Degraded,
    Fail,
    MissingFeature,
    MissingTimeFact,
    NeedsEnrichment,
    Outcome,
    Pass,
)
from esmporium.requirements.recorded_ranges import (
    bounds_were_read,
    is_natural,
    needs_enrichment,
    no_judgeable_range,
    worst_outcome,
)
from esmporium.requirements.relations import LINEAGE_END
from esmporium.requirements.roles import ROLE_SEPARATOR, check_role

if TYPE_CHECKING:
    from esmporium.requirements.catalogue import Catalogue
    from esmporium.requirements.relations import Lineage, Relation

QUESTION = "whether they span the same period"
"""What this check answers, as its messages say it"""


class SameTimeRangeOnALeafError(ValueError):
    """
    Raised when a `SameTimeRange` is on a leaf with no lineage, so nothing to compare
    """

    def __init__(self, role: str) -> None:
        """
        Initialise the error

        Parameters
        ----------
        role
            Role of the leaf
        """
        self.role = role
        super().__init__(
            f"SameTimeRange was attached to the leaf {role!r}, which has no lineage, "
            "so it sees one dataset and there is nothing to compare it with. Attach "
            "it to the `scope` holding the roles to compare, with "
            "`scope(name, node, constraints=[SameTimeRange(...)])`, or to the "
            "requirement. On a leaf it compares the members of the leaf's lineage, "
            'e.g. `SameTimeRange(roles=("self", "control"))`, so the leaf needs one.'
        )


class SameTimeRangeNotInLineageError(ValueError):
    """
    Raised when a `SameTimeRange` on a leaf names something its lineage does not have
    """

    def __init__(self, role: str, missing: Sequence[str], lineage_role: str) -> None:
        """
        Initialise the error

        Parameters
        ----------
        role
            Role of the leaf

        missing
            The names which are not members of the lineage

        lineage_role
            Role the leaf's lineage files its last member under
        """
        self.role = role
        self.missing = tuple(missing)
        self.lineage_role = lineage_role
        super().__init__(
            f"SameTimeRange on the leaf {role!r} names {readable_list(self.missing)}, "
            "which its lineage does not have. On a leaf the roles are the lineage's "
            f"own names: 'self', {lineage_role!r} or {LINEAGE_END!r}, and "
            "'chain.<i>' for a parent in between."
        )


class SameTimeRangeUnknownRolesError(ValueError):
    """
    Raised when a `SameTimeRange` names roles the place it is attached to cannot fill
    """

    def __init__(self, missing: Sequence[str], available: Sequence[str]) -> None:
        """
        Initialise the error

        Parameters
        ----------
        missing
            The roles named which are not there

        available
            The roles which are
        """
        self.missing = tuple(missing)
        self.available = tuple(available)
        super().__init__(
            f"SameTimeRange names {readable_list(self.missing)}, which nothing where "
            f"it is attached fills. The roles there are {readable_list(self.available)}"
            ". Inside a scope, name roles relative to it: `tas`, not `abrupt4x.tas`."
        )


class SameTimeRange(BaseModel):
    """
    The datasets in several roles have to span the same period

    For example `SameTimeRange(roles=("tas", "rsdt", "rlut"))` on a scope requires
    the three datasets inside it to start and end together, and
    `SameTimeRange(roles=("self", "control"))` on a leaf with a lineage requires each
    dataset the leaf chooses to start and end with its own control.

    Three outcomes:

    - every range the same: [Pass][esmporium.requirements.Pass];
    - the ranges overlap but differ: [Degraded][esmporium.requirements.Degraded],
      naming the period they share, which an analysis can trim to;
    - no period is in all of them: [Fail][esmporium.requirements.Fail]. Ranges are
      half-open, so one ending where the next starts shares nothing with it.

    A range with a gap in it fails too, because it is not one period. Datasets on
    different calendars fail, because without a branch point between them there is
    nothing to line them up and the numbers mean different instants.

    A role which is not filled -- inside an `optional` part which was absent, or an
    alternative of an `any_of` which was not used -- is left out of the comparison,
    and the pass says so.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    reads_time_info: ClassVar[bool] = True
    """
    Tells the solver to load what is recorded about time

    See [reads_time_info][esmporium.requirements.reads_time_info].
    """

    roles: tuple[str, ...] = Field(min_length=1)
    """
    The roles whose datasets are compared, relative to where this is attached

    On a scope or the requirement: any role path in view, so a lineage's role works
    too, e.g. `control.tas`. Every dataset filling them is compared, which with
    [Cardinality.ALL][esmporium.requirements.Cardinality] can be several per role,
    so one role on its own is a check that all of its datasets agree.

    On a leaf: the names of members of its lineage, as
    [Lineage.index_of][esmporium.requirements.Lineage.index_of] reads them -- `self`,
    the lineage's role or `end`, and `chain.<i>`. Each dataset the leaf chooses is
    compared with the members of its own lineage, one lineage at a time.
    """

    @field_validator("roles")
    @classmethod
    def _valid_roles(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for path in value:
            # A lineage's own words, which nobody may take as a role and which are
            # exactly what a check on a leaf names.
            if _is_lineage_word(path):
                continue

            for part in path.split(ROLE_SEPARATOR):
                check_role(part)

        repeated = sorted({path for path in value if value.count(path) > 1})
        if repeated:
            msg = f"SameTimeRange names {readable_list(repeated)} more than once."
            raise ValueError(msg)

        return value

    def check_lineage(self, role: str, lineage: Relation | None) -> None:
        """
        Refuse a leaf with no lineage, and names its lineage does not have

        Returns nothing: this is here to raise. See
        [ChecksItsLineage][esmporium.requirements.ChecksItsLineage].

        Parameters
        ----------
        role
            Role of the leaf, named in the error

        lineage
            The leaf's lineage, or `None` if, now the requirement is built, it has none

        Raises
        ------
        SameTimeRangeOnALeafError
            The leaf has no lineage

        SameTimeRangeNotInLineageError
            One of [roles][(c).roles] is not a name of a member of the lineage
        """
        if lineage is None:
            raise SameTimeRangeOnALeafError(role)

        names = {"self", LINEAGE_END, lineage.role}
        missing = [
            name
            for name in self.roles
            if name not in names
            and not (lineage.kind == "ancestors" and _is_chain(name))
        ]
        if missing:
            raise SameTimeRangeNotInLineageError(role, missing, lineage.role)

    def check_roles(self, roles: frozenset[str]) -> None:
        """
        Refuse roles which are not there to be compared

        Returns nothing: this is here to raise. See
        [ChecksItsRoles][esmporium.requirements.ChecksItsRoles].

        Parameters
        ----------
        roles
            Every role path the scope or requirement may fill, relative to it

        Raises
        ------
        SameTimeRangeUnknownRolesError
            One of [roles][(c).roles] is not among them
        """
        missing = [role for role in self.roles if role not in roles]
        if missing:
            raise SameTimeRangeUnknownRolesError(missing, sorted(roles))

    def evaluate(self, view: ConstraintView, catalogue: Catalogue) -> Outcome:
        """
        Evaluate whether every dataset in [roles][(c).roles] spans the same period

        Parameters
        ----------
        view
            The datasets chosen, with their time ranges loaded

        catalogue
            Not asked anything: what this check reads is on the entries

        Returns
        -------
        :
            The outcome, see [SameTimeRange][(c)]

        Raises
        ------
        UnloadedTimeInfoError
            An entry's time ranges were not loaded, which is a bug in whatever built
            `view`
        """
        if view.leaf is not None:
            return self._evaluate_on_a_leaf(view, view.leaf)

        involved = [
            _Involved(role, entry)
            for role in self.roles
            for entry in view.roles.get(role, ())
        ]
        unfilled = [role for role in self.roles if not view.roles.get(role)]
        skipped = (
            f"{readable_list(unfilled)} {'is' if len(unfilled) == 1 else 'are'} not "
            "filled, so not compared"
            if unfilled
            else ""
        )

        return _judge(involved, skipped)

    def _evaluate_on_a_leaf(self, view: ConstraintView, leaf: str) -> Outcome:
        """
        Compare each dataset a leaf chose with the members of its own lineage

        Parameters
        ----------
        view
            A leaf's view

        leaf
            The leaf's role, relative to the view's prefix

        Returns
        -------
        :
            The worst outcome across the lineages, so that a `NeedsEnrichment` names
            every dataset to enrich
        """
        lineages = view.lineages.get(leaf, ())
        if not lineages:
            # Refused when the requirement is built (`check_lineage`), so only a view
            # built by hand reaches this.
            return Fail(f"{view.prefix}{leaf} has no lineage to compare with")

        return worst_outcome(
            [
                _judge(
                    [
                        _Involved(_member_path(lineage, name, leaf), member)
                        for name, member in _members(lineage, self.roles)
                    ],
                    "",
                )
                for lineage in lineages
            ]
        )


def _is_chain(name: str) -> bool:
    """Whether a name is `chain.<i>`, a lineage's name for a parent in between"""
    return re.fullmatch(rf"chain{re.escape(ROLE_SEPARATOR)}\d+", name) is not None


def _is_lineage_word(name: str) -> bool:
    """Whether a name is one only a lineage uses for its members"""
    return name == "self" or _is_chain(name)


def _members(
    lineage: Lineage, names: Sequence[str]
) -> list[tuple[str, CatalogueEntry]]:
    """
    Get the members of a lineage which a check names, each once

    Parameters
    ----------
    lineage
        The lineage

    names
        The names, as [Lineage.index_of][esmporium.requirements.Lineage.index_of]
        reads them

    Returns
    -------
    :
        Name and member, in the order named, leaving out a second name for a member
        already named (the lineage's role and `end` are one member)
    """
    seen: set[int] = set()
    members = []
    for name in names:
        index = lineage.index_of(name)
        if index not in seen:
            seen.add(index)
            members.append((name, lineage.members[index]))

    return members


def _member_path(lineage: Lineage, name: str, leaf: str) -> str:
    """
    Get the role path a member of a leaf's lineage fills, for a message

    Parameters
    ----------
    lineage
        The lineage

    name
        The member's name, as the check gave it

    leaf
        The leaf's role

    Returns
    -------
    :
        e.g. `rlut` for `self` and `control.rlut` for the lineage's role or `end`
    """
    index = lineage.index_of(name)
    if index == 0:
        return leaf

    if index == len(lineage.members) - 1:
        return f"{lineage.end_role}{ROLE_SEPARATOR}{leaf}"

    return f"{name}{ROLE_SEPARATOR}{leaf}"


def _judge(involved: Sequence[_Involved], skipped: str) -> Outcome:
    """
    Judge whether the datasets involved span the same period

    Parameters
    ----------
    involved
        The datasets, and the roles they fill

    skipped
        What was left out of the comparison and why, or `""`

    Returns
    -------
    :
        The outcome, see [SameTimeRange][(m).SameTimeRange]
    """
    if len(involved) < 2:  # noqa: PLR2004 - a comparison needs two
        return Pass(skipped)

    subject = readable_list([each.label for each in involved], quote=False)
    entries = [each.entry for each in involved]
    unjudgeable = no_judgeable_range(entries, subject, question=QUESTION)
    if unjudgeable is not None:
        return unjudgeable

    chosen = _on_one_axis(involved, subject)
    if isinstance(chosen, (Fail, MissingFeature, NeedsEnrichment)):
        return chosen

    return _compare(involved, chosen, skipped)


@dataclass(frozen=True)
class _Involved:
    """One dataset being compared, and the role it fills"""

    role: str
    entry: CatalogueEntry

    @property
    def label(self) -> str:
        """The dataset as a message names it, e.g. `tas (#3)`"""
        return f"{self.role} (#{self.entry.id})"


def _on_one_axis(
    involved: Sequence[_Involved], subject: str
) -> tuple[TimeRangeRecord, ...] | Fail | MissingFeature | NeedsEnrichment:
    """
    Choose a range for every dataset, all on axes which can be compared as they stand

    Natural axes (a count of months or years) when every dataset has one, all counting
    in the same step: the usual case, with no calendar in it. Otherwise dated axes for
    every dataset, which come only from the time bounds.

    Parameters
    ----------
    involved
        The datasets, every one of which has some range a check could be judged on

    subject
        The datasets, as the message names them

    Returns
    -------
    :
        One record per dataset, in order, or why they cannot be compared:

        - natural axes counting in different steps, or dated axes on one calendar with
          different units: `MissingFeature`, a conversion we have not built;
        - dated axes on different calendars: `Fail`;
        - a dataset with no dated range: `NeedsEnrichment` for its time bounds, or
          `MissingFeature` if they were read and gave none.
    """
    records_of = [each.entry.recorded_time_ranges() for each in involved]
    natural = [
        preferred_time_range([each for each in records if is_natural(each)], wanted=())
        for records in records_of
    ]
    if all(each is not None for each in natural):
        chosen = tuple(each for each in natural if each is not None)
        steps = sorted({_axis_of(each).units.step.value for each in chosen})
        if len(steps) == 1:
            return chosen

        return MissingFeature(
            f"{subject} count time in different steps ({readable_list(steps)}), and "
            "comparing a count of months with a count of years is not supported yet. "
            f"Please say you wanted it at {ISSUE_TRACKER_URL}, quoting the datasets."
        )

    return _on_dated_axes(involved, records_of, subject)


def _on_dated_axes(
    involved: Sequence[_Involved],
    records_of: Sequence[Sequence[TimeRangeRecord]],
    subject: str,
) -> tuple[TimeRangeRecord, ...] | Fail | MissingFeature | NeedsEnrichment:
    """
    Choose a dated range for every dataset, or say why they cannot be compared on one

    The second half of [_on_one_axis][(m)._on_one_axis], for when not every dataset
    has a natural range.

    Parameters
    ----------
    involved
        The datasets

    records_of
        Everything recorded about each one's range, in the same order

    subject
        The datasets, as the message names them

    Returns
    -------
    :
        One record per dataset, in order, or why not, as
        [_on_one_axis][(m)._on_one_axis] lists
    """
    dated = [
        preferred_time_range(
            [each for each in records if not is_natural(each)], wanted=()
        )
        for records in records_of
    ]
    missing = [
        (each, records)
        for each, records, record in zip(involved, records_of, dated, strict=True)
        if record is None
    ]
    if missing:
        read = [each for each, records in missing if bounds_were_read(records)]
        if read:
            return MissingFeature(
                f"{subject} have to be compared on dated axes, because not all of "
                "them have a range counted in months or years, and "
                f"{readable_list([each.label for each in read], quote=False)} "
                f"{'has' if len(read) == 1 else 'have'} no dated range although the "
                f"time bounds were read. Please say you wanted it at "
                f"{ISSUE_TRACKER_URL}, quoting the datasets."
            )

        unread = [each for each, _ in missing]
        return needs_enrichment(
            subject,
            "not all of them have a range counted in months or years, and nothing "
            "has recorded "
            f"{readable_list([each.label for each in unread], quote=False)} on a "
            "dated axis",
            "the first and last time bounds of each file give a dated range, for a "
            "few requests per file",
            sorted((each.entry for each in unread), key=lambda entry: entry.id),
            MissingTimeFact.TIME_BOUNDS,
            question=QUESTION,
        )

    chosen = tuple(each for each in dated if each is not None)
    calendars = sorted({str(_axis_of(each).calendar) for each in chosen})
    if len(calendars) > 1:
        return Fail(
            f"{subject} are on different calendars "
            f"({_listed(involved, chosen, lambda r: str(_axis_of(r).calendar))}). "
            "With no branch point between them there is nothing to line them up, so "
            "the same number means a different instant in each."
        )

    first = _axis_of(chosen[0])
    if not all(_axis_of(each).is_comparable_with(first) for each in chosen):
        return MissingFeature(
            f"{subject} are recorded in different time units "
            f"({_listed(involved, chosen, lambda r: str(_axis_of(r).units))}), and "
            "converting between them is not supported yet. Please say you wanted it "
            f"at {ISSUE_TRACKER_URL}, quoting the datasets."
        )

    return chosen


def _compare(
    involved: Sequence[_Involved],
    chosen: Sequence[TimeRangeRecord],
    skipped: str,
) -> Outcome:
    """
    Compare ranges which are on one axis

    Parameters
    ----------
    involved
        The datasets

    chosen
        The record answering for each, in the same order, all on comparable axes

    skipped
        What was left out of the comparison and why, or `""`

    Returns
    -------
    :
        `Fail` if one has a gap or no period is in all of them, `Degraded` naming the
        shared period if they differ, `Pass` if they are the same
    """
    gapped = [
        each.label
        for each, record in zip(involved, chosen, strict=True)
        if record.is_contiguous is False
    ]
    if gapped:
        return Fail(
            f"{readable_list(gapped, quote=False)} "
            f"{'has' if len(gapped) == 1 else 'have'} a gap between files, so "
            f"{'its range is' if len(gapped) == 1 else 'their ranges are'} not one "
            "period to compare."
        )

    ranges = [_range_of(record) for record in chosen]
    each_range = "; ".join(
        f"{each.label} {_described(time_range)}"
        for each, time_range in zip(involved, ranges, strict=True)
    )
    starts = {time_range.start.value for time_range in ranges}
    ends = {time_range.end_exclusive.value for time_range in ranges}
    if len(starts) == 1 and len(ends) == 1:
        return Pass(_with_sources(skipped, involved, chosen))

    start = max(starts)
    end_exclusive = min(ends)
    if start >= end_exclusive:
        return Fail(f"no period is in all of them: {each_range}")

    shared = TimeRange.from_values(start, end_exclusive, ranges[0].axis)

    return Degraded(
        _with_sources(
            f"they share only {_described(shared)}: {each_range}", involved, chosen
        )
    )


def _described(time_range: TimeRange) -> str:
    """
    Describe a range for a message, as dates where it is counted in months or years

    Parameters
    ----------
    time_range
        The range

    Returns
    -------
    :
        First and last step, inclusive, e.g. `1850-01 to 2014-12` or `1850 to 2014`,
        or the half-open values and their units on a dated axis
    """
    axis = time_range.axis
    start = int(time_range.start.value)
    last = int(time_range.end_exclusive.value) - 1
    if axis.units.is_natural and axis.units.step is TimeStep.MONTHS:
        first_year, first_month = year_and_month(start)
        last_year, last_month = year_and_month(last)
        return f"{first_year}-{first_month:02d} to {last_year}-{last_month:02d}"

    if axis.units.is_natural and axis.units.step is TimeStep.YEARS:
        return f"{start} to {last}"

    return (
        f"[{time_range.start.value}, {time_range.end_exclusive.value}) "
        f"{axis.units}, calendar {axis.calendar!r}"
    )


def _with_sources(
    message: str,
    involved: Sequence[_Involved],
    chosen: Sequence[TimeRangeRecord],
) -> str:
    """
    Add, where it is worth checking, that some ranges came off filenames only

    Parameters
    ----------
    message
        What the check says, or `""`

    involved
        The datasets

    chosen
        The record answering for each, in the same order

    Returns
    -------
    :
        The message, with a sentence added if any range came from filenames
    """
    from_filenames = [
        each.label
        for each, record in zip(involved, chosen, strict=True)
        if record.source is InformationSource.FILENAME
    ]
    if not from_filenames:
        return message

    one = len(from_filenames) == 1
    note = (
        f"the {'range' if one else 'ranges'} of "
        f"{readable_list(from_filenames, quote=False)} "
        f"{'comes' if one else 'come'} from filenames only; enrich "
        f"{'it' if one else 'them'} with "
        "`sources={InformationSource.VARIABLE_VALUES}` to check against the time bounds"
    )

    return f"{message}; {note}" if message else note


def _listed(
    involved: Sequence[_Involved],
    chosen: Sequence[TimeRangeRecord],
    fact: Callable[[TimeRangeRecord], str],
) -> str:
    """List one fact about each dataset, e.g. its calendar, for a message"""
    return "; ".join(
        f"{each.label} {fact(record)}"
        for each, record in zip(involved, chosen, strict=True)
    )


def _range_of(record: TimeRangeRecord) -> TimeRange:
    """
    Get the range a chosen record holds

    Raises
    ------
    ValueError
        It holds none, which the choosing rules out, so this is a bug
    """
    if record.range is None:
        msg = f"{record} was chosen to answer and holds no range to answer with."
        raise ValueError(msg)

    return record.range


def _axis_of(record: TimeRangeRecord) -> TimeAxis:
    """Get the axis a chosen record's range is on"""
    return _range_of(record).axis
