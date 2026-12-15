"""
Covers: one dataset in a lineage has to span another

A check on what is recorded about datasets' time, which it reads off the entries and
the lineage rather than asking the catalogue: each entry's
[time_ranges][esmporium.requirements.CatalogueEntry.time_ranges], and each hop's
[branch_points][esmporium.requirements.Lineage.branch_points]. It says so with
`reads_time_info`, so the solver loads both (see
[reads_time_info][esmporium.requirements.reads_time_info]); the catalogue itself is
not asked anything.

Every instant here is a [TimePoint][esmporium.datasets.TimePoint] on a stated
[TimeAxis][esmporium.datasets.TimeAxis] -- a whole number of steps on a natural axis,
or the published value on a dated one, -- and every range is
half-open ([TimeRange][esmporium.datasets.TimeRange]). Two time points are combined or
compared only after checking, at that line, that their axes allow it. Nothing here
converts between axes: a branch point arrives already placed on the axes the two runs
are recorded on. Moving a time point by a length such as "twenty years" is
[TimePoint.plus][esmporium.datasets.TimePoint.plus]'s job.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import replace as replace_dataclass
from typing import TYPE_CHECKING, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, model_validator

from esmporium.datasets import (
    NO_SPAN_STATUSES,
    Assumption,
    BranchTimeInChild,
    DeltaCalendarMismatchError,
    InformationSource,
    MismatchedTimeAxisError,
    NegativeLengthError,
    NoEpochError,
    TimeAxis,
    TimeDelta,
    TimePoint,
    TimeRange,
    TimeRangeRecord,
    TimeStep,
    UnknownCalendarError,
    UnknownProjectBranchTimeInChildError,
    UnknownProjectTimeAxisError,
    branch_point_on,
    branch_time_in_child_convention,
    fits_on,
    has_no_time_axis,
    preferred_time_range,
    projects_with_a_known_time_axis_vocabulary,
)
from esmporium.formatting import readable_list
from esmporium.requirements.catalogue import Catalogue, CatalogueEntry, set_facets
from esmporium.requirements.constraints import (
    ISSUE_TRACKER_URL,
    ConstraintView,
    Degraded,
    EnrichmentInput,
    Fail,
    MissingFeature,
    MissingTimeFact,
    NeedsEnrichment,
    Outcome,
    Pass,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from esmporium.datasets import BranchPoint
    from esmporium.query import QueryCanonical
    from esmporium.requirements.relations import Lineage

NO_PADDING: tuple[TimeDelta, TimeDelta] = (
    TimeDelta(0, TimeStep.YEARS),
    TimeDelta(0, TimeStep.YEARS),
)
"""
Padding which requires nothing either side

