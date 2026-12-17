"""
Checks on the facets a requirement groups and ranks on, against the datasets in hand

Shared by grouping in [solve][esmporium.requirements.solve] and by
[FacetRank][esmporium.requirements.FacetRank], because both read one facet from every
candidate and both are wrong in the same two ways: when no candidate records it, and
when only the datasets of some projects do.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING

from esmporium.formatting import readable_list
from esmporium.query import project_specific_facet_names

if TYPE_CHECKING:
    from esmporium.requirements.catalogue import CatalogueEntry


class UnrankableFacetError(ValueError):
    """
    Raised when nothing in a tie records a facet the requirement ranks on

    Only for a [FacetRank][esmporium.requirements.FacetRank] of a facet we model. One
    with `other_terms=True` is the escape hatch: a name there which nothing records
    ranks every candidate equally, so it narrows nothing and the tie is reported as
    [ExplanationStatusNotOk.AMBIGUOUS][(m).ExplanationStatusNotOk] instead.
    """

    def __init__(self, facets: Iterable[str], subject: str, candidates: int) -> None:
        """
        Initialise the error

        Parameters
        ----------
        facets
            The facets no remaining candidate can answer for

        subject
            What was being filled, e.g. a role path

        candidates
            How many candidates were tied
        """
        self.facets = tuple(sorted(facets))
        self.subject = subject
        self.candidates = candidates
        super().__init__(
            f"Cannot rank the {candidates} candidates for {subject} "
            f"on {readable_list(self.facets)}: none of them records "
            f"{'it' if len(self.facets) == 1 else 'them'}, so the ranking cannot "
            "break the tie. "
            "We can search these facets but store them only in the raw search "
            "documents, so re-searching may populate them; otherwise rank on a "
            "facet the datasets do record, narrow the query, or use "
            "`Cardinality.ALL` if every candidate is wanted. "
            "For a facet only a search document knows, use "
            "`FacetRank(..., other_terms=True)`, "
            "which is never checked and ranks unanswerable candidates equally "
            "rather than raising."
        )


# A note for developers: a `NotImplementedError` rather than a `ValueError`, because
# the requirement is a fair thing to want and the answer is "not yet" rather than "no".
# Grouping CMIP5 by `product` is right, and grouping CMIP5 *and* CMIP6 by it has an
# answer we have not decided on: every CMIP6 dataset would land in one group keyed
# `product=None`, which is either exactly what you meant or a silent accident, and we
# are not guessing which.
#
# Only project-specific facets, and only when *some* candidates answer. The three cases
# at the one site are worth seeing together:
#
#     none of the candidates records it  -> UngroupableFacetError
#     some do, some do not               -> this
#     all of them do                     -> proceed
#
# The last case is the one to be careful not to break: `sub_experiment_id` is
# project-specific and both CMIP6 and CMIP6Plus declare it, so a catalogue holding both
# can be grouped on it throughout. "Spans more than one project" would refuse that,
# which is why the test is what the candidates can answer rather than what projects
# they come from.
#
# Canonical facets with no column (`realm`, `activity`, `resolution`) are deliberately
# left out: partial coverage there is ordinary -- two mirrors of one project return
# different fields, and a multi-valued facet is recorded as nothing at all -- and the
# one-`None`-group answer is the honest one. It is only a facet which belongs to some
# projects and not others where the `None` group means "wrong project" rather than
# "not recorded".
class MixedProjectFacetError(NotImplementedError):
    """
    Raised when a project-specific facet is used across datasets of several projects

    Naming `project` in
    [group_by][esmporium.requirements.Requirement.group_by] is the way through: each
    group then holds one project, so the question does not arise.
    """

    def __init__(
        self, facets: Iterable[str], field_name: str, knowing: int, total: int
    ) -> None:
        """
        Initialise the error

        Parameters
        ----------
        facets
            The project-specific facets only some candidates can answer for

        field_name
            Field they were set on, e.g. `"group_by"`

        knowing
            How many candidates can answer for them

        total
            How many candidates there were
        """
        self.facets = tuple(sorted(facets))
        self.field_name = field_name
        self.knowing = knowing
        self.total = total
        super().__init__(
            f"{field_name} names {readable_list(self.facets)}, which "
            f"{'is' if len(self.facets) == 1 else 'are'} specific to some projects, "
            f"but only {knowing} of the {total} datasets found "
            f"{'records' if knowing == 1 else 'record'} "
            f"{'it' if len(self.facets) == 1 else 'them'} -- so the datasets span "
            "more than one project and the rest have no value for it. "
            "We have not decided what that should mean, so this stops rather than "
            "quietly putting every dataset of the other projects into one group. "
            "Either restrict the requirement to one project "
            "(`where=Query(project=...)`), or add `project` to `group_by` so that "
            "each group holds a single project and the facet is answerable within it."
        )


def unanswerable_facets(
    facets: Iterable[str], candidates: Sequence[CatalogueEntry]
) -> list[str]:
    """
    Get the modelled facets not one of the candidates can answer for

    Parameters
    ----------
    facets
        The facets to check, i.e. the modelled ones a requirement named

    candidates
        The datasets in hand, at least one

    Returns
    -------
    :
        Those of `facets` which no candidate knows, in the order given
    """
    answerable: set[str] = set()
    for entry in candidates:
        answerable |= entry.modelled_facets()

    return [facet for facet in facets if facet not in answerable]


def check_project_facets_are_shared(
    facets: Iterable[str], candidates: Sequence[CatalogueEntry], field_name: str
) -> None:
    """
    Check that any project-specific facet is answerable by every candidate

    Returns nothing: this is here to raise. Called after
    [unanswerable_facets][(m).unanswerable_facets], so a facet no candidate knows has
    already been reported as the clearer problem and what is left is the genuinely
    mixed case.

    Parameters
    ----------
    facets
        The facets to check, i.e. the modelled ones a requirement named

    candidates
        The datasets in hand, at least one

    field_name
        Field the facets were set on, for the message, e.g. `"group_by"`

    Raises
    ------
    MixedProjectFacetError
        A project-specific facet is answerable by some candidates and not others
    """
    # Nothing to do for the overwhelmingly common case, and no pass over the candidates
    # for it either: most requirements group and rank on canonical facets only.
    named = [facet for facet in facets if facet in project_specific_facet_names()]
    if not named:
        return

    for facet in named:
        knowing = sum(1 for entry in candidates if facet in entry.modelled_facets())
        if knowing != len(candidates):
            raise MixedProjectFacetError([facet], field_name, knowing, len(candidates))
