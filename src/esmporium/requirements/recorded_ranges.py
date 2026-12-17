"""
What checks on time share: whether a dataset has a range to judge, and asking for one

Every check reading [time_ranges][esmporium.requirements.CatalogueEntry.time_ranges]
meets the same question first -- does each dataset have a range it could be judged
on, and if not, what would give it one? -- and has to answer it the same way, so that
the enricher is asked for the same fact in the same words whichever check asked.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from esmporium.datasets import (
    NO_SPAN_STATUSES,
    InformationSource,
    TimeRange,
    TimeRangeRecord,
    TimeStep,
    UnknownProjectTimeAxisError,
    has_no_time_axis,
    preferred_time_range,
    projects_with_a_known_time_axis_vocabulary,
    year_and_month,
)
from esmporium.formatting import readable_list
from esmporium.requirements.catalogue import set_facets
from esmporium.requirements.constraints import (
    ISSUE_TRACKER_URL,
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

    from esmporium.query import QueryCanonical
    from esmporium.requirements.catalogue import CatalogueEntry


def no_judgeable_range(
    involved: Sequence[CatalogueEntry], subject: str, *, question: str
) -> Fail | MissingFeature | NeedsEnrichment | None:
    """
    Say why some of these datasets have no range a check could be judged on, if any

    Where one has none, *why* decides what to say, because asking the enricher for
    what it has already recorded would go round in a circle:

    - a status saying the data has no span (`fx`, a climatology): `Fail`;
    - its time bounds were read and gave nothing usable: `MissingFeature`;
    - its filenames were read and gave nothing usable (daily data):
      `NeedsEnrichment` for [TIME_BOUNDS][esmporium.requirements.MissingTimeFact];
    - nothing, or only its search record, was read:
      `NeedsEnrichment` for [TIME_RANGE][esmporium.requirements.MissingTimeFact].

    Shared by every check which reads ranges, so that each asks the enricher for the
    same thing in the same words.

    Parameters
    ----------
    involved
        The datasets the check reads

    subject
        What is being judged, used in the message

    question
        What the check would answer, e.g. `"whether it is covered"`, used in the
        message

    Returns
    -------
    :
        The worst of the outcomes above, naming every dataset it applies to, or `None`
        when every dataset has some range a check could be judged on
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
            if each.source in (InformationSource.VARIABLE_VALUES, InformationSource.FIX)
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
                f"#{entry.id} was recorded as {statuses}" for entry, statuses in no_span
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
        listed = readable_list([f"#{entry.id}" for entry in unrecorded], quote=False)
        needed.append(
            needs_enrichment(
                subject,
                f"nothing has recorded when {listed} "
                f"{'is' if len(unrecorded) == 1 else 'are'}",
                "its start and end come off its filenames, so this costs nothing "
                "but has to be done once. A search record alone does not answer, "
                "because it cannot see a gap between files",
                unrecorded,
                MissingTimeFact.TIME_RANGE,
                question=question,
            )
        )

    if needs_bounds:
        needs_bounds.sort(key=lambda entry: entry.id)
        listed = readable_list([f"#{entry.id}" for entry in needs_bounds], quote=False)
        needed.append(
            needs_enrichment(
                subject,
                f"the filenames of {listed} give no count of months or years to "
                "judge on",
                "the first and last time bounds of each file give one, for a few "
                "requests per file",
                needs_bounds,
                MissingTimeFact.TIME_BOUNDS,
                question=question,
            )
        )

    if needed:
        return NeedsEnrichment(
            joined_messages(needed),
            inputs=tuple(each for outcome in needed for each in outcome.inputs),
        )

    return None


def needs_enrichment(  # noqa: PLR0913 - one argument per thing the message names
    subject: str,
    what: str,
    remedy: str,
    entries: Iterable[CatalogueEntry],
    missing: MissingTimeFact,
    *,
    question: str = "whether it is covered",
) -> NeedsEnrichment:
    """
    Say that a fact has to be recorded before this can be judged

    One spelling for every fact, so that every `NeedsEnrichment` a check on time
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

    question
        What the check would answer once it is recorded

    Returns
    -------
    :
        The outcome, carrying one input per dataset
    """
    return NeedsEnrichment(
        f"{subject}: {what}, so {question} is not yet known rather than "
        f"known to be no -- {remedy}. Run the enricher over "
        "`result.enrich_by_id_inputs` and solve again.",
        inputs=tuple(
            EnrichmentInput(dataset_version_id=entry.id, missing=missing)
            for entry in entries
        ),
    )


def is_natural(record: TimeRangeRecord) -> bool:
    """Determine whether a record's range is on a natural axis"""
    return record.range is not None and record.range.axis.units.is_natural


def bounds_were_read(records: Iterable[TimeRangeRecord]) -> bool:
    """Determine whether any of a version's records came off its time bounds or a fix"""
    return any(
        each.source in (InformationSource.VARIABLE_VALUES, InformationSource.FIX)
        for each in records
    )


def joined_messages(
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


def worst_outcome(outcomes: Sequence[Outcome]) -> Outcome:
    """
    Reduce one outcome per lineage to one outcome for the check

    `Fail` before `MissingFeature` before `NeedsEnrichment` before `Degraded` before
    `Pass`.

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
        return Fail(joined_messages(failed))

    unsupported = [
        outcome for outcome in outcomes if isinstance(outcome, MissingFeature)
    ]
    if unsupported:
        return MissingFeature(joined_messages(unsupported))

    needed = [outcome for outcome in outcomes if isinstance(outcome, NeedsEnrichment)]
    if needed:
        inputs: dict[EnrichmentInput, None] = {}
        for outcome in needed:
            inputs.update(dict.fromkeys(outcome.inputs))

        return NeedsEnrichment(joined_messages(needed), inputs=tuple(inputs))

    degraded = [outcome for outcome in outcomes if isinstance(outcome, Degraded)]
    if degraded:
        return Degraded(joined_messages(degraded))

    # A pass can carry what it assumed, and that has to survive as well.
    commented = [
        outcome for outcome in outcomes if isinstance(outcome, Pass) and outcome.message
    ]

    return Pass(joined_messages(commented))


def selects_only_data_without_a_time_axis(
    query: QueryCanonical,
) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    """
    Determine whether a leaf's query can only select data which has no time axis

    The build-time half of refusing fixed fields, shared by every check on time: a
    leaf which can *only* select them is a mistake in the requirement, while one which
    selects them among others is judged when it is solved.

    Parameters
    ----------
    query
        The query the leaf will be solved with

    Returns
    -------
    :
        The reporting intervals asked for and the projects they were judged against,
        if every dataset the query can select has no time axis, else `None`

        `None` too when the query names no reporting interval, so can select anything,
        and when a project it names has no known vocabulary: whether such a project
        has a time axis is not something to guess, and the solve says so against the
        datasets it finds.
    """
    asked = set_facets(query)
    intervals = asked.get("reporting_interval")
    if not intervals:
        return None

    # Every project the query names, or -- where it names none, so the query spans the
    # archive -- every project we can answer for.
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
        return None

    if not no_time_axis:
        return None

    return tuple(sorted(intervals)), tuple(sorted(projects))


def described_range(time_range: TimeRange) -> str:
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