What an unstated ideal falls back to when the hard requirement is `None` too, so that
the soft check is never looser than the hard one.
"""


# TODO: recording a decision so that step 14 in PLAN.md does not optimise it
# away. `Covers` and the `SameTimeRange` which is still to come (PLAN step 14, for the
# siblings of step 15) look like one check with a flag, and they are not:
#
#   Covers          ancestry. The two runs' axes do *not* line up, and the branch
#                   points between them are what resolve that. No branch point means
#                   `NeedsEnrichment`, not a failure.
#   SameTimeRange   siblings, or any pair on one axis. There *is* no branch point to
#                   ask for, so axes which do not line up are a loud `Fail`: it is a
#                   question we can answer and the answer is no.
#
# So comparing two ranges directly on a shared calendar belongs to `SameTimeRange`, and
# folding it into `Covers` would lose the distinction between "misaligned, which is
# expected here" and "misaligned, which means something is wrong with the data".


class CoversNeedsATimeAxisError(ValueError):
    """
    Raised when a leaf can only select data which has no time axis
    """

    def __init__(
        self, role: str, intervals: Iterable[str], projects: Iterable[str]
    ) -> None:
        """
        Initialise the error

        Parameters
        ----------
        role
            Role of the leaf

        intervals
            The reporting intervals its query asks for

        projects
            The projects those intervals were judged against
        """
        self.role = role
        self.intervals = tuple(sorted(intervals))
        self.projects = tuple(sorted(projects))
        super().__init__(
            f"Leaf {role!r} has a `Covers` check and selects only "
            f"{readable_list(self.intervals)} data, which has no time axis in "
            f"{readable_list(self.projects)}. Coverage is a question about when the "
            "data is, so there is nothing for this check to judge: a fixed field is "
            "published once for a simulation rather than over time. Drop the check "
            "from this leaf, or widen its query -- a leaf which selects fixed fields "
            "among others is fine, and reports those candidates as failing when it is "
            "solved."
        )


class CoversModeError(ValueError):
    """
    Raised when a `Covers`' mode and its thresholds do not agree
    """

    def __init__(self, message: str) -> None:
        """
        Initialise the error

        Parameters
        ----------
        message
            What does not agree, and what to write instead
        """
        super().__init__(message)


class Covers(BaseModel):
    """
    One dataset in a lineage has to cover the span of another

    For example
    `Covers(role="control", mode="containment", pad=(TimeDelta(0, TimeStep.YEARS),
    TimeDelta(0, TimeStep.YEARS)))`
    requires each dataset's control to cover the dataset's span, which is what an
    anomaly from the control needs.

    Attach it to the leaf whose lineage it judges, or above it.

    **The two runs are lined up through their branch points.** `target`'s span is
    mapped onto `role`'s axis one branch at a time, so `role` has to be an ancestor of
    `target`. Coverage is then judged along the whole series: the run `role` holds has
    to span `target` *and* every parent between the two. For example, a ZEC experiment
    branches off 1pctCO2, which branches off piControl, so a control covering the ZEC
    run has to span from the ZEC run back through 1pctCO2.

    **Nothing is defaulted.** `mode` and `pad` both have to be stated, every
    time.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    reads_time_info: ClassVar[bool] = True
    """
    Tells the solver to load what is recorded about time

    See [reads_time_info][esmporium.requirements.reads_time_info]. A class variable,
    so it is not a field and is not part of a stored requirement.
    """

    role: str
    """
    The covering dataset, named as the lineage names it

    Usually the `role` of the lineage, e.g. `"control"`.
    `"self"` is the dataset which filled the leaf's role,
    `"chain.<i>"` a parent in between,
    and `"end"` is the last member of the lineage whatever its role.
    See [Lineage.index_of][esmporium.requirements.Lineage.index_of].
    """

    target: str = "self"
    """
    The covered dataset, named the same way as `role`

    The one thing here with a default, because it is role naming rather than part of
    the coverage question: almost every check is about the dataset which filled the
    leaf.
    """

    mode: Literal["containment", "overlap"]
    """
    Which coverage question is being asked

    - `"containment"` -- `role` has to hold everything `target` covers.
    - `"overlap"` -- `role` has to hold [min_overlap][(c).min_overlap] of data from the
      point the two line up, which is the window an anomaly actually uses, and
      `target` has to have that much data to overlap with.
    """

    min_overlap: TimeDelta | None = None
    """
    How much data from the alignment point `role` has to hold, in overlap mode

    Required in overlap mode and refused in containment mode. A *length*, not a
    time point, so the half-open convention does not touch it: `TimeDelta(100,
    TimeStep.MONTHS)` means one hundred months.

    Measured from the point the two series line up, and the data it has to overlap
    with is `target` and its parents taken together. So where `role` is further up
    than `target`'s own parent, a `target` shorter than this still meets it, as long as
    the parents in between fill the window.
    """

    # TODO future:
    # A string shorthand for the four `TimeDelta` fields --
    # `pad=("10 years", "10 years")`, `min_overlap="100 months"` --
    # via a `TimeDelta.parse` mirroring the `__str__` which
    # already exists, and a `BeforeValidator`. That is the "accept any style, store
    # one" move `accept_any_query_style` makes for queries. Deliberately not done yet:
    # one new way of spelling a length is enough for one change.
    pad: tuple[TimeDelta, TimeDelta] | None
    """
    How much `role` has to cover before and after the span it is compared against

    Required to be stated, and `None` says something specific: **nothing is required**,
    so the hard check is skipped entirely and only
    [ideal_pad][(c).ideal_pad] / [ideal_min_overlap][(c).ideal_min_overlap] are
    judged. That is a coherent thing to mean -- "the control should cover this, and
    there are workarounds if it does not" -- and is different from
    `pad=(TimeDelta(0, TimeStep.YEARS), TimeDelta(0, TimeStep.YEARS))`,
    which requires exact coverage with no padding.

    A constraint with `pad=None` and no ideal at all would require nothing, and is
    refused.
    """

    ideal_min_overlap: TimeDelta | None = None
    """
    How much data from the alignment point `role` should ideally hold

    If this is not met but [min_overlap][(c).min_overlap] is, the outcome is
    [Degraded][esmporium.requirements.Degraded]: the analysis can be run, with
    something to say in the write-up.
    """

    ideal_pad: tuple[TimeDelta, TimeDelta] | None = None
    """
    How much `role` should ideally cover before and after the span compared against

    `None` means "I have no ideal", which is why these two stay optional while the
    hard thresholds do not: it says exactly what it means rather than standing in for
    a decision nobody made. Where one ideal is given and the other is not, the
    unstated one falls back to the hard requirement, so the soft check is never looser
    than the hard one.
    """

    @model_validator(mode="after")
    def _thresholds_are_not_negative(self) -> Covers:
        # A `TimeDelta` can be negative, because the difference of two time points
        # can be. A length a requirement states cannot: data *before* a point is asked
        # for with `pad[0]`. A calendar on one is fine, and is judged against the data
        # when the check is evaluated -- see `_in_another_calendar`.
        for threshold in self._thresholds():
            if threshold.is_negative:
                raise NegativeLengthError(threshold)

        return self

    @model_validator(mode="after")
    def _thresholds_match_the_mode(self) -> Covers:
        # After the fields, so `mode` is available to name in the error. All three of
        # these are mistakes in the requirement rather than facts about any data, so
        # they are refused when the check is built rather than reported when it runs.
        if self.mode == "overlap" and self.min_overlap is None:
            msg = (
                "mode='overlap' needs `min_overlap`: how much data from the branch "
                "point the covering dataset has to hold is the whole question in "
                "overlap mode. For 'cover everything the other run covers', which "
                "cannot be written as a number, use mode='containment'."
            )
            raise CoversModeError(msg)

        if self.mode == "containment" and self.min_overlap is not None:
            msg = (
                f"mode='containment' takes no `min_overlap`, and got "
                f"{self.min_overlap}. Containment is 'cover everything the other run "
                "covers', so the length is the other run's extent rather than "
                "something to state. Use mode='overlap' to ask for a fixed window "
                "instead."
            )
            raise CoversModeError(msg)

        if (
            self.pad is None
            and self.ideal_pad is None
            and self.ideal_min_overlap is None
        ):
            msg = (
                "pad=None means nothing is required, so with no `ideal_pad` and no "
                "`ideal_min_overlap` this check requires nothing at all and would "
                "pass whatever the data. Either state the padding which is required, "
                "or state the ideal which is not met."
            )
            raise CoversModeError(msg)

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
            The query the leaf will be solved with, i.e. including any facets the
            requirement adds

        Raises
        ------
        CoversNeedsATimeAxisError
            Every dataset the query can select has no time axis
        """
        asked = set_facets(query)
        intervals = asked.get("reporting_interval")
        if not intervals:
            # A query which names no frequency can select anything, so there is
            # nothing to refuse on. The solve-time tier catches whatever it finds.
            return

        # Every project the query names, or -- where it names none, so the query spans
        # the archive -- every project we can answer for. Refusing then means the
        # interval has no time axis in all of them, which `fx` does.
        projects = asked.get("project") or tuple(
            sorted(projects_with_a_known_time_axis_vocabulary())
        )
        try:
            no_time_axis = all(
                has_no_time_axis(project, interval)
                for project in projects
                for interval in intervals
            )
        except UnknownProjectTimeAxisError:
            # We cannot say, so we do not refuse. Whether a project we know nothing
            # about has a time axis is not a question to answer by guessing, and the
            # solve-time tier will say so against the datasets it actually finds.
            return

        if no_time_axis:
            raise CoversNeedsATimeAxisError(role, intervals, projects)

    def evaluate(self, view: ConstraintView, catalogue: Catalogue) -> Outcome:
        """
        Evaluate whether every lineage in view meets the constraint

        Parameters
        ----------
        view
            The datasets chosen so far, and the chains behind them, with their time
            ranges and branch points loaded

        catalogue
            Not asked anything: what this check reads is on the entries and the
            lineages

        Returns
        -------
        :
            The worst outcome across the lineages in view, which is
            [Fail][esmporium.requirements.Fail] before
            [MissingFeature][esmporium.requirements.MissingFeature] before
            [NeedsEnrichment][esmporium.requirements.NeedsEnrichment] before
            [Degraded][esmporium.requirements.Degraded] before
            [Pass][esmporium.requirements.Pass]

            Every lineage is judged rather than the first failure ending it, so that a
            `NeedsEnrichment` names every dataset which has to be enriched and one
            call to the enricher clears the lot.

        Raises
        ------
        ValueError
            `role` or `target` is not in a lineage, or `role` is not an ancestor of
            `target`. Both are mistakes in the requirement, so they stop rather than
            being reported. Also raised when the lineages' branch points were not
            loaded, which is a bug in whatever built `view`.

        UnloadedTimeInfoError
            An entry's time ranges were not loaded, likewise a bug in whatever built
            `view`
        """
        if not view.lineages:
            return Fail("Covers needs a lineage, but none was resolved")

        unsupported = self._unsupported_spans()
        if unsupported:
            return MissingFeature(
                f"{readable_list([str(span) for span in unsupported], quote=False)} "
                "cannot be asked for yet: a requirement may be stated in years or "
                "months, and anything finer is not supported. This is a limit of "
                "how the requirement can be *written* rather than of which data we "
                "can judge "
                "-- daily and sub-daily datasets are judged fine, in years or months. "
                f"Please say you wanted it at {ISSUE_TRACKER_URL}."
            )

        outcomes: list[Outcome] = []
        for leaf_role, lineages in sorted(view.lineages.items()):
            subject = f"{view.prefix}{leaf_role}"
            outcomes.extend(self._judge(lineage, subject) for lineage in lineages)

        return _worst(outcomes)

    def _unsupported_spans(self) -> tuple[TimeDelta, ...]:
        """
        Get the thresholds stated in a unit we do not support yet

        Returns
        -------
        :
            Those of this check's spans which are finer than a month, in the order
            they are declared

            A decision about the API surface, and nothing to do with which data we
            can judge: see [evaluate][(c).evaluate]'s `MissingFeature` message.
        """
        return tuple(
            span for span in self._thresholds() if not span.step.is_calendar_free
        )

    def _thresholds(self) -> tuple[TimeDelta, ...]:
        """
        Get every length this check states

        Returns
        -------
        :
            The hard and the ideal overlap and padding which are stated, in the order
            they are declared
        """
        stated = [
            self.min_overlap,
            *(self.pad or ()),
            self.ideal_min_overlap,
            *(self.ideal_pad or ()),
        ]

        return tuple(span for span in stated if span is not None)

    def _judge(self, lineage: Lineage, subject: str) -> Outcome:
        """
        Judge one lineage

        Parameters
        ----------
        lineage
            The chain being judged, with its time ranges and branch points loaded

        subject
            Role path being judged, used in every message

        Returns
        -------
        :
            What this one lineage comes to

        Raises
        ------
        ValueError
            `role` or `target` is not in this lineage, or `role` is not an ancestor of
            `target`
        """
        members = lineage.members
        target_index = lineage.index_of(self.target)
        role_index = lineage.index_of(self.role)
        covering = members[role_index]

        self._check_is_an_ancestor(target_index, role_index)

        involved = self._involved(members, target_index, role_index)

        no_time_axis = self._datasets_with_no_time_axis(involved)
        if no_time_axis:
            described = readable_list(
                [f"#{entry.id} ({entry.reporting_interval})" for entry in no_time_axis],
                quote=False,
            )

            return Fail(
                f"{subject}: {described} "
                f"{'has' if len(no_time_axis) == 1 else 'have'} no time axis, so "
                "there is no span to cover or be covered. A fixed field is published "
                "once for a simulation rather than over time."
            )

        ranges = self._ranges(involved, subject)
        if isinstance(ranges, (Fail, MissingFeature, NeedsEnrichment)):
            return ranges

        # Before any branch point is asked for, deliberately: a gap is a definite
        # answer, so enriching first would cost a round trip and still fail.
        gapped = [
            entry
            for entry, each in zip(involved, ranges, strict=True)
            if not each.is_contiguous
        ]
        if gapped:
            described = readable_list([f"#{entry.id}" for entry in gapped], quote=False)

            found = (
                f"{described} has a gap in it -- its files do not fill the span they "
                "cover -- so coverage cannot be judged from its first and last step"
                if len(gapped) == 1
                else f"{described} have gaps in them -- their files do not fill the "
                "spans they cover -- so coverage cannot be judged from their first "
                "and last steps"
            )

            return Fail(
                f"{subject}: {found}. Treating a gapped range as continuous is how a "
                "missing decade is reported as covered."
            )

        branch_points = tuple(
            lineage.branch_points_of(index) for index in range(target_index, role_index)
        )
        aligned = self._align(branch_points, involved, ranges, subject)
        if not isinstance(aligned, _Alignment):
            return aligned

        aligned = replace_dataclass(
            aligned,
            assumptions=(*aligned.assumptions, *_source_notes(involved, ranges)),
        )

        return self._compare(
            covered=involved[0],
            covering=covering,
            have=ranges[-1].range,
            aligned=aligned,
            subject=subject,
        )

    def _involved(
        self, members: Sequence[CatalogueEntry], target_index: int, role_index: int
    ) -> tuple[CatalogueEntry, ...]:
        """
        Get the datasets this check reads, covered one first and covering one last

        That is the chain from the covered dataset up to the covering one, which is
        the series coverage is judged along. A member of the
        lineage below `target` or above `role` is no part of the question, so it is
        neither judged nor asked to be enriched.

        Parameters
        ----------
        members
            The lineage's members

        target_index
            Position of the covered dataset

        role_index
            Position of the covering dataset

        Returns
        -------
        :
            The covered dataset, any parents between the two, and the covering one
        """
        return tuple(members[target_index : role_index + 1])

    def _check_is_an_ancestor(self, target_index: int, role_index: int) -> None:
        """
        Check the covering dataset is one the covered one descends from

        Returns nothing: this is here to raise.

        Parameters
        ----------
        target_index
            Position of the covered dataset in the lineage

        role_index
            Position of the covering dataset

        Raises
        ------
        ValueError
            The covering dataset is not an ancestor of the covered one
        """
        if target_index >= role_index:
            msg = (
                f"{self.role!r} must be an ancestor of {self.target!r}: Covers lines "
                "the two up through the branch points between them"
            )
            raise ValueError(msg)

    def _datasets_with_no_time_axis(
        self, entries: Sequence[CatalogueEntry]
    ) -> tuple[CatalogueEntry, ...]:
        """
        Get which of the datasets involved have no time axis at all

        The second of the two tiers: one of these found among other candidates is
        reported rather than refusing the requirement.

        Parameters
        ----------
        entries
            The datasets this check is about

        Returns
        -------
        :
            Those with no time axis, in the order given
        """
        found = []
        for entry in entries:
            try:
                if has_no_time_axis(entry.project, entry.reporting_interval):
                    found.append(entry)
            except UnknownProjectTimeAxisError:
                continue

        return tuple(found)

    def _ranges(
        self,
        involved: Sequence[CatalogueEntry],
        subject: str,
    ) -> tuple[_Held, ...] | Fail | MissingFeature | NeedsEnrichment:
        """
        Get the range which answers for every dataset involved, or say why one does not

        Two passes. The first asks whether each dataset has any range a check could be
        judged on at all, and where one has none, *why* decides what to say, because
        asking the enricher for what it has already recorded would go round in a
        circle:

        - a status saying the data has no span (`fx`, a climatology): `Fail`;
        - its time bounds were read and gave nothing usable: `MissingFeature`;
        - its filenames were read and gave nothing usable (daily data):
          `NeedsEnrichment` for [TIME_BOUNDS][esmporium.requirements.MissingTimeFact];
        - nothing, or only its search record, was read:
          `NeedsEnrichment` for [TIME_RANGE][esmporium.requirements.MissingTimeFact].

        The second chooses **one kind of axis for the whole chain**, because a count of
        months cannot be lined up with a date. Natural axes when every dataset has a
        natural range which every length this check states
        [fits on][esmporium.datasets.fits_on], all counting in the same step, which is
        the usual case and needs no calendar arithmetic. Otherwise dated axes, for
        every dataset: six months on yearly data, say, or a monthly run against a
        yearly control. A dated range comes only from the time bounds, so a dataset
        without one is `NeedsEnrichment` for `TIME_BOUNDS`, or `MissingFeature` if its
        bounds were read and gave none.

        Parameters
        ----------
        involved
            The datasets this check reads, as
            [_involved][(c).Covers._involved] gives them

        subject
            Role path being judged, used in the message

        Returns
        -------
        :
            One range per dataset, in the order they were given and all on the same
            kind of axis, or the worst of the outcomes above, naming every dataset it
            applies to
        """
        records_of = [entry.recorded_time_ranges() for entry in involved]
        no_span: list[tuple[CatalogueEntry, str]] = []
        bounds_gave_nothing: list[tuple[CatalogueEntry, str]] = []
        needs_bounds: list[CatalogueEntry] = []
        unrecorded: list[CatalogueEntry] = []
        for entry, records in zip(involved, records_of, strict=True):
            # With no lengths, any range which could be judged at all.
            if preferred_time_range(records, wanted=()) is not None:
                continue

            terminal = sorted(
                status.value
                for status in {each.status for each in records} & NO_SPAN_STATUSES
            )
            read_bounds = sorted(
                each.status.value
                for each in records
                if each.source
                in (InformationSource.VARIABLE_VALUES, InformationSource.FIX)
            )
            if terminal:
                no_span.append((entry, readable_list(terminal)))
            elif read_bounds:
                bounds_gave_nothing.append((entry, readable_list(read_bounds)))
            elif any(each.source is InformationSource.FILENAME for each in records):
                needs_bounds.append(entry)
            else:
                unrecorded.append(entry)

        if no_span:
            return Fail(
                f"{subject}: "
                + "; ".join(
                    f"#{entry.id} was recorded as {statuses}"
                    for entry, statuses in no_span
                )
                + ", so there is no span to cover or be covered. A fixed field or a "
                "multi-year climatology describes a typical period rather than a run "
                "of data."
            )

        if bounds_gave_nothing:
            return MissingFeature(
                f"{subject}: "
                + "; ".join(
                    f"#{entry.id}'s time bounds were read and gave no range ({why})"
                    for entry, why in bounds_gave_nothing
                )
                + ". There is no cheaper source left to read, so this cannot be judged "
                f"yet. Please say you wanted it at {ISSUE_TRACKER_URL}, quoting the "
                "dataset."
            )

        needed: list[NeedsEnrichment] = []
        # Every one which is missing rather than the first, so that one run of the
        # enricher clears the lot.
        if unrecorded:
            unrecorded.sort(key=lambda entry: entry.id)
            listed = readable_list(
                [f"#{entry.id}" for entry in unrecorded], quote=False
            )
            needed.append(
                _needs(
                    subject,
                    f"nothing has recorded when {listed} "
                    f"{'is' if len(unrecorded) == 1 else 'are'}",
                    "its start and end come off its filenames, so this costs nothing "
                    "but has to be done once. A search record alone does not answer, "
                    "because it cannot see a gap between files",
                    unrecorded,
                    MissingTimeFact.TIME_RANGE,
                )
            )

        if needs_bounds:
            needs_bounds.sort(key=lambda entry: entry.id)
            listed = readable_list(
                [f"#{entry.id}" for entry in needs_bounds], quote=False
            )
            needed.append(
                _needs(
                    subject,
                    f"the filenames of {listed} give no count of months or years to "
                    "judge coverage on",
                    "the first and last time bounds of each file give one, for a few "
                    "requests per file",
                    needs_bounds,
                    MissingTimeFact.TIME_BOUNDS,
                )
            )

        if needed:
            return NeedsEnrichment(
                _joined(needed),
                inputs=tuple(each for outcome in needed for each in outcome.inputs),
            )

        return self._on_one_kind_of_axis(involved, records_of, subject)

    def _on_one_kind_of_axis(
        self,
        involved: Sequence[CatalogueEntry],
        records_of: Sequence[Sequence[TimeRangeRecord]],
        subject: str,
    ) -> tuple[_Held, ...] | MissingFeature | NeedsEnrichment:
        """
        Choose every dataset's range on natural axes if they answer, dated ones if not

        See [_ranges][(c).Covers._ranges] for the rule. Called once every dataset has
        some range a check could be judged on.

        Parameters
        ----------
        involved
            The datasets this check reads

        records_of
            Everything recorded about each one's range, in the same order

        subject
            Role path being judged, used in the message

        Returns
        -------
        :
            One range per dataset, all natural or all dated, or why the dated ones
            cannot be had
        """
        wanted = self._thresholds()
        natural = [
            preferred_time_range(
                [each for each in records if _is_natural(each)], wanted=wanted
            )
            for records in records_of
        ]
        chosen_natural = [each for each in natural if each is not None]
        steps = {
            each.range.axis.units.step
            for each in chosen_natural
            if each.range is not None
        }
        if len(chosen_natural) == len(involved) and len(steps) == 1:
            return tuple(_held(each) for each in chosen_natural)

        dated = [
            preferred_time_range(
                [each for each in records if not _is_natural(each)], wanted=wanted
            )
            for records in records_of
        ]
        if all(each is not None for each in dated):
            return tuple(_held(each) for each in dated if each is not None)

        why = _why_dated(involved, records_of, natural, wanted)
        missing = [
            (entry, records)
            for entry, records, each in zip(involved, records_of, dated, strict=True)
            if each is None
        ]
        read = sorted(
            (entry for entry, records in missing if _bounds_were_read(records)),
            key=lambda entry: entry.id,
        )
        if read:
            listed = readable_list([f"#{entry.id}" for entry in read], quote=False)
            return MissingFeature(
                f"{subject}: this has to be judged on dated axes, because {why}, and "
                f"{listed} {'has' if len(read) == 1 else 'have'} no dated range "
                "although the time bounds were read. Please say you wanted it at "
                f"{ISSUE_TRACKER_URL}, quoting the datasets."
            )

        unread = sorted((entry for entry, _ in missing), key=lambda entry: entry.id)
        listed = readable_list([f"#{entry.id}" for entry in unread], quote=False)
        return _needs(
            subject,
            f"this has to be judged on dated axes, because {why}, and nothing has "
            f"recorded {listed} on one",
            "the first and last time bounds of each file give a dated range, for a "
            "few requests per file",
            unread,
            MissingTimeFact.TIME_BOUNDS,
        )

    def _align(
        self,
        branch_points: Sequence[Sequence[BranchPoint]],
        involved: Sequence[CatalogueEntry],
        ranges: Sequence[_Held],
        subject: str,
    ) -> _Alignment | Outcome:
        """
        Put the covered dataset's span onto the covering dataset's axis

        Parameters
        ----------
        branch_points
            Every branch point recorded for each hop, covered one first

        involved
            The datasets this check reads, as [_involved][(c).Covers._involved] gives
            them

        ranges
            Their ranges, in the same order

        subject
            Role path being judged, used in every message

        Returns
        -------
        :
            The alignment point and the covered run's mapped `end_exclusive`, both as
            positions on the covering dataset's axis -- or why they could not be found
        """
        hops = self._hops(branch_points, involved, ranges, subject)
        if isinstance(hops, (NeedsEnrichment, MissingFeature)):
            return hops

        return _mapped_through(hops, subject)

    def _hops(
        self,
        branch_points: Sequence[Sequence[BranchPoint]],
        involved: Sequence[CatalogueEntry],
        ranges: Sequence[_Held],
        subject: str,
    ) -> tuple[_Hop, ...] | NeedsEnrichment | MissingFeature:
        """
        Get where each dataset involved branched from the next one up, on both clocks

        A branch point's `in_child` is used whenever it has one, whether the child's
        header published it or a fix set it. Where it has none, the child's project
        says what happens, through
        [branch_time_in_child_convention][esmporium.datasets.branch_time_in_child_convention]:
        a project which publishes it has simply not had it recorded yet, and one which
        does not (CMIP5) has its child's first time bound stand in for it, with that
        assumption carried into every message built on it.

        Parameters
        ----------
        branch_points
            Every branch point recorded for each hop, covered one first. The one on
            the axes the two runs' ranges were chosen on is used.

        involved
            The datasets this check reads, as [_involved][(c).Covers._involved] gives
            them

        ranges
            Their ranges, in the same order

        subject
            Role path being judged, used in the message

        Returns
        -------
        :
            One hop per pair of neighbours, so one fewer than there are datasets,
            covered one first -- or
            [MissingFeature][esmporium.requirements.MissingFeature] naming every child
            whose project's convention we do not know, or
            [NeedsEnrichment][esmporium.requirements.NeedsEnrichment] naming every
            dataset whose branch point is not recorded
        """
        hops: list[_Hop] = []
        unrecorded: list[CatalogueEntry] = []
        unknown: list[CatalogueEntry] = []
        for index, child in enumerate(involved[:-1]):
            parent = involved[index + 1]
            child_held, parent_held = ranges[index].range, ranges[index + 1].range
            point = branch_point_on(
                branch_points[index], child=child_held.axis, parent=parent_held.axis
            )
            if point is None:
                unrecorded.append(child)
                continue

            if point.in_child is not None:
                hops.append(
                    _Hop(
                        child=child,
                        parent=parent,
                        child_held=child_held,
                        parent_held=parent_held,
                        in_parent=point.in_parent,
                        in_child=point.in_child,
                    )
                )
                continue

            try:
                convention = branch_time_in_child_convention(child.project)
            except UnknownProjectBranchTimeInChildError:
                unknown.append(child)
                continue

            if convention is BranchTimeInChild.PUBLISHED:
                unrecorded.append(child)
                continue

            # `BranchTimeInChild.ASSUMED_FIRST_TIME_BOUND`: the run is taken to start at
            # its branch, so its own first time bound stands in for `in_child`.
            first = child_held.start
            hops.append(
                _Hop(
                    child=child,
                    parent=parent,
                    child_held=child_held,
                    parent_held=parent_held,
                    in_parent=point.in_parent,
                    in_child=first,
                    assumption=(
                        f"#{child.id} is {child.project}, which does not publish "
                        "`branch_time_in_child`, so it is assumed to be "
                        f"#{child.id}'s first time bound, {first}. If "
                        f"#{child.id}'s leading files are "
                        "missing, that is later than its branch; a fix which states "
                        "`branch_time_in_child` replaces this assumption."
                    ),
                )
            )

        # `MissingFeature` before `NeedsEnrichment`, for the reason `_worst` gives:
        # enriching will not make a convention we do not know into one we do.
        if unknown:
            unknown.sort(key=lambda entry: entry.id)
            one = len(unknown) == 1
            listed = readable_list([f"#{entry.id}" for entry in unknown], quote=False)
            projects = readable_list(sorted({entry.project for entry in unknown}))
            onto = "its parent's axis" if one else "their parents' axes"

            return MissingFeature(
                f"{subject}: {listed} {'is' if one else 'are'} from {projects}, and "
                "we do not know whether that publishes `branch_time_in_child`, or what "
                "to assume where it does not, so there is no way to put "
                f"{'its' if one else 'their'} data onto {onto}. Saying so is one "
                "line in `BRANCH_TIME_IN_CHILD_BY_PROJECT`, so please say you wanted "
                f"it at {ISSUE_TRACKER_URL}."
            )

        # Every one which is missing rather than the first, so that one run of the
        # enricher clears the lot.
        if unrecorded:
            unrecorded.sort(key=lambda entry: entry.id)
            listed = readable_list(
                [f"#{entry.id}" for entry in unrecorded], quote=False
            )

            return _needs(
                subject,
                f"nothing has recorded where {listed} branched from "
                f"{'its parent' if len(unrecorded) == 1 else 'their parents'}",
                "the runs are on different axes and the branch point is what lines "
                "them up. A CMIP6 or CMIP7 file header publishes both of its ends, "
                "and a CMIP5 branch time is published without units, so it needs a fix",
                unrecorded,
                MissingTimeFact.BRANCH_POINT,
            )

        return tuple(hops)

    def _compare(
        self,
        *,
        covered: CatalogueEntry,
        covering: CatalogueEntry,
        have: TimeRange,
        aligned: _Alignment,
        subject: str,
    ) -> Outcome:
        """
        Compare what the covering dataset holds against what is needed

        Parameters
        ----------
        covered
            The covered dataset, named when its own data is what falls short

        covering
            The covering dataset, named in every message

        have
            What it holds

        aligned
            Where the two runs line up and where the covered run ends, on `have`'s
            axis, and what the mapping assumed

        subject
            Role path being judged, used in every message

        Returns
        -------
        :
            `Fail` if the hard requirement is not met, `Degraded` if the ideal is not,
            `Pass` otherwise -- or `NeedsEnrichment` if the comparison needs a finer
            axis than the data is recorded on

            A threshold of years or months stated in a calendar the covering dataset
            is not in cannot be judged as written, and comes to `Fail` for the hard
            requirement and `Degraded` for the ideal.

            Every one but `NeedsEnrichment` names what the mapping assumed, a `Pass`
            included: an answer which rests on an assumption says so.
        """
        if self.pad is not None:
            met = _covers(have, aligned, self.min_overlap, self.pad)
            if not isinstance(met, _Window):
                return _not_judged(met, subject, covering, aligned, soft=False)

            if not met.covered:
                return Fail(
                    _with_assumptions(
                        self._described(
                            subject,
                            covered=covered,
                            covering=covering,
                            have=have,
                            needed=met,
                            padding=f"with padding {_described_pad(self.pad)}",
                            wanted="wanted",
                        ),
                        aligned.assumptions,
                    )
                )

        if self.ideal_min_overlap is None and self.ideal_pad is None:
            return _passed(subject, aligned.assumptions)

        # An unstated ideal falls back to the hard requirement, so the soft check is
        # never looser than the hard one -- an `ideal_min_overlap` on its own would
        # otherwise quietly drop the padding which *is* required.
        ideal_overlap = self.ideal_min_overlap or self.min_overlap
        ideal_pad = self.ideal_pad
        if ideal_pad is None:
            ideal_pad = self.pad or NO_PADDING

        ideally = _covers(have, aligned, ideal_overlap, ideal_pad)
        if not isinstance(ideally, _Window):
            return _not_judged(ideally, subject, covering, aligned, soft=True)

        if not ideally.covered:
            return Degraded(
                _with_assumptions(
                    self._described(
                        subject,
                        covered=covered,
                        covering=covering,
                        have=have,
                        needed=ideally,
                        padding=f"ideal padding {_described_pad(ideal_pad)} not met",
                        wanted="ideally wanted",
                    ),
                    aligned.assumptions,
                )
            )

        return _passed(subject, aligned.assumptions)

    def _described(  # noqa: PLR0913 - one argument per thing the message names
        self,
        subject: str,
        *,
        covered: CatalogueEntry,
        covering: CatalogueEntry,
        have: TimeRange,
        needed: _Window,
        padding: str,
        wanted: str,
    ) -> str:
        """
        Describe what fell short of what was wanted

        One spelling, used by both the hard and the soft message, because two would be
        free to drift and a reader comparing a `Fail` with a `Degraded` is comparing
        the same numbers. It names each of the two ways a window can fall short which
        applies, and only those:

        - the covering dataset does not hold the window, e.g.
          `tas: #2 covers [0, 200) and needs [90, 260), in years, with padding ...`;
        - the covered run stops before the overlap it is meant to supply, e.g.
          `tas: #1's data runs to 150 on #2's axis, short of the 100 years of overlap
          wanted from 100, which runs to 200, in years`.

        Parameters
        ----------
        subject
            Role path being judged

        covered
            The covered dataset

        covering
            The covering dataset

        have
            What the covering dataset holds

        needed
            What was wanted, on `have`'s axis

        padding
            What was said about padding, attached to the covering dataset's part

        wanted
            How the overlap was wanted, "wanted" or "ideally wanted"

        Returns
        -------
        :
            The description
        """
        units = needed.axis.units
        overlap_end = None if needed.overlap_end is None else needed.overlap_end.value
        parts = []
        if not needed.held:
            parts.append(
                f"#{covering.id} covers [{have.start.value}, "
                f"{have.end_exclusive.value}) and needs [{needed.start.value}, "
                f"{needed.end_exclusive.value}), in {units}, {padding}"
            )

        if not needed.overlap_supplied:
            parts.append(
                f"#{covered.id}'s data runs to {needed.covered_end.value} on "
                f"#{covering.id}'s axis, short of the {needed.overlap} of overlap "
                f"{wanted} from {needed.anchor.value}, which runs to "
                f"{overlap_end}, in {units}"
            )

        return f"{subject}: {'; and '.join(parts)}"


def _why_dated(
    involved: Sequence[CatalogueEntry],
    records_of: Sequence[Sequence[TimeRangeRecord]],
    natural: Sequence[TimeRangeRecord | None],
    wanted: Sequence[TimeDelta],
) -> str:
    """
    Say why a chain could not be judged on natural axes

    Parameters
    ----------
    involved
        The datasets the check reads

    records_of
        Everything recorded about each one's range

    natural
        The natural range chosen for each, `None` where none fits `wanted`

    wanted
        The lengths the check states

    Returns
    -------
    :
        The reason, as a clause, naming the datasets it is about
    """
    no_natural = [
        f"#{entry.id}"
        for entry, records in zip(involved, records_of, strict=True)
        if not any(_is_natural(each) and each.can_answer(()) for each in records)
    ]
    if no_natural:
        one = len(no_natural) == 1
        return (
            f"{readable_list(no_natural, quote=False)} "
            f"{'has' if one else 'have'} no range counted in months or years"
        )

    unfit: list[str] = []
    lengths: dict[str, None] = {}
    for entry, records, chosen in zip(involved, records_of, natural, strict=True):
        if chosen is not None:
            continue

        unfit.append(f"#{entry.id}")
        counted = preferred_time_range(
            [each for each in records if _is_natural(each)], wanted=()
        )
        if counted is not None and counted.range is not None:
            axis = counted.range.axis
            lengths.update(
                dict.fromkeys(str(each) for each in wanted if not fits_on(each, axis))
            )

    if unfit:
        one = len(unfit) == 1
        return (
            f"{readable_list(list(lengths), quote=False)} "
            f"{'does' if len(lengths) == 1 else 'do'} not fit on the count of steps "
            f"{readable_list(unfit, quote=False)} {'is' if one else 'are'} recorded on"
        )

    return "the datasets count time in different steps"


def _is_natural(record: TimeRangeRecord) -> bool:
    """Determine whether a record's range is on a natural axis"""
    return record.range is not None and record.range.axis.units.is_natural


