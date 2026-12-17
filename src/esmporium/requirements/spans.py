"""
Spans: one dataset has to be at least so long

A check on **one dataset by itself**, against a number: "the control is at least 30
years long", or "historical has 20 years inside 1995 to 2014". It needs no branch
point and no second dataset, which is what sets it apart from its neighbours:

| Check | Compares | Needs a branch point? |
|---|---|---|
| [Covers][esmporium.requirements.Covers] | a run against its ancestor | yes |
| [SameTimeRange][esmporium.requirements.SameTimeRange] | two or more datasets | no |
| `Spans` | one dataset against a length | no |

One rule covers three questions: *measure the part of the range inside a window,
which is the whole range when no window is given*. With no window it is a length
anywhere; with a window as long as the length, it is "contains the window"; with a
longer window, it is a length inside it.

"At least N years **from where the run branched**" is a different question, because
where a run starts is its branch point: see
[SpansFromBranchPoint][esmporium.requirements.SpansFromBranchPoint].
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from pydantic import BaseModel, ConfigDict, model_validator

from esmporium.datasets import (
    MONTHS_PER_YEAR,
    DeltaCalendarMismatchError,
    InformationSource,
    MissingCalendarsExtraError,
    NoEpochError,
    NotAStepOnThisAxisError,
    TimeDelta,
    TimePoint,
    TimeRange,
    TimeRangeRecord,
    TimeStep,
    UnknownCalendarError,
    preferred_time_range,
)
from esmporium.formatting import readable_list
from esmporium.requirements.constraints import (
    ISSUE_TRACKER_URL,
    ConstraintView,
    Degraded,
    Fail,
    MissingFeature,
    Outcome,
    Pass,
)
from esmporium.requirements.recorded_ranges import (
    described_range,
    no_judgeable_range,
    selects_only_data_without_a_time_axis,
    worst_outcome,
)
from esmporium.requirements.relations import LINEAGE_END
from esmporium.requirements.roles import ROLE_SEPARATOR

if TYPE_CHECKING:
    from esmporium.query import QueryCanonical
    from esmporium.requirements.catalogue import Catalogue, CatalogueEntry
    from esmporium.requirements.relations import Lineage, Relation

QUESTION = "whether it is long enough"
"""What this check answers, as its messages say it"""

MOVE_ERRORS = (
    DeltaCalendarMismatchError,
    MissingCalendarsExtraError,
    NoEpochError,
    NotAStepOnThisAxisError,
    UnknownCalendarError,
)
"""What placing a length on an axis can raise, each a reason it cannot be measured"""


class SpansNeedsATimeAxisError(ValueError):
    """
    Raised when a leaf with a length check can only select data with no time axis
    """

    def __init__(
        self,
        check: str,
        role: str,
        intervals: tuple[str, ...],
        projects: tuple[str, ...],
    ) -> None:
        """
        Initialise the error

        Parameters
        ----------
        check
            Name of the check, e.g. `Spans`

        role
            Role of the leaf

        intervals
            The reporting intervals its query asks for

        projects
            The projects those intervals were judged against
        """
        self.check = check
        self.role = role
        self.intervals = intervals
        self.projects = projects
        super().__init__(
            f"Leaf {role!r} has a `{check}` check and selects only "
            f"{readable_list(intervals)} data, which has no time axis in "
            f"{readable_list(projects)}, so it has no length to measure. Drop the "
            "check from this leaf, or widen its query."
        )


class SpansNotInLineageError(ValueError):
    """
    Raised when a length check names a dataset the leaf does not have
    """

    def __init__(self, check: str, role: str, name: str) -> None:
        """
        Initialise the error

        Parameters
        ----------
        check
            Name of the check, e.g. `Spans`

        role
            Role of the leaf

        name
            The name the check gave
        """
        self.check = check
        self.role = role
        self.name = name
        super().__init__(
            f"`{check}` on the leaf {role!r} measures {name!r}, which the leaf does "
            "not have. Without a lineage only 'self' is there; with one, the "
            f"lineage's own names are: 'self', its role or {LINEAGE_END!r}, and "
            "'chain.<i>' for a parent in between."
        )


class SpansOnAScopeError(ValueError):
    """
    Raised when a length check is a scope's or a requirement's own constraint
    """

    def __init__(self, check: str) -> None:
        """
        Initialise the error

        Parameters
        ----------
        check
            Name of the check, e.g. `Spans`
        """
        self.check = check
        super().__init__(
            f"`{check}` measures one leaf's dataset, so it goes on a leaf. To put it "
            "on every leaf below a scope or a node, use "
            f"`.with_constraints({check}(...))`, which pushes it down to each leaf, "
            "rather than the scope's or the requirement's own `constraints=`."
        )


class SpansLengthError(ValueError):
    """
    Raised when a length check's lengths or window do not make sense
    """


class Spans(BaseModel):
    """
    One dataset has to be at least so long, optionally inside a window

    For example `Spans(role="control", at_least=TimeDelta(30, TimeStep.YEARS))` on an
    ERF leaf requires each piClim-control to be at least 30 years long, which is what
    averaging it needs.

    Outcomes:

    - at least [ideal_at_least][(c).ideal_at_least] long (or
      [at_least][(c).at_least] with no ideal): [Pass][esmporium.requirements.Pass];
    - between the two: [Degraded][esmporium.requirements.Degraded], naming the
      length it has;
    - shorter than `at_least`, a gap between files, or a window which misses the
      data: [Fail][esmporium.requirements.Fail].

    The length is measured by adding it to the start and comparing with the end,
    rather than by comparing two lengths, so that on a dated axis "30 years" means 30
    calendar years from where the data starts.

    Attach it to a leaf, or above one with `.with_constraints()`, which pushes it down
    to each leaf. A leaf needs no lineage: one dataset is enough to measure.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    reads_time_info: ClassVar[bool] = True
    """
    Tells the solver to load what is recorded about time

    See [reads_time_info][esmporium.requirements.reads_time_info].
    """

    role: str
    """
    The dataset measured, named as a leaf's lineage names it

    `"self"` is the dataset filling the leaf, and the only name a leaf with no lineage
    has. With a lineage: its role (e.g. `"control"`) or `"end"`, and `"chain.<i>"` for
    a parent in between. See
    [Lineage.index_of][esmporium.requirements.Lineage.index_of].
    """

    at_least: TimeDelta
    """How long the dataset (or the part of it inside the window) has to be"""

    ideal_at_least: TimeDelta | None = None
    """
    How long it ideally is

    Shorter than this but at least [at_least][(c).at_least] is
    [Degraded][esmporium.requirements.Degraded]. Must not be shorter than `at_least`.
    """

    within: tuple[TimePoint, TimePoint] | None = None
    """
    A window, start and end, half-open: the end is the first point *not* wanted

    Only the part of the data inside it counts. Both ends must be on one axis, which
    says how precise the window is: on a monthly axis it is whole months, on a dated
    axis it can be as fine as the data. The data is measured on a range recorded on
    an axis comparable with the window's; there is no conversion between axes.
    """

    @model_validator(mode="after")
    def _lengths_make_sense(self) -> Spans:
        if self.at_least.count <= 0:
            msg = f"Spans requires a positive length, and `at_least` is {self.at_least}"
            raise SpansLengthError(msg)

        if self.ideal_at_least is not None:
            _check_ideal(self.at_least, self.ideal_at_least)

        if self.within is not None:
            start, end = self.within
            if not start.axis.is_comparable_with(end.axis):
                msg = (
                    f"The window's two ends are on different axes: {start} and {end}. "
                    "Put both on one axis."
                )
                raise SpansLengthError(msg)

            if not start.is_before(end):
                msg = (
                    f"The window starts at {start} and ends at {end}, so it holds "
                    "nothing. It is half-open: the end is the first point not wanted."
                )
                raise SpansLengthError(msg)

        return self

    def check_leaf(self, role: str, query: QueryCanonical) -> None:
        """
        Refuse a leaf which can only select data with no time axis

        Returns nothing: this is here to raise. See
        [ChecksItsLeaf][esmporium.requirements.ChecksItsLeaf].

        Parameters
        ----------
        role
            Role of the leaf, named in the error

        query
            The query the leaf will be solved with

        Raises
        ------
        SpansNeedsATimeAxisError
            Every dataset the query can select has no time axis
        """
        refuse_fixed_fields_only(type(self).__name__, role, query)

    def check_lineage(self, role: str, lineage: Relation | None) -> None:
        """
        Refuse a name the leaf does not have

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
        SpansNotInLineageError
            [role][(c).role] is not `self` on a leaf with no lineage, or is not a
            name of a member of its lineage
        """
        refuse_unknown_member(type(self).__name__, self.role, role, lineage)

    def check_roles(self, roles: frozenset[str]) -> None:
        """
        Refuse being a scope's or a requirement's own constraint

        Returns nothing: this is here to raise. See
        [ChecksItsRoles][esmporium.requirements.ChecksItsRoles].

        Parameters
        ----------
        roles
            The roles in view, which do not matter: this check measures a leaf

        Raises
        ------
        SpansOnAScopeError
            Always
        """
        raise SpansOnAScopeError(type(self).__name__)

    def evaluate(self, view: ConstraintView, catalogue: Catalogue) -> Outcome:
        """
        Evaluate whether each dataset measured is long enough

        Parameters
        ----------
        view
            A leaf's view, with time ranges loaded

        catalogue
            Not asked anything: what this check reads is on the entries

        Returns
        -------
        :
            The worst outcome over every dataset measured, so that a
            `NeedsEnrichment` names every dataset to enrich
        """
        measured = measured_entries(view, self.role)
        if isinstance(measured, Fail):
            return measured

        return worst_outcome(
            [self._judge(subject, entry) for subject, entry in measured]
        )

    def _judge(self, subject: str, entry: CatalogueEntry) -> Outcome:
        """
        Judge one dataset

        Parameters
        ----------
        subject
            Role path measured, for the message

        entry
            The dataset

        Returns
        -------
        :
            The outcome, see [Spans][(c)]
        """
        unjudgeable = no_judgeable_range([entry], subject, question=QUESTION)
        if unjudgeable is not None:
            return unjudgeable

        record = self._record(entry)
        if isinstance(record, MissingFeature):
            return record

        held = _range_of(record)
        if record.is_contiguous is False:
            return Fail(
                f"{subject} (#{entry.id}) has a gap between files, so it is not one "
                f"run of data to measure ({described_range(held)})"
            )

        measured = held
        if self.within is not None:
            clipped = _clipped(held, self.within)
            if clipped is None:
                return Fail(
                    f"{subject} (#{entry.id}) runs {described_range(held)}, which "
                    "has nothing inside the window "
                    f"{_described_window(self.within)}"
                )
            measured = clipped

        return _with_source(
            judge_length(
                f"{subject} (#{entry.id})",
                measured,
                self.at_least,
                self.ideal_at_least,
                inside=self.within,
            ),
            record,
            f"{subject} (#{entry.id})",
        )

    def _record(self, entry: CatalogueEntry) -> TimeRangeRecord | MissingFeature:
        """
        Choose the record to measure

        Parameters
        ----------
        entry
            The dataset

        Returns
        -------
        :
            A record on an axis the lengths (and the window, if any) can be placed
            on, or why there is none
        """
        records = entry.recorded_time_ranges()
        if self.within is not None:
            window_axis = self.within[0].axis
            records = tuple(
                each
                for each in records
                if each.range is not None
                and each.range.axis.is_comparable_with(window_axis)
            )
            if not records:
                return MissingFeature(
                    f"#{entry.id} has no range recorded on an axis comparable with "
                    f"the window's ({window_axis.units}), and a window is not "
                    "converted between axes. Please say you wanted it at "
                    f"{ISSUE_TRACKER_URL}."
                )

        wanted = tuple(
            each for each in (self.at_least, self.ideal_at_least) if each is not None
        )
        chosen = preferred_time_range(records, wanted=wanted)
        if chosen is None:
            return MissingFeature(
                f"#{entry.id}'s recorded ranges are on axes "
                f"{self.at_least} cannot be placed on. Please say you wanted it at "
                f"{ISSUE_TRACKER_URL}."
            )

        return chosen


