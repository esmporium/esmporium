"""
Tests that every use case builds, stores and can be satisfied

The point of this file is that it is parametrised over `USE_CASES` rather than
naming any one of them: a use case added later is checked by these same four
assertions, without anyone writing a test for it.
"""

from __future__ import annotations

import pytest

from esmporium.requirements import Requirement, solve
from esmporium.requirements.tree import role_paths

from .use_cases import USE_CASES


@pytest.mark.parametrize("requirement", USE_CASES.values(), ids=list(USE_CASES))
def test_use_case(requirement, satisfying_catalogue):
    # Stored and reloaded first, because a use case which cannot survive a
    # round-trip cannot be kept in a database, whatever it solves to.
    loaded = Requirement.model_validate_json(requirement.model_dump_json())
    assert loaded == requirement
    assert loaded.requirement_hash() == requirement.requirement_hash()

    result = solve(requirement, satisfying_catalogue(requirement))

    # `explain()` as the message, so a failure here reads as the solver's own
    # account of what it could not do.
    assert len(result.satisfied) == 1, result.explain()
    assert not result.unsatisfied, result.explain()
    assert not result.ambiguous, result.explain()
    # The fourth bucket too, or a use case whose checks could not be evaluated at all
    # would pass this quietly: nothing would be unsatisfied, because nothing was
    # answered.
    assert not result.couldnt_answer, result.explain()

    # No role is filled which the requirement does not name. Not every role it names
    # is filled: an `any_of` fills one alternative's roles and an `optional` part may
    # be absent, so `role_paths` is what *may* be filled.
    (group,) = result.satisfied.values()
    assert group.roles
    assert set(group.roles) <= role_paths(requirement.tree)