def _bounds_were_read(records: Iterable[TimeRangeRecord]) -> bool:
    """Determine whether any of a version's records came off its time bounds or a fix"""
    return any(
        each.source in (InformationSource.VARIABLE_VALUES, InformationSource.FIX)
        for each in records
    )


def _held(record: TimeRangeRecord) -> _Held:
    """
    Get what one dataset holds, from the record which answers for it

    Raises
    ------
    ValueError
        The record cannot answer at all, which the choosing rules out, so this is a bug
    """
    if record.range is None or record.is_contiguous is None:
        msg = f"{record} was chosen to answer and holds no range to answer with."
        raise ValueError(msg)

    return _Held(range=record.range, is_contiguous=record.is_contiguous, record=record)


@dataclass(frozen=True)
class _Held:
    """
    What one dataset holds, as the record which answered for it gives it
    """

    range: TimeRange
    """The half-open range, on the axis it was recorded on"""

    is_contiguous: bool
    """Whether the version's files fill it"""

    record: TimeRangeRecord
    """The record it was read off, for its source and assumption"""


def _source_notes(
    involved: Sequence[CatalogueEntry], ranges: Sequence[_Held]
) -> tuple[str, ...]:
    """
    Say what the ranges an answer was judged on rest on, where it is worth checking

    Parameters
    ----------
    involved
        The datasets the check read

    ranges
        What each was judged to hold, in the same order

    Returns
    -------
    :
        One sentence per kind of thing worth knowing, naming every dataset it applies
        to, or nothing when every range came off its time bounds, or a fix, with no
        widening
    """
    from_filenames = [
        f"#{entry.id}"
        for entry, held in zip(involved, ranges, strict=True)
        if held.record.source is InformationSource.FILENAME
    ]
    widened = [
        f"#{entry.id}"
        for entry, held in zip(involved, ranges, strict=True)
        if held.record.assumption is Assumption.PART_STEPS_COUNT_AS_COVERED
    ]

    notes: list[str] = []
    if from_filenames:
        one = len(from_filenames) == 1
        notes.append(
            f"The {'range' if one else 'ranges'} of "
            f"{readable_list(from_filenames, quote=False)} "
            f"{'comes' if one else 'come'} from filenames only, which assume each "
            "file's last step is one reporting interval long; enrich "
            f"{'it' if one else 'them'} with "
            "`sources={InformationSource.VARIABLE_VALUES}` to check against the time "
            "bounds."
        )

    if widened:
        notes.append(
            f"{readable_list(widened, quote=False)}'s time bounds start or end part "
            f"way through a step, and that step is counted as covered."
        )

    return tuple(notes)