def judge_length(  # noqa: PLR0913 - one argument per thing the message names
    subject: str,
    measured: TimeRange,
    at_least: TimeDelta,
    ideal_at_least: TimeDelta | None,
    *,
    inside: tuple[TimePoint, TimePoint] | None = None,
    start: TimePoint | None = None,
    after: str = "",
) -> Outcome:
    """
    Judge whether a range is long enough, by placing the lengths at its start

    Parameters
    ----------
    subject
        What is measured, for the message

    measured
        The range measured

    at_least
        How long it has to be

    ideal_at_least
        How long it ideally is, if stated

    inside
        The window it was clipped to, for the message, if any

    start
        Where to measure from, if not the range's own start

    after
        What the length is counted from, for the message, e.g. `" from its branch"`

    Returns
    -------
    :
        [Pass][esmporium.requirements.Pass], [Degraded][esmporium.requirements.Degraded]
        or [Fail][esmporium.requirements.Fail], or
        [MissingFeature][esmporium.requirements.MissingFeature] when a length cannot
        be placed on the range's axis
    """
    origin = measured.start if start is None else start
    where = "" if inside is None else f" inside {_described_window(inside)}"
    has = f"{subject} runs {described_range(measured)}{where}"
    try:
        long_enough = origin.plus(at_least).is_at_or_before(measured.end_exclusive)
        ideal_enough = ideal_at_least is None or origin.plus(
            ideal_at_least
        ).is_at_or_before(measured.end_exclusive)
    except MOVE_ERRORS as error:
        return MissingFeature(
            f"{has}, and {at_least} cannot be measured on its axis "
            f"({measured.axis.units}): {error}"
        )

    if not long_enough:
        return Fail(f"{has}, which is shorter than the {at_least}{after} required")

    if not ideal_enough:
        return Degraded(
            f"{has}: at least the {at_least}{after} required, but shorter than the "
            f"{ideal_at_least} wanted"
        )

    return Pass()


