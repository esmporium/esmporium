"""
SpansFromBranchPoint: a run has to be at least so long from where it branched

[Spans][esmporium.requirements.Spans] measures a dataset's own range. A Gregory
regression on abrupt-4xCO2 wants the **first** 150 years after CO2 was quadrupled, and
a dataset whose files start 20 years after the branch can be 150 years long and still
be missing the part that matters:

```text
  piControl  ─────────────────────────●──────────────────────────
                                      │ branch point
  abrupt-4xCO2                        ▼
      wanted:                         [====== 150 years ======)
      dataset A:                      [=========== 160 years ==========)    ✔
      dataset B:                           [=========== 160 years =====)    ✘
```

So this check asks two things: does the data **start at the branch point**, exactly,
and is it at least so long from there.

Where a run branched, on its own axis, is `branch_time_in_child`, which the run
publishes itself. Nothing here needs the parent found or its data read: what is read
is the run's own [OwnBranch][esmporium.requirements.OwnBranch].
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from pydantic import BaseModel, ConfigDict, model_validator

from esmporium.datasets import (
    BranchTimeInChild,
    InformationSource,
    MismatchedTimeAxisError,
    TimeDelta,
    TimePoint,
    TimeRange,
    TimeRangeRecord,
    UnknownProjectBranchTimeInChildError,
    branch_time_in_child_convention,
    convert_time_point,
    preferred_time_range,
)
from esmporium.requirements.catalogue import ParentDeclaration
from esmporium.requirements.constraints import (
    ISSUE_TRACKER_URL,
    ConstraintView,
    Degraded,
    Fail,
    MissingFeature,
    MissingTimeFact,
    Outcome,
    Pass,
)
from esmporium.requirements.recorded_ranges import (
    described_range,
    needs_enrichment,
    no_judgeable_range,
    worst_outcome,
)
from esmporium.requirements.spans import (
    MOVE_ERRORS,
    SpansLengthError,
    SpansOnAScopeError,
    check_ideal,
    judge_length,
    measured_entries,
    refuse_fixed_fields_only,
    refuse_unknown_member,
)

if TYPE_CHECKING:
    from esmporium.query import QueryCanonical
    from esmporium.requirements.catalogue import Catalogue, CatalogueEntry, OwnBranch
    from esmporium.requirements.relations import Relation

QUESTION = "whether it is long enough from its branch"
"""What this check answers, as its messages say it"""

FROM_THE_BRANCH = " from its branch"
"""How a length is said to be counted, in a message"""


class SpansFromBranchPoint(BaseModel):
    """
    A run has to start at its branch point and be at least so long from it

    For example
    `SpansFromBranchPoint(role="self", at_least=TimeDelta(150, TimeStep.YEARS))` on an
    abrupt-4xCO2 leaf requires the first 150 years after the branch, which is what a
    Gregory regression uses.

    **The start has to match exactly.** The data's first time bound must equal
    `branch_time_in_child`. It is compared on the run's dated axis (`days since ...`)
    where its time bounds have been read, and to the month where only its filenames
    have, which the message then says. Real runs either match exactly or are far off,
    and where they are far off it is usually the header which is wrong; a
    [ParentFix][esmporium.fixes.ParentFix] stating `branch_time_in_child` corrects it.

    **CMIP5 publishes no `branch_time_in_child`**, so a CMIP5 run is assumed to start at
    its branch (its first time bound, as
    [Covers][esmporium.requirements.Covers] assumes), and the message says so. Only the
    length is then checked; a fix stating `branch_time_in_child` replaces the
    assumption.

    Attach it to a leaf, or above one with `.with_constraints()`. A lineage is not
    needed: the run says where it branched.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    reads_time_info: ClassVar[bool] = True
    """
    Tells the solver to load what is recorded about time

    See [reads_time_info][esmporium.requirements.reads_time_info].
    """

    role: str
    """
    The run measured, named as a leaf's lineage names it

    Usually `"self"`. See [Spans.role][esmporium.requirements.Spans.role].
    """

    at_least: TimeDelta
    """How long the run has to be, counted from its branch point"""

    ideal_at_least: TimeDelta | None = None
    """
    How long it ideally is from its branch point

    Shorter than this but at least [at_least][(c).at_least] is
    [Degraded][esmporium.requirements.Degraded].
    """

    @model_validator(mode="after")
    def _lengths_make_sense(self) -> SpansFromBranchPoint:
        if self.at_least.count <= 0:
            msg = (
                "SpansFromBranchPoint requires a positive length, and `at_least` is "
                f"{self.at_least}"
            )
            raise SpansLengthError(msg)

        if self.ideal_at_least is not None:
            check_ideal(self.at_least, self.ideal_at_least)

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
            The leaf's lineage, or `None`

        Raises
        ------
        SpansNotInLineageError
            [role][(c).role] is not a name the leaf has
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
        Evaluate whether each run measured is long enough from its branch

        Parameters
        ----------
        view
            A leaf's view, with time information loaded

        catalogue
            Not asked anything: what this check reads is on the entries

        Returns
        -------
        :
            The worst outcome over every run measured
        """
        measured = measured_entries(view, self.role)
        if isinstance(measured, Fail):
            return measured

        return worst_outcome(
            [self._judge(subject, entry) for subject, entry in measured]
        )

    def _judge(self, subject: str, entry: CatalogueEntry) -> Outcome:
        """
        Judge one run

        Parameters
        ----------
        subject
            Role path measured, for the message

        entry
            The run

        Returns
        -------
        :
            The outcome, see [SpansFromBranchPoint][(c)]
        """
        label = f"{subject} (#{entry.id})"
        unjudgeable = no_judgeable_range([entry], subject, question=QUESTION)
        if unjudgeable is not None:
            return unjudgeable

        own = entry.recorded_own_branch()
        if own.declaration is ParentDeclaration.NOT_READ:
            return needs_enrichment(
                subject,
                f"nothing has recorded where #{entry.id} branched",
                "its header publishes it, for one read per simulation",
                [entry],
                MissingTimeFact.BRANCH_POINT,
                question=QUESTION,
            )

        if own.declaration is ParentDeclaration.NO_PARENT:
            return Fail(
                f"{label} says it has no parent, so it did not branch from anything "
                "and there is no branch point to measure from"
            )

        if own.branch_time_in_child is None:
            return self._without_branch_time(subject, label, entry, own)

        if own.axis is None:
            return needs_enrichment(
                subject,
                f"#{entry.id}'s time axis is not recorded, so its "
                "`branch_time_in_child` cannot be placed",
                "its time variable's units and calendar give it, for one header "
                "read per simulation",
                [entry],
                MissingTimeFact.CALENDAR,
                question=QUESTION,
            )

        return self._from(label, entry, TimePoint(own.branch_time_in_child, own.axis))

    def _without_branch_time(
        self, subject: str, label: str, entry: CatalogueEntry, own: OwnBranch
    ) -> Outcome:
        """
        Judge a run which says nothing about where it branched on its own axis

        Parameters
        ----------
        subject
            Role path measured

        label
            The run, for the message

        entry
            The run

        own
            What it says about its branch

        Returns
        -------
        :
            For a project which never publishes it (CMIP5), the length from the
            run's first time bound, with that assumption in the message; otherwise
            a request to read the header, or a failure once it has been read
        """
        try:
            convention = branch_time_in_child_convention(entry.project)
        except UnknownProjectBranchTimeInChildError:
            return MissingFeature(
                f"{label} is from {entry.project}, and we do not know whether that "
                "publishes `branch_time_in_child`, or what to assume where it does "
                "not. Saying so is one line in `BRANCH_TIME_IN_CHILD_BY_PROJECT`, so "
                f"please say you wanted it at {ISSUE_TRACKER_URL}."
            )

        if convention is BranchTimeInChild.ASSUMED_FIRST_TIME_BOUND:
            record = self._record(entry, entry.recorded_time_ranges())
            if isinstance(record, MissingFeature):
                return record

            gap = _gap(label, record)
            if gap is not None:
                return gap

            assumption = (
                f"{label} is {entry.project}, which does not publish "
                "`branch_time_in_child`, so it is assumed to start at its branch, its "
                "first time bound. If its leading files are missing, that is later "
                "than its branch; a fix which states `branch_time_in_child` replaces "
                "this assumption."
            )
            return _with_note(
                judge_length(
                    label,
                    _range_of(record),
                    self.at_least,
                    self.ideal_at_least,
                    after=FROM_THE_BRANCH,
                ),
                assumption,
            )

        if not own.header_read:
            return needs_enrichment(
                subject,
                f"#{entry.id}'s `branch_time_in_child` is not recorded",
                "its header publishes it, for one read per simulation",
                [entry],
                MissingTimeFact.BRANCH_POINT,
                question=QUESTION,
            )

        return Fail(
            f"{label}'s header publishes no `branch_time_in_child`, so where it "
            "branched on its own axis is not known. A `ParentFix` stating "
            "`branch_time_in_child` gives it."
        )

    def _from(self, label: str, entry: CatalogueEntry, in_child: TimePoint) -> Outcome:
        """
        Judge a run whose branch is known on its own axis

        Parameters
        ----------
        label
            The run, for the message

        entry
            The run

        in_child
            Where it branched, on its own dated axis

        Returns
        -------
        :
            `Fail` if its data does not start there, else whether it is long enough
            from there
        """
        records = entry.recorded_time_ranges()
        dated = tuple(
            each
            for each in records
            if each.range is not None
            and each.range.axis.is_comparable_with(in_child.axis)
        )
        record = self._record(entry, dated) if dated else None
        note = ""
        if record is None or isinstance(record, MissingFeature):
            # No range on its dated axis: its time bounds have not been read. The
            # filenames' range is compared to the month, and the pass says so.
            record = self._record(entry, records)
            if isinstance(record, MissingFeature):
                return record
            note = (
                f"{label}'s start was compared with its branch to the month, from "
                "its filenames; enrich it with "
                "`sources={InformationSource.VARIABLE_VALUES}` to compare its first "
                "time bound exactly"
            )

        gap = _gap(label, record)
        if gap is not None:
            return gap

        held = _range_of(record)
        try:
            start = convert_time_point(held.start, in_child.axis)
        except (*MOVE_ERRORS, MismatchedTimeAxisError) as error:
            return MissingFeature(
                f"{label}'s range ({described_range(held)}) cannot be compared with "
                f"its branch ({in_child}): {error}"
            )

        if start.value != in_child.value:
            return Fail(
                f"{label}'s data starts at {start}, but it says it branched at "
                f"{in_child} (`branch_time_in_child`), "
                f"{abs(start.value - in_child.value)} {in_child.axis.units.step.value} "
                f"{'after' if start.value > in_child.value else 'before'} it. Either "
                "its leading files are not published, or its header is wrong; a "
                "`ParentFix` stating `branch_time_in_child` corrects a wrong header."
            )

        return _with_note(
            judge_length(
                label,
                held,
                self.at_least,
                self.ideal_at_least,
                after=FROM_THE_BRANCH,
            ),
            note if record.source is InformationSource.FILENAME else "",
        )

    def _record(
        self, entry: CatalogueEntry, records: tuple[TimeRangeRecord, ...]
    ) -> TimeRangeRecord | MissingFeature:
        """
        Choose the record to measure, out of some

        Returns
        -------
        :
            A record the lengths can be placed on, or why there is none
        """
        wanted = tuple(
            each for each in (self.at_least, self.ideal_at_least) if each is not None
        )
        chosen = preferred_time_range(records, wanted=wanted)
        if chosen is None:
            return MissingFeature(
                f"#{entry.id}'s recorded ranges are on axes {self.at_least} cannot be "
                f"placed on. Please say you wanted it at {ISSUE_TRACKER_URL}."
            )

        return chosen


def _gap(label: str, record: TimeRangeRecord) -> Fail | None:
    """Fail a range with a gap between files, which is not one run of data"""
    if record.is_contiguous is False:
        return Fail(
            f"{label} has a gap between files, so it is not one run of data to "
            f"measure ({described_range(_range_of(record))})"
        )

    return None


def _range_of(record: TimeRangeRecord) -> TimeRange:
    """Get the range a chosen record holds"""
    if record.range is None:
        msg = f"{record} was chosen to answer and holds no range to answer with."
        raise ValueError(msg)

    return record.range


def _with_note(outcome: Outcome, note: str) -> Outcome:
    """
    Add what an answer assumed, or how precise it was, to its message

    Parameters
    ----------
    outcome
        The outcome

    note
        What to add, or `""`

    Returns
    -------
    :
        The outcome with `note` added, kept as the same kind
    """
    if not note:
        return outcome

    if isinstance(outcome, Pass):
        return Pass(f"{outcome.message}; {note}" if outcome.message else note)

    if isinstance(outcome, Degraded):
        return Degraded(f"{outcome.message}. {note}")

    if isinstance(outcome, Fail):
        return Fail(f"{outcome.message}. {note}")

    return outcome