@dataclass(frozen=True)
class _Hop:
    """
    One branch of the series: a child, its parent, and the instant it branched

    The branch point with `in_child` settled, so the mapping never has to ask where
    it came from, together with the data each run holds, so every check on the hop
    has what it compares against to hand.
    """

    child: CatalogueEntry
    """The run which branched"""

    parent: CatalogueEntry
    """The run it branched from"""

    child_held: TimeRange
    """What the child holds, on its own recorded axis"""

    parent_held: TimeRange
    """What the parent holds, on its own recorded axis"""

    in_parent: TimePoint
    """Where it branched, read off the parent's axis"""

    in_child: TimePoint
    """Where it branched, read off the child's axis"""

    assumption: str | None = None
    """
    What `in_child` rests on when it was not published or fixed, as a sentence for a
    message, or `None` when it was
    """

    def onto_parent(self, point_in_child: TimePoint) -> TimePoint:
        """
        Get the same instant as a time point on the child's axis, read off the parent's

        `point_in_child.delta_from(in_child)` is how far after the branch the point is,
        counted in the child's steps. The same length after `in_parent`, counted in the
        parent's steps, is the same instant. The child's epoch cancels in the
        subtraction, so the two axes may start counting from different dates; the
        length is read in the parent's steps and calendar, so those have to be the
        child's.

        Parameters
        ----------
        point_in_child
            The time point, on the child's axis

        Returns
        -------
        :
            The same instant, on the parent's axis

        Raises
        ------
        MismatchedTimeAxisError
            `point_in_child` is not on the child's axis, or the child and the
            parent count in a different step or calendar, which
            [_mapped_through][(m)._mapped_through] rules out before mapping, so this
            is a bug
        """
        branch_in_parent, branch_in_child = self.in_parent, self.in_child

        if not point_in_child.axis.is_comparable_with(branch_in_child.axis):
            raise MismatchedTimeAxisError(point_in_child.axis, branch_in_child.axis)

        if not _lengths_cross(branch_in_child.axis, branch_in_parent.axis):
            raise MismatchedTimeAxisError(branch_in_child.axis, branch_in_parent.axis)

        return branch_in_parent.plus(point_in_child.delta_from(branch_in_child))