def measured_entries(
    view: ConstraintView, name: str
) -> list[tuple[str, CatalogueEntry]] | Fail:
    """
    Get every dataset a length check on a leaf measures

    Parameters
    ----------
    view
        A leaf's view

    name
        Which member to measure, as a lineage names it

    Returns
    -------
    :
        Role path and dataset, one per lineage the leaf chose (or per dataset, for a
        leaf with no lineage), or a `Fail` for a view no requirement builds
    """
    leaf = view.leaf
    if leaf is None:
        # Refused when the requirement is built (`check_roles`).
        return Fail("a length check has to be on a leaf")

    lineages = view.lineages.get(leaf)
    if lineages is None:
        return [(f"{view.prefix}{leaf}", entry) for entry in view.roles.get(leaf, ())]

    return [
        (
            _member_path(lineage, name, f"{view.prefix}{leaf}"),
            lineage.members[lineage.index_of(name)],
        )
        for lineage in lineages
    ]


def refuse_fixed_fields_only(check: str, role: str, query: QueryCanonical) -> None:
    """
    Refuse a leaf which can only select data with no time axis

    Parameters
    ----------
    check
        Name of the check, for the message

    role
        Role of the leaf

    query
        The query the leaf will be solved with

    Raises
    ------
    SpansNeedsATimeAxisError
        Every dataset the query can select has no time axis
    """
    refused = selects_only_data_without_a_time_axis(query)
    if refused is not None:
        raise SpansNeedsATimeAxisError(check, role, *refused)


