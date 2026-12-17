"""
Choosing which dataset is a run's sibling, out of the ones a sibling query found

A parent is named in the child's file header -- its model, experiment and variant -- so
[esmporium.db.parent_matching][] only has to choose which *dataset* of that simulation
continues the child's series. Nothing names a sibling. piClim-histall's header says its
parent is piControl and says nothing about piClim-control, so which simulation is the
sibling is a rule of ours too. The rule here has the same two layers as the parent
matchers, with the first one written down rather than read:

1. **which simulation**: the same model and the same physics index (the `p` of
   `r1i1p1f1`) are required, because a different physics index is a different
   configuration of the model and comparing against it compares two models. The same
   variant label is preferred, then the same institution. Both are only preferences:
   live CMIP6 piClim data has many ensemble members run against one control, e.g.
   GFDL-CM4 piClim-histall r1 to r3 against a single r1 piClim-control.
2. **which dataset** of that simulation: the facets which say how the variable was
   reported have to agree, exactly the ones the parent matchers compare for the same
   project.

What is still tied after that is reported as ambiguous rather than guessed: MIROC6
published piClim-control as both r1 and r11, and nothing in either says which a given
piClim-histall run should be compared with. A user who knows can say so with a fix
([esmporium.requirements.sibling_fixes][]), which every rule here is handed and which
chooses the simulation in place of the first layer.

`activity` is never compared. CMIP7 files piClim-control under `CMIP` and piClim-aer
under `RFMIP`, so a rule which compared it would find no sibling at all.

The rules are per project, because reading a physics index out of a variant label is
project knowledge, and replaceable: [solve][esmporium.requirements.solve] takes a
mapping of them, defaulting to
[SIBLING_MATCHERS_BY_PROJECT][(m).SIBLING_MATCHERS_BY_PROJECT].
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from esmporium.formatting import readable_list
from esmporium.requirements.catalogue import CatalogueEntry
from esmporium.requirements.sibling_fixes import SiblingFix

PhysicsIndexReader = Callable[[str], str | None]
"""
Reads the physics index out of a variant label, e.g. `"r1i1p2f1"` -> `"p2"`