def _lengths_cross(child: TimeAxis, parent: TimeAxis) -> bool:
    """
    Determine whether a length counted on one axis means the same on another

    Parameters
    ----------
    child
        The axis the length is counted on

    parent
        The axis it is read on

    Returns
    -------
    :
        `True` if both count in the same step, both or neither from an epoch, and in
        the same calendar. The epochs themselves may differ, because a length has
        none.

    Notes
    -----
    Stricter than [TimePoint.plus][esmporium.datasets.TimePoint.plus] on
    purpose. That would walk a number of days measured in one calendar along an axis
    in another, because a day is a day in every calendar. For a branch, though,
    "the same distance after the branch" means one of two things once the calendars
    differ, and they come apart:

    - the same *elapsed model time*: walk the days. A `noleap` child's
      2050-01-01 is 73000 days after a 1850-01-01 branch, which on a `standard`
      parent is 2049-11-13;
    - the same *calendar date*, so the same point in the seasonal cycle: walk the
      years, which lands on 2050-01-01.

    That is 49 days apart after 200 years (about three years for a `360_day` child),
    and an anomaly against a window of the parent's annual means would carry the
    difference. Which one a user means is a decision for `Covers` to make
    explicitly, so until it does a different calendar is
    `MISSING_FEATURE_PLEASE_RAISE_ISSUE`, from [_uncrossable][(m)._uncrossable],
    rather than whichever the arithmetic happens to give.
    """
    return (
        child.units.step is parent.units.step
        and child.units.is_natural == parent.units.is_natural
        and child.calendar == parent.calendar
    )


