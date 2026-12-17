"""
Corrected parent information, for the simulations whose published metadata is wrong

Reading a header carefully is not always enough, because some files simply do not say
what they need to. CMIP5 supplies the clearest cases: `inmcm4` publishes no
`parent_experiment_rip` at all, and `CMCC-CM` publishes the string `"N/A"` for one, so
neither can name the *variant* of the run it branched from however well its header is
read. A correction has to come from somewhere else.

**What is built here is the mechanism, not a database of fixes.** There is a
[ParentFixes][(m).ParentFixes] seam, a [ParentFix][(m).ParentFix] that cannot be stated
without saying why it is believed, and [PARENT_FIXES][(m).PARENT_FIXES] holding the
handful we have evidence for. A file format for fixes -- something a user could edit,
or that could be published for others to use -- is deliberately **not** here yet: a
format is the one part that is hard to change once people have written files against
it, and the shape of the evidence is still being learned.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from esmporium.db import ParentSimulation
from esmporium.search import ParentInfo

if TYPE_CHECKING:
    from collections.abc import Mapping


@dataclass(frozen=True)
class ParentFix:
    """
    One correction to what a simulation says its parent is, and why we believe it
    """

    info: ParentInfo
    """
    The parent as it should be recorded

    A whole [ParentInfo][esmporium.search.ParentInfo] rather than only the fields being
    corrected, because this is written as its own source and a source says everything
    it knows. The merge rule is the same as for every other source -- asserted wins,
    silence changes nothing -- so a field left `None` here keeps whatever the header
    said rather than erasing it.
    """

    reason: str
    """
    What is wrong with what was published

    e.g. `"the header publishes no parent_experiment_rip"`. Says what the fix is *for*,
    which is what makes it reviewable later when the published metadata may have
    changed.
    """

    evidence: str
    """
    Why the correction is believed, including when it is only an assumption

    **Required, and required to be honest.** The one thing that must not happen is a
    guess recorded as a certainty: a fix outranks the file itself, so an unfounded one
    is worse than no fix at all. If the grounds are "this is the only variant
    published", say so *and* say that it is an assumption -- the real parent may never
    have been published at all.
    """


class ParentFixes(Protocol):
    """
    Where a corrected parent comes from, for a simulation whose published one is wrong

    A seam rather than a lookup, so that where fixes *live* can change without anything
    that uses them changing. Today the only implementation is
    [parent_fixes_from_mapping][(m).parent_fixes_from_mapping] over
    [PARENT_FIXES][(m).PARENT_FIXES]; a later one reading a file a user can edit will
    satisfy the same protocol and need no caller to be touched.
    """

    def __call__(self, simulation: ParentSimulation) -> ParentFix | None:
        """
        Get the correction for one simulation, if there is one

        Parameters
        ----------
        simulation
            The simulation whose parent may need correcting

        Returns
        -------
        :
            The fix, or `None` if this simulation needs none

            `None` is the overwhelmingly common answer and is not a failure: almost
            every simulation's published parent is fine.
        """


def no_parent_fixes(simulation: ParentSimulation) -> ParentFix | None:
    """
    Correct nothing, whatever is asked about

    The default, and a valid [ParentFixes][(m).ParentFixes]. Means "trust the headers",
    which is right until a specific simulation has been shown to need otherwise.

    Parameters
    ----------
    simulation
        The simulation being asked about. Ignored.

    Returns
    -------
    :
        Always `None`
    """
    return None


def parent_fixes_from_mapping(
    fixes: Mapping[ParentSimulation, ParentFix],
) -> ParentFixes:
    """
    Build a [ParentFixes][(m).ParentFixes] from a mapping of them

    Parameters
    ----------
    fixes
        The corrections, keyed by the simulation each corrects

    Returns
    -------
    :
        A lookup over `fixes`

    Examples
    --------
    >>> simulation = ParentSimulation(
    ...     project="CMIP5",
    ...     model="INM-CM4",
    ...     experiment="abrupt4xCO2",
    ...     variant_label="r1i1p1",
    ... )
    >>> lookup = parent_fixes_from_mapping(PARENT_FIXES)
    >>> lookup(simulation).info.parent_variant_label
    'r1i1p1'

    A simulation with nothing wrong with it gets nothing back:

    >>> print(
    ...     lookup(ParentSimulation("CMIP6", "UKESM1-0-LL", "historical", "r1i1p1f2"))
    ... )
    None
    """

    def look_up(simulation: ParentSimulation) -> ParentFix | None:
        return fixes.get(simulation)

    return look_up


def _missing_cmip5_variant_label(
    *, model: str, experiment: str, variant_label: str, parent_experiment: str
) -> tuple[ParentSimulation, ParentFix]:
    """
    Build the fix for a CMIP5 run whose header does not name its parent's variant

    The one shape of CMIP5 fix we have so far, and a factory rather than four copied
    literals so that the *reason* and the *evidence* are stated once and cannot drift
    apart between entries.

    Parameters
    ----------
    model
        The child's model, as the search index spells it

    experiment
        The child's experiment

    variant_label
        The child's variant label

    parent_experiment
        The parent experiment the header does name

    Returns
    -------
    :
        The simulation and its fix, ready to put in a mapping
    """
    simulation = ParentSimulation(
        project="CMIP5",
        model=model,
        experiment=experiment,
        variant_label=variant_label,
    )

    return simulation, ParentFix(
        info=ParentInfo(
            parent_project="CMIP5",
            parent_activity=None,
            parent_model=model,
            parent_experiment=parent_experiment,
            # The correction itself: the child's own variant label, which is the only
            # one this model published.
            parent_variant_label=variant_label,
            parent_time_units=None,
        ),
        reason=(
            "the CMIP5 header names the parent experiment but not the parent's "
            "variant: it publishes no usable parent_experiment_rip, so the parent "
            "cannot be narrowed to one run"
        ),
        evidence=(
            f"ASSUMPTION, not confirmed. {model} publishes a single real variant "
            f"({variant_label}) of {parent_experiment} on ESGF, so it is the only "
            "candidate among published data -- which is not the same as being the "
            "parent, since the actual parent run may never have been published. "
            "Checked 2026-11-05. To settle it, confirm with the modelling centre, or "
            "compare the two runs' values across the branch and show they line up."
        ),
    )


def _branch_time_in_child(  # noqa: PLR0913 - one argument per fact the fix states
    *,
    model: str,
    experiment: str,
    first_time_bound: float,
    published: float,
    checked: str,
    variant_label: str = "r1i1p1f1",
    parent_experiment: str = "piControl",
) -> tuple[ParentSimulation, ParentFix]:
    """
    Build the fix for a CMIP6 run whose `branch_time_in_child` is not its data's start

    The run's data covers its experiment's full length from its first file, so it is
    the header's `branch_time_in_child` which is wrong, and the run's first time bound
    is where it branched on its own axis. The parent is restated as the header names
    it, because a fix is a whole parent and one stating only a branch time would read
    as "no parent".

    Parameters
    ----------
    model
        The run's model, also its parent's

    experiment
        The run's experiment

    first_time_bound
        Its first file's first time bound, in its own time units

    published
        The `branch_time_in_child` its header publishes

    checked
        When the header and bounds were read

    variant_label
        The run's variant, also its parent's

    parent_experiment
        The parent experiment the header names

    Returns
    -------
    :
        The simulation and its fix, ready to put in a mapping
    """
    simulation = ParentSimulation(
        project="CMIP6",
        model=model,
        experiment=experiment,
        variant_label=variant_label,
    )

    return simulation, ParentFix(
        info=ParentInfo(
            parent_project="CMIP6",
            parent_activity="CMIP",
            parent_model=model,
            parent_experiment=parent_experiment,
            parent_variant_label=variant_label,
            parent_time_units="days since 1850-01-01",
            # Not corrected: silence keeps what the header said.
            branch_time_in_parent=None,
            branch_time_in_child=first_time_bound,
        ),
        reason=(
            f"the header publishes branch_time_in_child = {published}, but the run's "
            f"first time bound is {first_time_bound} days since 1850-01-01"
        ),
        evidence=(
            "ASSUMPTION, not confirmed with the modelling centre. Read "
            f"{checked} from the first file's header and time bounds: the data "
            f"starts at {first_time_bound} and covers the experiment's full length "
            "from there, so the run is taken to start where its data does, the only "
            "reading which fits; that leading data is missing instead is not ruled "
            "out. The header's branch_time_in_parent is not corrected, because "
            "nothing here shows what it should be."
        ),
    )


PARENT_FIXES: Mapping[ParentSimulation, ParentFix] = dict(
    [
        # `inmcm4` -- spelled `INM-CM4` by CMIP5's search index, see
        # `esmporium.enrich.parse_cmip5_global_attributes` -- publishes no
        # `parent_experiment_rip` attribute at all, in either of these experiments.
        _missing_cmip5_variant_label(
            model="INM-CM4",
            experiment="abrupt4xCO2",
            variant_label="r1i1p1",
            parent_experiment="piControl",
        ),
        _missing_cmip5_variant_label(
            model="INM-CM4",
            experiment="rcp85",
            variant_label="r1i1p1",
            parent_experiment="historical",
        ),
        # `CMCC-CM` publishes the literal string `"N/A"` instead.
        _missing_cmip5_variant_label(
            model="CMCC-CM",
            experiment="rcp85",
            variant_label="r1i1p1",
            parent_experiment="historical",
        ),
        # `CMCC-CM2-HR4` publishes 0 and its files start at 1913-01 (191301-206312).
        *(
            _branch_time_in_child(
                model="CMCC-CM2-HR4",
                experiment=experiment,
                first_time_bound=22995.0,
                published=0.0,
                checked="2026-12-17",
            )
            for experiment in ("abrupt-4xCO2", "1pctCO2")
        ),
        # `KIOST-ESM` publishes 0 and its first time bound is day 1, `[1, 32]`.
        *(
            _branch_time_in_child(
                model="KIOST-ESM",
                experiment=experiment,
                first_time_bound=1.0,
                published=0.0,
                checked="2026-12-17",
            )
            for experiment in ("abrupt-4xCO2", "1pctCO2")
        ),
    ]
)
"""
The corrections we have, keyed by the simulation each corrects

Two shapes. Three CMIP5 runs whose header names the parent experiment but not the
parent's variant, each marked an **assumption** in its
[evidence][esmporium.fixes.ParentFix.evidence], because the grounds are "this is the
only variant published" and that is not proof -- see this module's docstring. And four
CMIP6 runs whose `branch_time_in_child` is not where their data starts, corrected to
their first time bound, which is read from the data.

Deliberately short. A table of fixes is worth building up and perhaps publishing one
day, and the way to build it is from cases that have actually been met and checked, not
by filling in everything that looks plausible.
"""