def refuse_unknown_member(
    check: str, name: str, role: str, lineage: Relation | None
) -> None:
    """
    Refuse a name a leaf does not have

    Parameters
    ----------
    check
        Name of the check, for the message

    name
        The member the check measures

    role
        Role of the leaf

    lineage
        The leaf's lineage, or `None`

    Raises
    ------
    SpansNotInLineageError
        `name` is not `self` on a leaf with no lineage, or not a member's name
    """
    if lineage is None:
        if name != "self":
            raise SpansNotInLineageError(check, role, name)
        return

    names = {"self", LINEAGE_END, lineage.role}
    is_chain = (
        lineage.kind == "ancestors"
        and name.startswith("chain.")
        and name.removeprefix("chain.").isdigit()
    )
    if name not in names and not is_chain:
        raise SpansNotInLineageError(check, role, name)


def _check_ideal(at_least: TimeDelta, ideal_at_least: TimeDelta) -> None:
    """
    Refuse an ideal shorter than what is required

    Only where the two can be compared without a calendar: years and months always
    can, and anything else is left for the data to answer.
    """
    if not (at_least.step.is_calendar_free and ideal_at_least.step.is_calendar_free):
        return

    if _in_months(ideal_at_least) < _in_months(at_least):
        msg = (
            f"`ideal_at_least` ({ideal_at_least}) is shorter than `at_least` "
            f"({at_least}), so it could never be what is missing"
        )
        raise SpansLengthError(msg)