@dataclass(frozen=True)
class _Alignment:
    """
    Where two runs line up, once the covered one has been mapped

    A type rather than a pair of numbers so that
    [_align][(c).Covers._align] can answer either this or an outcome and the caller
    can tell which it got by name.
    """

    anchor: TimePoint
    """
    Where the series line up, on the covering dataset's axis

    Where the run directly below the covering dataset branched off it, which is the
    first instant of the series below it that runs alongside the covering dataset.
    """

    covered_end: TimePoint
    """The covered run's `end_exclusive`, on the covering dataset's axis"""

    assumptions: tuple[str, ...] = ()
    """
    What the mapping assumed rather than read, one sentence each

    Carried into every message built on this alignment.
    """

    def __post_init__(self) -> None:
        """
        Check both positions are on the same axis

        Raises
        ------
        MismatchedTimeAxisError
            They are not, which the mapping rules out, so this is a bug
        """
        if not self.anchor.axis.is_comparable_with(self.covered_end.axis):
            raise MismatchedTimeAxisError(self.anchor.axis, self.covered_end.axis)


# TODO future:
# Other anchors are coherent and not supported. "piControl has to overlap my scenario,
# and I do not care about the historical run it came through" is anchored at the covered
# run's own mapped start rather than at the bottom of the chain, and `min_overlap`
# could be wanted from either. Saying which is a field on `Covers`, so both wait for
# somebody to ask for one.
def _mapped_through(hops: Sequence[_Hop], subject: str) -> _Alignment | Outcome:
    """
    Map the covered run onto the covering dataset's axis, one branch at a time

    Every run counts time on its own axis, a ruler with its own zero, so the same
    instant reads a different number off each. Here, every axis counts days in the
    same calendar, from a different date:

    ```text
                          historical      ssp585            ssp585's end
                          branches        branches          (what is carried up)
                              │               │                 │
      piControl's axis    0 ──┼───────────────┼─────────────────┼──►
      (days since 0001)    182500          242725            274115
                              │               │                 │
      historical's axis       0 ──────────────┼─────────────────┼──►
      (days since 1850)                     60225             91615
                                              │                 │
      ssp585's axis                           0 ────────────────┼──►
      (days since 2015)                                       31390
    ```

    31390, 91615 and 274115 are the same instant. Each hop reads it off the next axis
    up, with [_Hop.onto_parent][(m)._Hop.onto_parent], until it is on the covering
    dataset's. The alignment point is where the run directly below the covering
    dataset branched off it, 182500 here.

    Everything which can stop the mapping is checked first, in the order the outcomes
    rank (see [_worst][(m)._worst]):

    1. [_ends_off_their_runs][(m)._ends_off_their_runs]: `Fail` if a branch point is
       not on its own runs' axes;
    2. [_broken_joins][(m)._broken_joins]: `Fail` if the series does not join up;
    3. [_uncrossable][(m)._uncrossable]: `MissingFeature` if a child and its parent
       count time in ways a length cannot cross between.

    Parameters
    ----------
    hops
        Where each dataset branched from the next one up, covered one first

    subject
        Role path being judged, used in every message

    Returns
    -------
    :
        The alignment point and the covered run's mapped `end_exclusive`, on the
        covering dataset's axis -- or the first of the outcomes above which applies
    """
    off_their_runs = _ends_off_their_runs(hops, subject)
    if off_their_runs is not None:
        return off_their_runs

    broken = _broken_joins(hops, subject)
    if broken is not None:
        return broken

    uncrossable = _uncrossable(hops, subject)
    if uncrossable is not None:
        return uncrossable

    covered_end = hops[0].child_held.end_exclusive
    for hop in hops:
        covered_end = hop.onto_parent(covered_end)

    return _Alignment(
        anchor=hops[-1].in_parent,
        covered_end=covered_end,
        assumptions=tuple(hop.assumption for hop in hops if hop.assumption is not None),
    )


def _ends_off_their_runs(hops: Sequence[_Hop], subject: str) -> Fail | None:
    """
    Check each end of every branch point is on its own run's recorded axis

    One on any other axis is the data disagreeing with itself rather than a question
    about alignment, so it is loud, per settled decision 11.

    Parameters
    ----------
    hops
        Where each dataset branched from the next one up, covered one first

    subject
        Role path being judged, used in the message

    Returns
    -------
    :
        `Fail` naming the first end which is off its run's axis, or `None` if none is
    """
    for hop in hops:
        if not hop.in_parent.axis.is_comparable_with(hop.parent_held.axis):
            return Fail(_off_its_axis(subject, hop, "parent"))

        if not hop.in_child.axis.is_comparable_with(hop.child_held.axis):
            return Fail(_off_its_axis(subject, hop, "child"))

    return None


def _broken_joins(hops: Sequence[_Hop], subject: str) -> Fail | None:
    """
    Check the series joins up, on both sides of every branch

    Coverage is judged along the whole series, and a break anywhere in it leaves a hole
    no amount of covering can fill. The two sides of a join ask **different**
    questions, so they use different comparisons:

    ```text
                      the parent's data has to run UP TO the branch
      parent   ═══════════════════════╡
                                      ▲ the branch
                                      ╞═══════════════════════   child
                                      the child's data has to run FROM the branch

      child side:   child_held.holds(in_child)
                    start <= in_child <  end_exclusive    holds the branch step
      parent side:  parent_held.runs_up_to(in_parent)
                    start <= in_parent <= end_exclusive   may stop exactly there
    ```

    - **Child side, `<`**: the child has to hold the step it branched at. One whose
      data starts later is missing its leading files.
    - **Parent side, `<=`**: the parent's data has to reach the branch, and reaching it
      exactly is a seamless join. `ssp585` branches off `historical` at 2015-01-01,
      which is `historical`'s `end_exclusive`: the first instant *after* its data.
      With `<` there, every scenario chained through `historical` would read as broken.

    The parent side is checked for the runs in between only. The join onto the covering
    dataset itself is left out, because whether *it* holds data at the alignment point
    is the coverage question [_compare][(m).Covers._compare] answers, with the window
    it needed in the message -- and there, a covering run which stops exactly at the
    branch has nothing to overlap with, so it is not enough.

    Parameters
    ----------
    hops
        Where each dataset branched from the next one up, covered one first

    subject
        Role path being judged, used in the message

    Returns
    -------
    :
        `Fail` naming every broken join, so that one look finds them all, or `None` if
        there are none
    """
    broken: list[str] = []
    for hop in hops:
        # `<=` at the top, on purpose: a parent which stops exactly where its child
        # branched joins up. See the diagram above.
        if hop is not hops[-1] and not hop.parent_held.runs_up_to(hop.in_parent):
            broken.append(
                f"#{hop.child.id} branched from #{hop.parent.id} at "
                f"{hop.in_parent.value}, outside #{hop.parent.id}'s data, which runs "
                f"from {hop.parent_held.start.value} up to "
                f"{hop.parent_held.end_exclusive.value}"
            )

        # `<` at the top, on purpose: the child has to hold the step it branched at.
        if not hop.child_held.holds(hop.in_child):
            broken.append(
                f"#{hop.child.id} branched at {hop.in_child.value} on its own axis, "
                f"which is outside the [{hop.child_held.start.value}, "
                f"{hop.child_held.end_exclusive.value}) it holds"
            )

    if not broken:
        return None

    return Fail(
        f"{subject}: {readable_list(broken, quote=False)}. Coverage is judged "
        "along the whole series from the covering dataset down, so a run which "
        "branched where it or its parent has no data breaks it."
    )