Returns `None` for a label it cannot read.
"""


def physics_index_cmip5(variant_label: str) -> str | None:
    """
    Read the physics index out of a CMIP5 ensemble member

    Parameters
    ----------
    variant_label
        The ensemble member, e.g. `"r1i1p1"`

    Returns
    -------
    :
        The physics index, e.g. `"p1"`, or `None` if `variant_label` is not an
        ensemble member

    Examples
    --------
    >>> physics_index_cmip5("r3i1p2")
    'p2'
    >>> print(physics_index_cmip5("r1i1p1f1"))
    None
    """
    found = re.fullmatch(r"r\d+i\d+(p\d+)", variant_label)

    return found.group(1) if found else None


def physics_index_cmip6(variant_label: str) -> str | None:
    """
    Read the physics index out of a CMIP6 variant label

    Parameters
    ----------
    variant_label
        The variant label, e.g. `"r1i1p1f1"`

    Returns
    -------
    :
        The physics index, e.g. `"p1"`, or `None` if `variant_label` is not a variant
        label

    Examples
    --------
    >>> physics_index_cmip6("r2i1p2f1")
    'p2'
    >>> print(physics_index_cmip6("r1i1p1"))
    None
    """
    found = re.fullmatch(r"r\d+i\d+(p\d+)f\d+", variant_label)

    return found.group(1) if found else None


def physics_index_cmip7(variant_label: str) -> str | None:
    """
    Read the physics index out of a CMIP7 variant label

    The same form as CMIP6's, written out again on purpose rather than shared, for the
    reason [esmporium.db.parent_matching.match_cmip7_parent][] gives: the two agreeing
    today is a coincidence of CMIP7's design and not something to rely on.

    Parameters
    ----------
    variant_label
        The variant label, e.g. `"r1i1p1f1"`

    Returns
    -------
    :
        The physics index, e.g. `"p1"`, or `None` if `variant_label` is not a variant
        label

    Examples
    --------
    >>> physics_index_cmip7("r1i1p1f2")
    'p1'
    """
    found = re.fullmatch(r"r\d+i\d+(p\d+)f\d+", variant_label)

    return found.group(1) if found else None


@dataclass(frozen=True)
class SiblingMatchOutcome:
    """
    What matching a sibling decided, which is one of three answers

    - **a sibling**, with [sibling][(c).sibling] set and [basis][(c).basis] saying how
      it was chosen;
    - **nothing matched**, with `sibling` unset and [candidates][(c).candidates] empty;
    - **several matched**, with `sibling` unset and `candidates` holding the ones which
      could not be told apart.

    The last two carry a [reason][(c).reason].
    """

    sibling: CatalogueEntry | None = None
    """
    The sibling chosen, or `None` if none was
    """

    candidates: tuple[CatalogueEntry, ...] = ()
    """
    The candidates which matched equally well, when there was more than one
    """

    basis: str | None = None
    """
    How the sibling was chosen, in words, when one was

    Written for a person reading an explanation, e.g. `same model, physics index p1
    and variant_label`.
    """

    reason: str | None = None
    """
    Why no single sibling was chosen, in words, or `None` when one was
    """

    @property
    def is_ambiguous(self) -> bool:
        """
        Whether several candidates matched and the rule could not choose between them
        """
        return self.sibling is None and bool(self.candidates)


class SiblingMatcher(Protocol):
    """
    A rule choosing a run's sibling from the candidates a sibling query found
    """

    @property
    def facets_read(self) -> frozenset[str]:
        """
        The facets this rule reads, which a solve has to load on every candidate
        """
        ...

    def __call__(
        self,
        anchor: CatalogueEntry,
        candidates: Sequence[CatalogueEntry],
        fix: SiblingFix | None = None,
    ) -> SiblingMatchOutcome:
        """
        Choose the sibling

        Parameters
        ----------
        anchor
            The dataset whose sibling is wanted

        candidates
            Every dataset the sibling query found, the anchor itself excluded

            When `fix` is given, only those in the experiment it was given for.

        fix
            The user's choice of sibling for this run, if they made one. See
            [esmporium.requirements.sibling_fixes][] for what a rule is expected to
            do with it.

        Returns
        -------
        :
            The choice. See [SiblingMatchOutcome][(m).SiblingMatchOutcome].
        """
        ...


@dataclass(frozen=True)
class FacetSiblingMatcher:
    """
    Choose a sibling by facets which must agree, then facets which are preferred

    The shape of every pre-built rule. See the module's documentation for why each
    facet is where it is.
    """

    simulation: tuple[str, ...]
    """
    Facets on which a sibling's simulation must agree with the anchor's, e.g. `model`
    """

    dataset: tuple[str, ...]
    """
    Facets which say how the variable was reported, which must agree too

    The parent matchers' facets for the same project, e.g. `variable`, `processing_id`
    and `grid_label`. `None` agrees with `None`, as it does there, so a project with no
    grid label does not need a rule of its own to say so.
    """

    physics_index: PhysicsIndexReader | None = None
    """
    How to read the physics index out of a variant label, for a project which has one

    When given, a sibling's physics index must equal the anchor's. An anchor whose
    variant label cannot be read has no sibling, and says why; a candidate whose label
    cannot be read is not a sibling.
    """

    preferred: tuple[str, ...] = ("variant_label", "institution")
    """
    Facets which break a tie, in order

    Each narrows the candidates to those agreeing with the anchor, but only if some
    do: a preference which no candidate meets does not apply, rather than leaving
    nothing.
    """

    @property
    def facets_read(self) -> frozenset[str]:
        """
        The facets this rule reads
        """
        physics = ("variant_label",) if self.physics_index is not None else ()

        return frozenset((*self.simulation, *self.dataset, *physics, *self.preferred))

    def __call__(
        self,
        anchor: CatalogueEntry,
        candidates: Sequence[CatalogueEntry],
        fix: SiblingFix | None = None,
    ) -> SiblingMatchOutcome:
        """
        Choose the sibling

        Parameters
        ----------
        anchor
            The dataset whose sibling is wanted

        candidates
            Every dataset the sibling query found, the anchor itself excluded

        fix
            The user's choice of sibling for this run, if they made one

            Chooses the simulation: the sibling has to have the fix's variant label,
            and need not have the anchor's physics index. The `simulation` and
            `dataset` facets still have to agree.

        Returns
        -------
        :
            The choice. See [SiblingMatchOutcome][(m).SiblingMatchOutcome].
        """
        required = (*self.simulation, *self.dataset)
        agreed = [*self.simulation]
        remaining = [
            candidate
            for candidate in candidates
            if all(candidate.facet(facet) == anchor.facet(facet) for facet in required)
        ]

        if fix is not None:
            return self._fixed(anchor, candidates, remaining, agreed, fix)

        if self.physics_index is not None:
            physics = self._physics_index_of(anchor)
            if physics is None:
                return SiblingMatchOutcome(
                    reason=(
                        f"its variant_label {anchor.facet('variant_label')!r} has no "
                        "physics index to match a sibling on"
                    )
                )

            remaining = [
                candidate
                for candidate in remaining
                if self._physics_index_of(candidate) == physics
            ]
            agreed.append(f"physics index {physics}")

        if not remaining:
            return SiblingMatchOutcome(
                reason=(
                    f"none of the {len(candidates)} dataset(s) the sibling query found "
                    f"has the same {readable_list(agreed, quote=False)}, reported the "
                    f"same way{self._wanted(anchor)}"
                )
            )

        remaining, preferred_met = self._apply_preferences(
            anchor, remaining, self.preferred
        )
        if len(remaining) == 1:
            return SiblingMatchOutcome(
                sibling=remaining[0],
                basis=self._basis(anchor, remaining[0], [*agreed, *preferred_met]),
            )

        return self._tied(remaining, [*agreed, *preferred_met])

    def _fixed(
        self,
        anchor: CatalogueEntry,
        candidates: Sequence[CatalogueEntry],
        remaining: Sequence[CatalogueEntry],
        agreed: Sequence[str],
        fix: SiblingFix,
    ) -> SiblingMatchOutcome:
        """
        Choose the sibling a fix names

        Parameters
        ----------
        anchor
            The dataset whose sibling is wanted

        candidates
            Every dataset the sibling query found, for the message

        remaining
            The candidates whose required facets agree with the anchor's

        agreed
            What those agree with the anchor on, for the explanation

        fix
            The fix

        Returns
        -------
        :
            The sibling, or why there is none. Never the rule's own choice: a fix
            whose sibling is missing says so rather than being quietly ignored.
        """
        named = [
            candidate
            for candidate in remaining
            if candidate.facet("variant_label") == fix.variant_label
        ]
        if not named:
            return SiblingMatchOutcome(
                reason=(
                    f"a fix chooses variant_label {fix.variant_label} ({fix.reason}), "
                    f"and none of the {len(candidates)} dataset(s) the sibling query "
                    f"found is that variant with the same "
                    f"{readable_list(agreed, quote=False)}, reported the same "
                    f"way{self._wanted(anchor)}"
                )
            )

        preferences = tuple(each for each in self.preferred if each != "variant_label")
        named, preferred_met = self._apply_preferences(anchor, named, preferences)
        if len(named) > 1:
            return self._tied(named, [*agreed, *preferred_met])

        (sibling,) = named
        basis = (
            f"the sibling a fix chooses, variant_label {fix.variant_label}, with the "
            f"same {readable_list([*agreed, *preferred_met], quote=False)}, reported "
            f"the same way: {fix.reason}"
        )
        anchor_physics = self._physics_index_of(anchor)
        sibling_physics = self._physics_index_of(sibling)
        if anchor_physics != sibling_physics:
            basis += (
                f" (its physics index is {sibling_physics} and this run's "
                f"{anchor_physics}, which the rule would have refused)"
            )

        return SiblingMatchOutcome(sibling=sibling, basis=basis)

    @staticmethod
    def _apply_preferences(
        anchor: CatalogueEntry,
        remaining: Sequence[CatalogueEntry],
        preferences: Sequence[str],
    ) -> tuple[list[CatalogueEntry], list[str]]:
        """
        Narrow the candidates by each preference in turn

        Parameters
        ----------
        anchor
            The dataset whose sibling is wanted

        remaining
            The candidates left

        preferences
            Facets which break a tie, in order

        Returns
        -------
        :
            The candidates left, and the preferences they met
        """
        narrowed = list(remaining)
        met: list[str] = []
        # Applied even to a single candidate, which they cannot narrow, so that the
        # explanation says which preferences the sibling met.
        for facet in preferences:
            agreeing = [
                candidate
                for candidate in narrowed
                if candidate.facet(facet) == anchor.facet(facet)
            ]
            # Only if it leaves something: a preference no candidate meets does not
            # apply, rather than meaning that nothing fits.
            if agreeing:
                narrowed = agreeing
                met.append(facet)

        return narrowed, met

    @staticmethod
    def _tied(
        remaining: Sequence[CatalogueEntry], agreed: Sequence[str]
    ) -> SiblingMatchOutcome:
        """
        Report candidates which could not be told apart

        Parameters
        ----------
        remaining
            The candidates

        agreed
            What they all agree with the anchor on, for the message

        Returns
        -------
        :
            The ambiguous outcome
        """
        variants = sorted({str(each.facet("variant_label")) for each in remaining})

        return SiblingMatchOutcome(
            candidates=tuple(remaining),
            reason=(
                f"{len(remaining)} datasets match equally well, with the same "
                f"{readable_list(agreed, quote=False)}, and differ only in what this "
                f"rule does not compare (variant_label: {readable_list(variants)})"
            ),
        )

    def _physics_index_of(self, entry: CatalogueEntry) -> str | None:
        """
        Read an entry's physics index, if it has one which can be read

        Parameters
        ----------
        entry
            The entry

        Returns
        -------
        :
            Its physics index, or `None`
        """
        variant_label = entry.facet("variant_label")
        if variant_label is None or self.physics_index is None:
            return None

        return self.physics_index(variant_label)

    def _wanted(self, anchor: CatalogueEntry) -> str:
        """
        Describe the values a sibling had to have, for a message

        Parameters
        ----------
        anchor
            The dataset whose sibling is wanted

        Returns
        -------
        :
            e.g. ` (model=MIROC6, grid_label=gn)`, or nothing if nothing was required
        """
        values = ", ".join(
            f"{facet}={anchor.facet(facet)}"
            for facet in (*self.simulation, *self.dataset)
            if anchor.facet(facet) is not None
        )

        return f" ({values})" if values else ""

    def _basis(
        self, anchor: CatalogueEntry, sibling: CatalogueEntry, agreed: Sequence[str]
    ) -> str:
        """
        Say how a sibling was chosen, for the explanation

        Parameters
        ----------
        anchor
            The dataset whose sibling was wanted

        sibling
            The sibling chosen

        agreed
            What the sibling agrees with the anchor on, required and preferred

        Returns
        -------
        :
            e.g. `a sibling with the same model and physics index p1, reported the
            same way, variant_label r1i1p1f1 (no sibling has this run's own,
            r2i1p1f1)`
        """
        basis = (
            f"a sibling with the same {readable_list(agreed, quote=False)}, reported "
            "the same way"
        )
        anchor_variant = anchor.facet("variant_label")
        sibling_variant = sibling.facet("variant_label")
        if anchor_variant == sibling_variant:
            return basis

        return (
            f"{basis}, variant_label {sibling_variant} (no sibling has this run's own, "
            f"{anchor_variant})"
        )


_REPORTED_THE_SAME_WAY = ("project", "variable", "reporting_interval", "processing_id")
"""
Facets which say how a variable was reported, which every project's rule requires