def _in_months(length: TimeDelta) -> float:
    """Get a length in years or months as months"""
    return length.count * (MONTHS_PER_YEAR if length.step is TimeStep.YEARS else 1)


def _member_path(lineage: Lineage, name: str, leaf: str) -> str:
    """
    Get the role path a member of a leaf's lineage fills, for a message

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


def _clipped(held: TimeRange, window: tuple[TimePoint, TimePoint]) -> TimeRange | None:
    """
    Get the part of a range inside a window

    Returns
    -------
    :
        The part, on the range's axis, or `None` if they share nothing
    """
    window_start, window_end = window
    start = (
        held.start if window_start.is_before(held.start) else _on(window_start, held)
    )
    end = (
        held.end_exclusive
        if held.end_exclusive.is_before(window_end)
        else _on(window_end, held)
    )
    if not start.is_before(end):
        return None

    return TimeRange(start, end)


def _on(point: TimePoint, held: TimeRange) -> TimePoint:
    """
    Get a window's edge on a range's own axis

    The two are comparable, so the value carries over; the axis is the range's so that
    the clipped range has one axis at both ends.
    """
    return TimePoint(point.value, held.axis)


def _described_window(window: tuple[TimePoint, TimePoint]) -> str:
    """Describe a window for a message, as a range would be"""
    start, end = window
    return described_range(TimeRange(start, TimePoint(end.value, start.axis)))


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


def _with_source(outcome: Outcome, record: TimeRangeRecord, measured: str) -> Outcome:
    """
    Add, to a pass, that the range came off filenames only, where it did

    Parameters
    ----------
    outcome
        The outcome

    record
        The record measured

    measured
        What was measured, for the message

    Returns
    -------
    :
        The outcome, with a note on a pass measured from filenames
    """
    if not isinstance(outcome, Pass) or record.source is not InformationSource.FILENAME:
        return outcome

    return Pass(
        f"{measured} was measured on a range from filenames only; enrich it with "
        "`sources={InformationSource.VARIABLE_VALUES}` to check against the time "
        "bounds"
    )