def _uncrossable(hops: Sequence[_Hop], subject: str) -> MissingFeature | None:
    """
    Check a length after each branch can be read off the parent's axis as it stands

    Parameters
    ----------
    hops
        Where each dataset branched from the next one up, covered one first

    subject
        Role path being judged, used in the message

    Returns
    -------
    :
        `MissingFeature` for the first child and parent which count in a different
        step, one from an epoch and one not, or in a different calendar, or `None`
        if every length crosses as it stands
    """
    for hop in hops:
        child, parent = hop.in_child.axis, hop.in_parent.axis
        if child.units.step is not parent.units.step:
            return MissingFeature(
                f"{subject}: #{hop.child.id} reports every "
                f"{child.units.step.value.rstrip('s')} and #{hop.parent.id} every "
                f"{parent.units.step.value.rstrip('s')}, and comparing a run against "
                "a parent at a different frequency is not supported yet. It is a "
                "fair thing to want -- the two spans are the same lengths written in "
                "different units -- so please say you wanted it at "
                f"{ISSUE_TRACKER_URL}."
            )

        if child.units.is_natural != parent.units.is_natural:
            natural, dated = (
                (hop.child, hop.parent)
                if child.units.is_natural
                else (hop.parent, hop.child)
            )

            return MissingFeature(
                f"{subject}: #{natural.id} counts {child.units.step.value} as a plain "
                f"ordinal and #{dated.id} counts them from a date, and lining up a "
                "run with a parent counted the other way is not supported yet. "
                "Placing one on the other's axis is a conversion the enricher makes "
                "when it records the branch point, so please say you wanted it at "
                f"{ISSUE_TRACKER_URL}."
            )

        # Strict on purpose, as `TimeAxis.is_comparable_with` is: some models use
        # different calendars for a control and its experiments, and whether that
        # matters depends on the data, so any loosening has to say which case it
        # allows rather than dropping the check.
        if child.calendar != parent.calendar:
            return MissingFeature(
                f"{subject}: #{hop.child.id} is in calendar {child.calendar!r} and "
                f"#{hop.parent.id} in {parent.calendar!r}, and lining up a run with a "
                "parent in a different calendar is not supported yet. Whether it "
                "matters depends on the data -- monthly data rarely cares which "
                "calendar each run used, and daily data does -- so please say you "
                f"wanted it at {ISSUE_TRACKER_URL}."
            )

    return None


def _off_its_axis(subject: str, hop: _Hop, end: Literal["parent", "child"]) -> str:
    """
    Say that one end of a branch point is not on the axis of the run it belongs to

    Parameters
    ----------
    subject
        Role path being judged

    hop
        The branch whose point it is

    end
        Which end of the branch point it is

    Returns
    -------
    :
        The message
    """
    run, at, held = (
        (hop.parent, hop.in_parent, hop.parent_held)
        if end == "parent"
        else (hop.child, hop.in_child, hop.child_held)
    )

    return (
        f"{subject}: the {end} end of #{hop.child.id}'s branch point is {at}, but "
        f"#{run.id}'s own data is on a {held.axis.units} axis in calendar "
        f"{held.axis.calendar!r}. The two have to be the same axis for the branch "
        "point to mean anything."
    )


def _with_assumptions(message: str, assumptions: Sequence[str]) -> str:
    """
    Add what an answer assumed to its message

    Parameters
    ----------
    message
        The answer

    assumptions
        What it rests on, one sentence each

    Returns
    -------
    :
        `message`, followed by every assumption
    """
    if not assumptions:
        return message

    return f"{message}. {' '.join(assumptions)}"


def _passed(subject: str, assumptions: Sequence[str]) -> Pass:
    """
    Say that the check passed, and what that rests on

    Parameters
    ----------
    subject
        Role path being judged

    assumptions
        What the answer assumed rather than read, one sentence each

    Returns
    -------
    :
        A `Pass`, whose message names every assumption, or is empty when there are none
    """
    if not assumptions:
        return Pass()

    return Pass(f"{subject}: {' '.join(assumptions)}")


@dataclass(frozen=True)
class _Window:
    """
    The window a comparison asked for, and whether it was covered

    A type rather than a tuple so that the things it carries are named where they are
    read, which is in two message formats and one `if`. A window can fall short in two
    separate ways, and each is kept so the message can say which:

    - the **covering** dataset does not hold all of the window (`held`);
    - in overlap mode, the **covered** run's data stops before the overlap it is meant
      to supply does (`overlap_supplied`).
    """

    start: TimePoint
    """First step which has to be covered, on `axis`"""

    end_exclusive: TimePoint
    """First step after the last which has to be covered, on `axis`"""

    axis: TimeAxis
    """The covering dataset's recorded axis, which every time point here is on"""

    held: bool
    """Whether the covering dataset holds all of `[start, end_exclusive)`"""

    anchor: TimePoint
    """The alignment point, where any overlap is counted from"""

    covered_end: TimePoint
    """The covered run's `end_exclusive`, read off `axis`"""

    overlap: TimeDelta | None
    """The overlap wanted from `anchor`, or `None` in containment mode"""

    overlap_end: TimePoint | None
    """Where that overlap ends, or `None` in containment mode"""

    @property
    def overlap_supplied(self) -> bool:
        """
        Whether the covered run has data all the way through the overlap

        Returns
        -------
        :
            `True` in containment mode, which asks for no overlap, and otherwise
            `True` if `covered_end >= overlap_end`
        """
        return self.overlap_end is None or self.overlap_end.is_at_or_before(
            self.covered_end
        )

    @property
    def covered(self) -> bool:
        """
        Whether nothing falls short

        Returns
        -------
        :
            `True` if the covering dataset holds the window and the covered run
            supplies the overlap
        """
        return self.held and self.overlap_supplied


