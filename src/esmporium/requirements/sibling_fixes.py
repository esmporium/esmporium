"""
Which sibling to use, for the runs where the rule cannot say or says the wrong thing

The rules in [esmporium.requirements.sibling_matching][] choose a sibling by comparing
facets, because nothing published names one. Sometimes that is not enough: MIROC6
published piClim-control as both r1i1p1f1 and r11i1p1f1, and nothing in either says
which a given piClim-histall run should be compared with, so the rule reports the
choice as ambiguous rather than guess. A fix is how a user who knows the answer says
so: "for MIROC6, compare with the r1i1p1f1 piClim-control", or, for one run only,
"MIROC6 piClim-histall r2i1p1f1 is compared with r11i1p1f1".

Unlike a parent fix ([esmporium.fixes.parents][]), this corrects nothing that was
published. It is a decision about which simulation to compare with, so it records why
the decision was made rather than evidence that some metadata is wrong.

A fix chooses the *simulation*: its
[SiblingFix.variant_label][(m).SiblingFix.variant_label] replaces the rule's
same-physics-index requirement and its preferences. The sibling still has to be the same
model and the same variable reported the same way, which is what makes it the same
series in another experiment and not a mistake. A fix whose sibling was not found is
reported as unsatisfied, naming the fix, rather than falling back to the rule, so that a
fix which no longer applies is seen.

[solve][esmporium.requirements.solve] takes fixes as `sibling_fixes`; none are applied
by default and none are shipped. Like the rules, fixes are not part of a requirement,
so they do not change its hash.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

SIBLING_FIX_FACETS = frozenset({"model", "experiment", "variant_label"})
"""
The facets a fix is looked up by, read on a dataset and on each of its candidates
"""


class EmptySiblingFixReasonError(ValueError):
    """
    A sibling fix was given no reason
    """


class SiblingFixesConflictError(ValueError):
    """
    Two equally specific sibling fixes apply to the same run and disagree
    """


@dataclass(frozen=True)
class SiblingFixKey:
    """
    Which runs a sibling fix applies to

    `project`, `model` and `sibling_experiment` are required. `experiment` and
    `variant_label` narrow the fix to the runs of one experiment, or one variant, or
    both. Left as `None`, they apply to every one.

    When several fixes apply to a run, the most specific one is used: one naming both
    the experiment and the variant, then one naming either, then one naming neither.
    Two fixes naming one each, which disagree, are refused by
    [sibling_fixes_from_mapping][(m).sibling_fixes_from_mapping], because neither is
    more specific than the other.

    Examples
    --------
    Every MIROC6 run's piClim-control:

    >>> every_run = SiblingFixKey(
    ...     project="CMIP6", model="MIROC6", sibling_experiment="piClim-control"
    ... )

    Only piClim-histall r2i1p1f1's:

    >>> one_run = SiblingFixKey(
    ...     project="CMIP6",
    ...     model="MIROC6",
    ...     sibling_experiment="piClim-control",
    ...     experiment="piClim-histall",
    ...     variant_label="r2i1p1f1",
    ... )
    """

    project: str
    """
    The project of the run whose sibling is wanted, e.g. `"CMIP6"`
    """

    model: str
    """
    The run's model, e.g. `"MIROC6"`
    """

    sibling_experiment: str
    """
    The experiment the sibling is in, e.g. `"piClim-control"`

    Part of the key because one run can have siblings in several experiments, and a
    fix for one says nothing about the others.
    """

    experiment: str | None = None
    """
    The run's own experiment, e.g. `"piClim-histall"`, or `None` for every one
    """

    variant_label: str | None = None
    """
    The run's own variant label, e.g. `"r2i1p1f1"`, or `None` for every one
    """

    @property
    def specificity(self) -> int:
        """
        How many of the optional fields are given, which decides which fix wins
        """
        return (self.experiment is not None) + (self.variant_label is not None)


@dataclass(frozen=True)
class SiblingFix:
    """
    Which sibling to use, and why
    """

    variant_label: str
    """
    The sibling's variant label, e.g. `"r1i1p1f1"`
    """

    reason: str
    """
    Why this is the sibling, in words, which the solve's explanation repeats

    e.g. `"the MIROC6 team confirm r2 and r3 were run against r11"`, or, for a choice
    of your own, say that it is one. Required, because a fix outranks the rule and
    someone reading an answer later has to be able to see why.
    """

    def __post_init__(self) -> None:
        """
        Refuse a fix with no reason

        Raises
        ------
        EmptySiblingFixReasonError
            `reason` is empty or only whitespace.
        """
        if not self.reason.strip():
            msg = (
                f"The fix choosing variant_label {self.variant_label!r} gives no "
                "reason. Say why this is the sibling, even if it is only your own "
                "choice, because the explanation of every answer it changes repeats "
                "it."
            )
            raise EmptySiblingFixReasonError(msg)


class SiblingFixes(Protocol):
    """
    Where the fix for a run's sibling comes from

    A seam rather than a mapping, as [ParentFixes][esmporium.fixes.ParentFixes] is, so
    that where fixes live can change without anything which uses them changing. The
    one implementation today is
    [sibling_fixes_from_mapping][(m).sibling_fixes_from_mapping].
    """

    def __call__(self, run: SiblingFixKey) -> SiblingFix | None:
        """
        Get the fix for one run's sibling, if there is one

        Parameters
        ----------
        run
            The run, with every field given: its project, model, experiment and
            variant label, and the experiment its sibling is wanted in

        Returns
        -------
        :
            The fix, or `None` if the rule should choose
        """
        ...


def no_sibling_fixes(run: SiblingFixKey) -> SiblingFix | None:
    """
    Fix nothing, whatever is asked about

    The default, and a valid [SiblingFixes][(m).SiblingFixes]: the rule chooses every
    sibling.

    Parameters
    ----------
    run
        The run being asked about. Ignored.

    Returns
    -------
    :
        Always `None`
    """
    return None


def _check_no_conflicts(fixes: Mapping[SiblingFixKey, SiblingFix]) -> None:
    """
    Refuse two fixes which apply to the same run, disagree, and tie on specificity

    Only a fix naming the experiment and one naming the variant can tie like that:
    two naming the same fields and the same values are one key of the mapping.

    Parameters
    ----------
    fixes
        The fixes

    Raises
    ------
    SiblingFixesConflictError
        Two fixes conflict, naming both.
    """
    by_experiment = [key for key in fixes if key.specificity == 1 and key.experiment]
    by_variant = [key for key in fixes if key.specificity == 1 and key.variant_label]
    for one in by_experiment:
        for other in by_variant:
            same_runs = (one.project, one.model, one.sibling_experiment) == (
                other.project,
                other.model,
                other.sibling_experiment,
            )
            if same_runs and fixes[one].variant_label != fixes[other].variant_label:
                msg = (
                    f"Two sibling fixes both apply to {one.model} {one.experiment} "
                    f"{other.variant_label}'s {one.sibling_experiment}, and disagree: "
                    f"one for every {one.experiment} run chooses "
                    f"{fixes[one].variant_label}, one for every {other.variant_label} "
                    f"run chooses {fixes[other].variant_label}. Neither is more "
                    "specific, so add a fix naming both the experiment and the "
                    "variant to settle it."
                )
                raise SiblingFixesConflictError(msg)


def sibling_fixes_from_mapping(
    fixes: Mapping[SiblingFixKey, SiblingFix],
) -> SiblingFixes:
    """
    Build a [SiblingFixes][(m).SiblingFixes] from a mapping of them

    Parameters
    ----------
    fixes
        The fixes, keyed by the runs each applies to

    Returns
    -------
    :
        A lookup over `fixes`, returning the most specific fix which applies

    Raises
    ------
    SiblingFixesConflictError
        Two fixes apply to the same run, disagree, and neither is more specific.

    Examples
    --------
    >>> lookup = sibling_fixes_from_mapping(
    ...     {
    ...         SiblingFixKey("CMIP6", "MIROC6", "piClim-control"): SiblingFix(
    ...             "r1i1p1f1", reason="our choice: the first member"
    ...         ),
    ...         SiblingFixKey(
    ...             "CMIP6", "MIROC6", "piClim-control", variant_label="r2i1p1f1"
    ...         ): SiblingFix("r11i1p1f1", reason="our choice, to try the other"),
    ...     }
    ... )
    >>> def run(variant_label):
    ...     return SiblingFixKey(
    ...         "CMIP6", "MIROC6", "piClim-control", "piClim-histall", variant_label
    ...     )
    >>> lookup(run("r3i1p1f1")).variant_label
    'r1i1p1f1'
    >>> lookup(run("r2i1p1f1")).variant_label
    'r11i1p1f1'
    """
    _check_no_conflicts(fixes)
    held = dict(fixes)

    def look_up(run: SiblingFixKey) -> SiblingFix | None:
        base = (run.project, run.model, run.sibling_experiment)
        for experiment, variant_label in (
            (run.experiment, run.variant_label),
            (run.experiment, None),
            (None, run.variant_label),
            (None, None),
        ):
            found = held.get(SiblingFixKey(*base, experiment, variant_label))
            if found is not None:
                return found

        return None

    return look_up