The parent matchers' facets, for the same reason: they are what make a dataset the same
series in another experiment rather than the same variable on another table. `project`
as well, which the parent matchers get for free from the simulation a header names.
"""

SIBLING_MATCHER_CMIP5 = FacetSiblingMatcher(
    simulation=("model",),
    dataset=_REPORTED_THE_SAME_WAY,
    physics_index=physics_index_cmip5,
)
"""
How a CMIP5 sibling is chosen

No grid label, which CMIP5 does not have, as
[esmporium.db.parent_matching.match_cmip5_parent][] leaves it out.
"""

SIBLING_MATCHER_CMIP6 = FacetSiblingMatcher(
    simulation=("model",),
    dataset=(*_REPORTED_THE_SAME_WAY, "grid_label"),
    physics_index=physics_index_cmip6,
)
"""
How a CMIP6 sibling is chosen
"""

SIBLING_MATCHER_CMIP7 = FacetSiblingMatcher(
    simulation=("model",),
    dataset=(*_REPORTED_THE_SAME_WAY, "grid_label"),
    physics_index=physics_index_cmip7,
)
"""
How a CMIP7 sibling is chosen
"""

DEFAULT_SIBLING_MATCHER: SiblingMatcher = FacetSiblingMatcher(
    simulation=("model",),
    dataset=(*_REPORTED_THE_SAME_WAY, "grid_label"),
)
"""
How a sibling is chosen in a project with no rule of its own