def _covers(
    have: TimeRange,
    aligned: _Alignment,
    min_overlap: TimeDelta | None,
    pad: tuple[TimeDelta, TimeDelta],
) -> _Window | NeedsEnrichment | _InAnotherCalendar:
    """
    Determine whether one span covers what is needed, with padding

    The one piece of arithmetic, serving both modes with the upper bound swapped:

    ```text
                         BP
                          │
      covering     |──────┼───────────────|
                          │
      covered             |═══════════════════════════|
                          │
             ◄── pad[0] ──┤◄──── needed ────►├ pad[1] ►
    ```

    where `needed` ends at `anchor + min_overlap` in overlap mode and at the covered
    run's own end in containment mode.

    Parameters
    ----------
    have
        What the covering dataset holds

    aligned
        Where the two runs line up, and the covered run's mapped `end_exclusive`

    min_overlap
        How much data from `anchor` is wanted, or `None` for containment

    pad
        How much is wanted before and after that

    Returns
    -------
    :
        The window which was needed and whether it is covered, or
        [NeedsEnrichment][esmporium.requirements.NeedsEnrichment] if `have`'s dated
        axis does not know its calendar or epoch, or
        [_InAnotherCalendar][(m)._InAnotherCalendar] if a threshold is years or
        months stated in a calendar other than `have`'s

    Raises
    ------
    MismatchedTimeAxisError
        `aligned` is not on `have`'s axis, which the mapping rules out, so this is a
        bug

    ValueError
        A threshold does not fit on `have`'s axis, which choosing the range with the
        thresholds as `wanted` rules out, so this is a bug too

    MissingCalendarsExtraError
        A threshold has to be walked along a dated axis, which needs `cftime`, and it
        is not installed. An environment problem rather than a fact about the data,
        so it is raised rather than reported.

    Notes
    -----
    The window is **anchored** at the alignment point rather than free to slide inside
    the overlap. A sliding window passes cases where the covering run does not reach
    the alignment point at all, and there is no data there to take an anomaly against.
    """
    # Everything below moves along, and compares against, `have`'s axis.
    if not aligned.anchor.axis.is_comparable_with(have.axis):
        raise MismatchedTimeAxisError(have.axis, aligned.anchor.axis)

    anchor, covered_end = aligned.anchor, aligned.covered_end

    unfit = [
        span
        for span in (min_overlap, *pad)
        if span is not None and not fits_on(span, have.axis)
    ]
    if unfit:
        msg = (
            f"{readable_list([str(span) for span in unfit], quote=False)} cannot be "
            f"placed on a {have.axis.units} axis, and the range was chosen as one "
            "they fit on."
        )
        raise ValueError(msg)

    try:
        needed_end = (
            anchor.plus(min_overlap) if min_overlap is not None else covered_end
        )
        start = anchor.plus(pad[0].negated())
        end_exclusive = needed_end.plus(pad[1])
    except (UnknownCalendarError, NoEpochError) as error:
        # A dated axis which does not know its calendar, which is what a range placed
        # on one before any header was read looks like. `MissingCalendarsExtraError`
        # is deliberately *not* caught: an uninstalled extra is an environment problem
        # rather than a fact about the data, so it must not become a solve status.
        return NeedsEnrichment(str(error))
    except DeltaCalendarMismatchError as error:
        # The requirement stated a length in one calendar and the data is in
        # another. Raised partway through the solve, because that is the first
        # point at which the data's calendar is known, and returned as what it means
        # for this lineage rather than stopping the solve.
        return _InAnotherCalendar(threshold=error.delta, axis=error.axis)

    # In overlap mode there also has to *be* that much data to overlap with, which
    # `_Window.overlap_supplied` checks as positions, so that a length never has to be
    # turned into a count. What has to reach the far edge of the window is the series
    # from the anchor down, so with a run or two in between it is not the covered
    # run's own extent.
    return _Window(
        start=start,
        end_exclusive=end_exclusive,
        axis=have.axis,
        held=(
            have.start.is_at_or_before(start)
            and end_exclusive.is_at_or_before(have.end_exclusive)
        ),
        anchor=anchor,
        covered_end=covered_end,
        overlap=min_overlap,
        overlap_end=needed_end if min_overlap is not None else None,
    )


@dataclass(frozen=True)
class _InAnotherCalendar:
    """
    A threshold of years or months stated in a calendar the data is not in
    """

    threshold: TimeDelta
    """The threshold, which names its calendar"""

    axis: TimeAxis
    """The covering dataset's axis, in another calendar"""


def _not_judged(
    why: NeedsEnrichment | _InAnotherCalendar,
    subject: str,
    covering: CatalogueEntry,
    aligned: _Alignment,
    *,
    soft: bool,
) -> Outcome:
    """
    Say why a window could not be judged, as the outcome it comes to

    Parameters
    ----------
    why
        What [_covers][(m)._covers] gave back instead of a window

    subject
        Role path being judged

    covering
        The covering dataset

    aligned
        Where the two runs line up, and what that assumed

    soft
        Whether this was the ideal rather than the hard requirement

    Returns
    -------
    :
        `NeedsEnrichment` if the covering dataset's calendar is not known yet.
        If a threshold is stated in a calendar the data is not in, `Fail` for the
        hard requirement and `Degraded` for the ideal, as a threshold which is not
        met would be: enriching will not change which calendar the data is in.
    """
    if isinstance(why, NeedsEnrichment):
        return _needs(
            subject,
            why.message,
            "a file header gives the calendar and the time units, and the "
            "comparison is exact once it has them",
            (covering,),
            MissingTimeFact.CALENDAR,
        )

    message = _with_assumptions(
        _in_another_calendar(subject, covering, why), aligned.assumptions
    )

    return Degraded(message) if soft else Fail(message)


def _in_another_calendar(
    subject: str, covering: CatalogueEntry, found: _InAnotherCalendar
) -> str:
    """
    Say that a threshold is stated in a calendar the covering dataset is not in

    Parameters
    ----------
    subject
        Role path being judged

    covering
        The covering dataset

    found
        The threshold, and the axis it could not be applied on

    Returns
    -------
    :
        The message
    """
    threshold = found.threshold

    return (
        f"{subject}: {threshold} is stated in calendar {threshold.calendar!r}, and "
        f"#{covering.id}'s data is in calendar {found.axis.calendar!r}. How long a "
        "year or a month is, is where calendars disagree, so the requirement cannot "
        "be judged against this data as it is written. For the same number of "
        f"{threshold.step.value} in any calendar, state it with "
        "`.in_any_calendar()`; for the same number of days, where its calendar fixes "
        "them, with `.in_steps(TimeStep.DAYS)`"
    )


def _described_pad(pad: tuple[TimeDelta, TimeDelta]) -> str:
    """
    Describe a pair of padding spans for a message a person is going to read

    Parameters
    ----------
    pad
        The padding before and after

    Returns
    -------
    :
        The two, e.g. `(10 years, 10 years)`
    """
    return f"({pad[0]}, {pad[1]})"


def _needs(
    subject: str,
    what: str,
    remedy: str,
    entries: Iterable[CatalogueEntry],
    missing: MissingTimeFact,
) -> NeedsEnrichment:
    """
    Say that a fact has to be recorded before this can be judged

    One spelling for all three facts, so that every `NeedsEnrichment` a `Covers`
    produces reads the same way: what is not recorded, what recording it takes, and
    then the inputs to hand the enricher.

    Parameters
    ----------
    subject
        Role path being judged

    what
        What is not recorded

    remedy
        What recording it would take, which is the actionable half

    entries
        The datasets which have to be enriched

    missing
        Which fact is missing

    Returns
    -------
    :
        The outcome, carrying one input per dataset
    """
    return NeedsEnrichment(
        f"{subject}: {what}, so whether it is covered is not yet known rather than "
        f"known to be no -- {remedy}. Run the enricher over "
        "`result.enrich_by_id_inputs` and solve again.",
        inputs=tuple(
            EnrichmentInput(dataset_version_id=entry.id, missing=missing)
            for entry in entries
        ),
    )


# A note on precedence, which the function below spells out in order. `Fail` leads
# because it is the only definite one: a lineage which definitely is not covered cannot
# be made covered by enriching a different lineage, so the failure is the honest
# headline. `NeedsEnrichment` sits below `MissingFeature` for the same reason it does in
# the solver's own priority -- enriching will not make an unsupported requirement
# supported -- and `Degraded` last, because it is the only one which still passes.
def _worst(outcomes: Sequence[Outcome]) -> Outcome:
    """
    Reduce one outcome per lineage to one outcome for the check

    Parameters
    ----------
    outcomes
        One outcome per lineage judged

    Returns
    -------
    :
        The worst of them, with the messages of every outcome of that kind joined

        `NeedsEnrichment` is the one which really has to be joined rather than picked
        from: its whole value is that one call to the enricher clears every dataset
        the solve could not judge, so every input has to survive.
    """
    failed = [outcome for outcome in outcomes if isinstance(outcome, Fail)]
    if failed:
        return Fail(_joined(failed))

    unsupported = [
        outcome for outcome in outcomes if isinstance(outcome, MissingFeature)
    ]
    if unsupported:
        return MissingFeature(_joined(unsupported))

    needed = [outcome for outcome in outcomes if isinstance(outcome, NeedsEnrichment)]
    if needed:
        inputs: dict[EnrichmentInput, None] = {}
        for outcome in needed:
            inputs.update(dict.fromkeys(outcome.inputs))

        return NeedsEnrichment(_joined(needed), inputs=tuple(inputs))

    degraded = [outcome for outcome in outcomes if isinstance(outcome, Degraded)]
    if degraded:
        return Degraded(_joined(degraded))

    # A pass can carry what it assumed, and that has to survive as well.
    commented = [
        outcome for outcome in outcomes if isinstance(outcome, Pass) and outcome.message
    ]

    return Pass(_joined(commented))


def _joined(
    outcomes: Sequence[Pass | Degraded | Fail | MissingFeature | NeedsEnrichment],
) -> str:
    """
    Join the messages of several outcomes of one kind

    Parameters
    ----------
    outcomes
        The outcomes

    Returns
    -------
    :
        Their messages, in the order the lineages were judged, or `""` for none
    """
    return "; ".join(outcome.message for outcome in outcomes)