No physics index, because how to read one out of a project's variant labels is not
something to guess at.
"""

# Note for developers:
# Pre-built so that nothing has to be injected for the projects we support, and
# injectable so that a user who knows better about their own data can replace one,
# which is the bargain `PARENT_MATCHERS_BY_PROJECT` makes.
SIBLING_MATCHERS_BY_PROJECT: Mapping[str, SiblingMatcher] = {
    "CMIP5": SIBLING_MATCHER_CMIP5,
    "CMIP6": SIBLING_MATCHER_CMIP6,
    "CMIP7": SIBLING_MATCHER_CMIP7,
}
"""
The rule to use for each project we know, keyed by
[CatalogueEntry.project][esmporium.requirements.CatalogueEntry.project]

Pass your own to [solve][esmporium.requirements.solve] to replace one, e.g.
`{**SIBLING_MATCHERS_BY_PROJECT, "CMIP6": my_matcher}`. A project with no entry uses
[DEFAULT_SIBLING_MATCHER][(m).DEFAULT_SIBLING_MATCHER].
"""


def sibling_matcher_for(
    project: str, matchers: Mapping[str, SiblingMatcher]
) -> SiblingMatcher:
    """
    Get the rule for one project

    Parameters
    ----------
    project
        The anchor's project

    matchers
        The rules to choose from

    Returns
    -------
    :
        `matchers[project]`, or [DEFAULT_SIBLING_MATCHER][(m).DEFAULT_SIBLING_MATCHER]
        if there is none
    """
    return matchers.get(project, DEFAULT_SIBLING_MATCHER)
